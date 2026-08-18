"""Gemini comment generation (JJK and Invincible channels ONLY).

Rules:
- Analyze the FINAL PROCESSED CLIP (trimmed + effected), one clip at a time.
- Four API keys rotate strictly in order 1 -> 2 -> 3 -> 4.
- Rotate ONLY on 429 / 503 / 5xx / temporary network failures.
- NEVER rotate on 400 / schema / programming errors.
- 401 / 403 = report the auth failure clearly. Never hide it. Never print keys.
- The configured model is used as-is. If it is not available we report that;
  we do NOT silently swap in a different model.
- Output is a JSON array of 1 or 2 comments:
      [ { "text": "...", "start_s": 0.8, "end_s": 2.5 } ]
"""
from __future__ import annotations

import json
import re
import time

from . import logger
from .config import Settings, GEMINI_CHANNELS

log = logger.get_logger("gemini")

MAX_COMMENTS = 2
MIN_COMMENT_SPAN_S = 0.4
MAX_UPLOAD_WAIT_S = 90


class GeminiError(Exception):
    """Base class."""


class GeminiNoKeyError(GeminiError):
    """No API keys configured."""


class GeminiAuthError(GeminiError):
    """401/403: the key is invalid or lacks permission."""


class GeminiModelUnavailableError(GeminiError):
    """The configured model is not available; do not silently replace it."""


class GeminiTransientError(GeminiError):
    """429 / 5xx / network failure; eligible for key rotation."""


class GeminiOutputError(GeminiError):
    """The model returned unusable output."""


def _status_code(exc: Exception) -> int | None:
    for attr in ("code", "status_code"):
        value = getattr(exc, attr, None)
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    status = getattr(exc, "status", None)
    if status is not None:
        code = getattr(status, "code", None)
        if code is not None:
            try:
                return int(code)
            except (TypeError, ValueError):
                return None
    # google.api_core errors expose .code on the exception itself
    return None


def _classify_error(exc: Exception, key_index: int, model: str) -> GeminiError:
    code = _status_code(exc)
    message = str(exc) or exc.__class__.__name__
    lowered = (message + " " + exc.__class__.__name__).lower()

    http_code = code if code is not None else "?"

    if code in (401, 403) or any(k in lowered for k in ("unauthenticated", "permission denied")):
        return GeminiAuthError(
            f"Gemini auth failure (HTTP {http_code}) on key #{key_index + 1}: {message}"
        )

    model_missing = (
        code == 404
        or "model not found" in lowered
        or "model not available" in lowered
        or "models/" in lowered
    )
    if model_missing:
        return GeminiModelUnavailableError(
            f"Gemini model {model!r} is not available. Do not silently replace it."
        )

    if code == 400 or "invalid argument" in lowered or "bad request" in lowered:
        return GeminiOutputError(f"Gemini rejected the request (400): {message}")

    if code == 429 or (code and 500 <= code <= 599) or any(
        k in lowered for k in ("resource exhausted", "internal", "unavailable", "service", "timeout")
    ):
        return GeminiTransientError(
            f"Transient Gemini failure (HTTP {code or '?'}) on key #{key_index + 1}: {message}"
        )

    # Unclassified failures (no recognizable status code, no known transient
    # marker) are treated as NON-transient: we never silently rotate keys on
    # programming / schema / 400-style errors. They fail loudly instead.
    return GeminiError(
        f"Unclassified Gemini failure (HTTP {http_code}) on key #{key_index + 1}: {message}"
    )


def _parse_comments(raw_text: str, clip_duration: float) -> list[dict]:
    text = raw_text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end <= start:
        raise GeminiOutputError("Gemini output was not a JSON array.")
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise GeminiOutputError(f"Gemini returned invalid JSON: {exc}") from exc

    if not isinstance(data, list):
        raise GeminiOutputError("Gemini output was not a JSON array.")

    comments: list[dict] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        comment_text = str(item.get("text", "")).strip()
        if not comment_text:
            continue
        try:
            start_s = float(item.get("start_s", 0.0))
            end_s = float(item.get("end_s", start_s + 1.0))
        except (TypeError, ValueError):
            continue
        start_s = max(0.0, min(start_s, clip_duration))
        end_s = max(0.0, min(end_s, clip_duration))
        if end_s - start_s < MIN_COMMENT_SPAN_S:
            end_s = min(clip_duration, start_s + MIN_COMMENT_SPAN_S)
        comments.append({"text": comment_text, "start_s": start_s, "end_s": end_s})
        if len(comments) >= MAX_COMMENTS:
            break

    if not comments:
        raise GeminiOutputError("Gemini returned zero valid comments.")
    return comments


class GeminiEngine:
    """Sequential per-clip comment generation with 4-key rotation."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.keys = list(settings.gemini_api_keys)
        self.model = settings.gemini_model
        self._cursor = 0  # next key to try, 0-based

    def configured(self) -> bool:
        return bool(self.keys)

    def _upload_and_wait(self, genai, video_path: str) -> object:
        file = genai.upload_file(video_path)
        deadline = time.monotonic() + MAX_UPLOAD_WAIT_S
        while time.monotonic() < deadline:
            state = genai.get_file(file.name).state
            state_name = getattr(state, "name", str(state))
            if state_name == "ACTIVE":
                return file
            if state_name in ("FAILED", "FAILED_TO_PROCESS"):
                raise GeminiOutputError("Uploaded video failed to process.")
            time.sleep(3.0)
        raise GeminiTransientError("Timed out waiting for video upload to become active.")

    def generate_for_clip(self, channel: str, clip_path: str,
                          clip_duration: float) -> list[dict]:
        """Generate 1-2 comments for one processed clip. Returns validated comments."""
        if channel not in GEMINI_CHANNELS:
            raise GeminiError(
                f"Gemini comments are only allowed for {', '.join(GEMINI_CHANNELS)}, "
                f"not {channel!r}."
            )
        if not self.keys:
            raise GeminiNoKeyError(
                "No GEMINI_API_KEY configured. Gemini comments disabled for this batch."
            )

        import google.generativeai as genai

        last_transient: GeminiTransientError | None = None
        attempted = 0

        while attempted < len(self.keys):
            key_index = (self._cursor + attempted) % len(self.keys)
            key = self.keys[key_index]
            attempted += 1

            try:
                genai.configure(api_key=key)
                model = genai.GenerativeModel(self.model)
                file = self._upload_and_wait(genai, clip_path)
                prompt = self._build_prompt(clip_duration)
                response = model.generate_content([file, prompt])
                comments = _parse_comments(response.text or "", clip_duration)
                # Success: do NOT rotate. Keep the working key for the next clip.
                return comments
            except GeminiAuthError:
                raise
            except GeminiModelUnavailableError:
                raise
            except GeminiOutputError:
                raise
            except Exception as exc:  # noqa: BLE001 - classify everything else
                classified = _classify_error(exc, key_index, self.model)
                if isinstance(classified, GeminiTransientError):
                    last_transient = classified
                    log.warning(
                        "Gemini key #%d hit a transient failure; rotating. %s",
                        key_index + 1, classified,
                    )
                    continue
                raise classified

        # All keys failed; advance past the keys we just tried.
        self._cursor = (self._cursor + attempted) % len(self.keys)
        raise last_transient or GeminiTransientError("All Gemini keys failed.")

    def _build_prompt(self, clip_duration: float) -> str:
        return (
            "You are writing viewer comments for a TikTok ranking short. "
            "Analyze the provided final processed clip (trimmed and effects-applied). "
            "Write exactly 1 or 2 short, natural, Gen-Z style comments that a real "
            "viewer would post about THIS specific video content. Keep them under "
            "12 words each. Do not force a second comment if the clip only supports one. "
            "Only include an editing/transition-style comment if the actual clip "
            "content supports it (e.g. visible cuts, zooms, effects). "
            "Respond with ONLY a JSON array, for example:\n"
            '[ { "text": "mark is cooking", "start_s": 0.8, "end_s": 2.5 } ]\n'
            "Rules:\n"
            "- start_s and end_s are seconds within the clip (clip duration "
            f"{clip_duration:.2f}s). Keep spans short and inside that range.\n"
            "- Never prefix comments with 'Comment:', 'AI Comment:', 'comment:' or "
            "any label. Output the raw comment text only.\n"
            "- 1 or 2 comments, not more.\n"
        )


class MockCommentsEngine:
    """Deterministic canned comments for TESTS ONLY.

    Activated ONLY by explicit ``RANKFORGE_MOCK_COMMENTS=1``. Comments are
    stored with ``model="mock"`` and must never be mistaken for real Gemini
    analysis. Never enabled implicitly.
    """

    model = "mock"

    def configured(self) -> bool:
        return True

    def generate_for_clip(self, channel: str, clip_path: str,
                          clip_duration: float) -> list[dict]:
        if channel not in GEMINI_CHANNELS:
            raise GeminiError(
                f"Mock comments are only allowed for {', '.join(GEMINI_CHANNELS)}, "
                f"not {channel!r}."
            )
        span = max(MIN_COMMENT_SPAN_S, min(1.8, clip_duration))
        return [
            {"text": "bro cooked fr", "start_s": 0.2, "end_s": min(clip_duration, 0.2 + span)},
            {"text": "this is peak", "start_s": max(0.0, min(2.2, clip_duration - span)),
             "end_s": clip_duration},
        ]


class GeminiTextEngine:
    """Text-only Gemini calls with the same 4-key rotation rules.

    Used by the classifier fallback. Rotates ONLY on 429/503/5xx/transient
    network failures; auth/model/programming errors fail loudly.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self.keys = list(settings.gemini_api_keys)
        self.model = settings.gemini_model
        self._cursor = 0  # next key to try, 0-based

    def configured(self) -> bool:
        return bool(self.keys)

    def generate_text(self, prompt: str) -> str:
        """Return model text output or raise on persistent failure."""
        if not self.keys:
            raise GeminiNoKeyError(
                "No GEMINI_API_KEY configured. Cannot call Gemini."
            )

        import google.generativeai as genai

        last_transient: GeminiTransientError | None = None
        attempted = 0

        while attempted < len(self.keys):
            key_index = (self._cursor + attempted) % len(self.keys)
            key = self.keys[key_index]
            attempted += 1
            try:
                genai.configure(api_key=key)
                model = genai.GenerativeModel(self.model)
                response = model.generate_content(prompt)
                # Success: do NOT rotate. Keep the working key for the next call.
                return response.text or ""
            except GeminiAuthError:
                raise
            except GeminiModelUnavailableError:
                raise
            except GeminiOutputError:
                raise
            except Exception as exc:  # noqa: BLE001 - classify everything else
                classified = _classify_error(exc, key_index, self.model)
                if isinstance(classified, GeminiTransientError):
                    last_transient = classified
                    log.warning(
                        "Gemini text key #%d hit a transient failure; rotating. %s",
                        key_index + 1, classified,
                    )
                    continue
                raise classified

        self._cursor = (self._cursor + attempted) % len(self.keys)
        raise last_transient or GeminiTransientError("All Gemini keys failed.")
