"""Logging setup with secret redaction.

Never log secrets. Any value registered with ``register_secret`` is masked
with ``***`` whenever it appears inside a log line.
"""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_APP_NAME = "RankForge"
_SECRETS: list[str] = []


def register_secret(value: str) -> None:
    """Register a secret so it can never appear in logs."""
    if not value:
        return
    normalized = value.strip()
    if normalized and normalized not in _SECRETS:
        _SECRETS.append(normalized)


def _redact(text: str) -> str:
    if not _SECRETS:
        return text
    for secret in sorted(_SECRETS, key=len, reverse=True):
        text = text.replace(secret, "***")
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = _redact(str(record.msg))
        except Exception:  # pragma: no cover - defensive
            pass
        if record.args:
            try:
                args = tuple(_redact(str(a)) if isinstance(a, str) else a for a in record.args)
                record.args = args
            except Exception:  # pragma: no cover - defensive
                pass
        return True


def _console_formatter() -> logging.Formatter:
    return logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )


def _file_formatter() -> logging.Formatter:
    return logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def setup_logging(
    log_dir: str | os.PathLike = "logs",
    level: int = logging.INFO,
    console: bool = True,
) -> None:
    """Configure the root logger with a rotating file handler and console."""
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()

    redactor = RedactingFilter()

    if console:
        ch = logging.StreamHandler(sys.stdout)
        ch.setLevel(level)
        ch.setFormatter(_console_formatter())
        ch.addFilter(redactor)
        root.addHandler(ch)

    fh = RotatingFileHandler(
        log_dir / "rankforge.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(_file_formatter())
    fh.addFilter(redactor)
    root.addHandler(fh)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"{_APP_NAME}.{name}")
