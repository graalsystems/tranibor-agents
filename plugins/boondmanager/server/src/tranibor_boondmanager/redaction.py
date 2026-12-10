# SPDX-License-Identifier: Apache-2.0
"""Masks a member's secret in anything this process logs (core ADR 0278 §6).

A value is `remember`ed when it is read from a header; a logging filter (installed by `configure_logging`) then
replaces it by `***` in every record's message and arguments, whichever logger wrote it. The server never logs a
header, so this is the second lock: an error or a library that quotes the value is masked too."""

from __future__ import annotations

import logging
from typing import Any

MASK = "***"
_MAX_REMEMBERED = 10_000
_secrets: set[str] = set()


def remember(value: str) -> None:
    if len(value) >= 4 and len(_secrets) < _MAX_REMEMBERED:
        _secrets.add(value)


def redact(text: str) -> str:
    for secret in _secrets:
        if secret in text:
            text = text.replace(secret, MASK)
    return text


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, tuple):
        return tuple(_scrub(v) for v in value)
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    return value


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _scrub(record.msg)
        if record.args:
            record.args = _scrub(record.args)
        return True
