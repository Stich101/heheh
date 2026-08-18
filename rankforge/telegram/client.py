"""Telethon MTProto user-session watcher.

Watches a configured target group/channel for new messages and surfaces TikTok
URLs to the pipeline callback. The Telegram Bot API is NOT used.

The client runs on ONE persistent event loop (in a dedicated thread) for its
whole lifetime. ``login()`` and ``watch()`` submit coroutines to that same loop,
so the Telethon client is never moved between event loops (which would raise
``RuntimeError`` and break the watcher).
"""
from __future__ import annotations

import asyncio
import threading
import time
from typing import Callable, Optional

import requests
from telethon import TelegramClient, events
from telethon.errors import SessionPasswordNeededError
from telethon.tl.types import User

from .. import logger
from ..config import Settings
from .. import urls as urlutil

log = logger.get_logger("telegram")

MessageCallback = Callable[[str, Optional[str]], None]

# MTProto validates message IDs against the local clock. A VPN hop plus a
# Windows clock that has drifted (common when "set time automatically" is off
# or the machine just resumed from sleep) is what produces the endless
# "Server sent a very new message ... ignoring" warnings and the eventual
# "Too many messages had to be ignored consecutively" reset. We can't fix the
# OS clock from here, but we can detect drift early and tell the user exactly
# what to do instead of leaving them guessing at a wall of log lines.
_CLOCK_DRIFT_WARN_SECONDS = 5.0


def _check_clock_drift() -> None:
    # Use the HTTP "Date" header from a large, always-up host rather than a
    # small time API (those go down); any HTTPS response works, VPN or not.
    try:
        resp = requests.head("https://www.google.com", timeout=5)
        server_date = resp.headers.get("Date")
        if not server_date:
            return
        from email.utils import parsedate_to_datetime

        server_ts = parsedate_to_datetime(server_date).timestamp()
        drift = abs(time.time() - server_ts)
        if drift > _CLOCK_DRIFT_WARN_SECONDS:
            log.warning(
                "System clock looks off by ~%.1fs. This causes Telegram MTProto "
                "'ignoring' warnings and forced reconnects. Fix: Windows Settings "
                "-> Time & Language -> Date & time -> turn on 'Set time "
                "automatically' -> click 'Sync now'.",
                drift,
            )
    except Exception:  # noqa: BLE001 - best-effort only, never block startup
        pass


class TelegramWatcher:
    def __init__(self, settings: Settings):
        self.settings = settings
        if not settings.telegram_api_id or not settings.telegram_api_hash:
            raise ValueError(
                "TELEGRAM_API_ID and TELEGRAM_API_HASH are required for MTProto."
            )

        session_dir = settings.sessions_dir
        session_dir.mkdir(parents=True, exist_ok=True)
        target = settings.telegram_target_group.strip() or "rankforge"
        safe_name = "".join(c if c.isalnum() else "_" for c in target)
        self.session_file = str(session_dir / f"{safe_name}.session")

        self.client = TelegramClient(
            self.session_file,
            int(settings.telegram_api_id),
            settings.telegram_api_hash,
            # A VPN hop (e.g. Netherlands via ProtonVPN) means the TCP path can
            # blip or reset mid-session. Telethon's defaults only retry 5 times
            # before giving up permanently, which turns a few seconds of VPN
            # jitter into a dead watcher. Retry indefinitely with a short,
            # bounded backoff instead, and let Telethon auto-reconnect on any
            # drop (including the "too many ignored messages" security reset).
            connection_retries=None,  # None = retry forever
            retry_delay=2,
            request_retries=5,
            auto_reconnect=True,
            timeout=20,
        )
        self._target: object = None
        self._target_id: int = 0

        # One persistent event loop for the client's whole lifetime.
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self._loop_ready = threading.Event()

    # ------------------------------------------------------------------
    # Persistent event loop management
    # ------------------------------------------------------------------

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        """Start (once) a dedicated thread running the client's event loop."""
        if self._loop is not None and not self._loop.is_closed():
            return self._loop
        self._loop = asyncio.new_event_loop()
        self._loop_ready.clear()

        def _run_loop() -> None:
            asyncio.set_event_loop(self._loop)
            self._loop_ready.set()
            try:
                self._loop.run_forever()
            finally:
                # Drain pending callbacks so run_coroutine_threadsafe doesn't
                # hang on shutdown.
                try:
                    pending = asyncio.all_tasks(self._loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        self._loop.run_until_complete(
                            asyncio.gather(*pending, return_exceptions=True)
                        )
                except Exception:  # noqa: BLE001 - best-effort cleanup
                    pass
                self._loop.close()

        self._loop_thread = threading.Thread(
            target=_run_loop, name="telegram-loop", daemon=True
        )
        self._loop_thread.start()
        self._loop_ready.wait(timeout=10)
        return self._loop

    def _submit(self, coro) -> asyncio.Future:
        """Submit a coroutine to the persistent loop and return its Future."""
        loop = self._ensure_loop()
        return asyncio.run_coroutine_threadsafe(coro, loop)

    def _await(self, coro, timeout: float = 120.0):
        """Run a coroutine on the persistent loop and block for the result."""
        future = self._submit(coro)
        return future.result(timeout=timeout)

    # ------------------------------------------------------------------
    # Session / watch
    # ------------------------------------------------------------------

    async def start_session(self) -> None:
        """Connect and log in as a user. Requests the phone-code if needed."""
        await asyncio.get_event_loop().run_in_executor(None, _check_clock_drift)
        await self.client.connect()
        if not await self.client.is_user_authorized():
            phone = input("Telegram phone (international format, e.g. +123456789): ").strip()
            await self.client.send_code_request(phone)
            code = input("Telegram login code: ").strip()
            try:
                await self.client.sign_in(phone, code)
            except SessionPasswordNeededError:
                password = input("Two-factor password: ").strip()
                await self.client.sign_in(password=password)
        me = await self.client.get_me()
        log.info("Logged in as %s", getattr(me, "username", None) or getattr(me, "id", "?"))
        if not self.settings.telegram_target_group:
            raise ValueError("TELEGRAM_TARGET_GROUP is empty; nothing to watch.")

    async def _resolve_target(self) -> None:
        raw = self.settings.telegram_target_group.strip()
        try:
            entity = await self.client.get_entity(int(raw))
        except ValueError:
            entity = await self.client.get_entity(raw)
        self._target = entity
        self._target_id = getattr(entity, "id", 0)
        log.info("Watching %s (id=%s)", raw, self._target_id)

    async def run(self, on_message: MessageCallback) -> None:
        """Watch the target group forever, invoking on_message(url, context)."""
        if self._target is None:
            await self._resolve_target()

        @self.client.on(events.NewMessage())
        async def handler(event: events.NewMessage.Event) -> None:
            chat_id = getattr(event.chat, "id", None)
            if chat_id != self._target_id:
                return
            text = event.raw_text or ""
            url = urlutil.extract_tiktok_url(text)
            if not url:
                return
            sender = event.sender
            context = None
            if isinstance(sender, User):
                context = getattr(sender, "username", None) or None
            log.info("Received TikTok link from %s", context or f"user-id {chat_id}")
            try:
                on_message(url, context)
            except Exception as exc:  # noqa: BLE001 - keep the watcher alive
                log.error("Pipeline callback failed: %s", exc)

        await self.client.run_until_disconnected()

    async def stop(self) -> None:
        await self.client.disconnect()

    def start(self, on_message: MessageCallback) -> None:
        """Blocking convenience entry point: login then watch in ONE event loop."""
        self._await(self._start_async(on_message))

    async def _start_async(self, on_message: MessageCallback) -> None:
        await self.start_session()
        await self.run(on_message)

    def login(self) -> None:
        """Connect and authorize on the persistent loop (prompts for phone/code).

        Uses a long timeout: this step waits on human input (typing a phone
        number, then an SMS/app login code) and may also need extra time to
        reconnect if the underlying connection (e.g. over a VPN) drops during
        the handshake. The default 120s used elsewhere is too short here.
        """
        self._await(self.start_session(), timeout=600.0)

    def watch(self, on_message: MessageCallback) -> None:
        """Blocking watch loop (runs on the SAME persistent loop as login).

        No timeout: this call is meant to block for the entire lifetime of the
        watcher (``run_until_disconnected`` only returns when the connection
        actually drops for good). The old 120s default here was wrong — it
        fired a spurious ``TimeoutError`` ~2 minutes after every login even
        though the watcher was working fine, and the empty error message made
        it look like the watcher had died.
        """
        self._await(self._watch_async(on_message), timeout=None)

    async def _watch_async(self, on_message: MessageCallback) -> None:
        if self._target is None:
            await self._resolve_target()
        # The client is already connected on this same loop from login().
        if not self.client.is_connected():
            await self.client.connect()
            if not await self.client.is_user_authorized():
                raise RuntimeError("Telegram session lost; please re-run login.")
        await self.run(on_message)