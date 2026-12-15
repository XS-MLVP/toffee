"""Bind covergroups to the current managed worker, when there is one."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

_sink: ContextVar[Any] = ContextVar("toffee_coverage_capture", default=None)


def register(group: Any) -> None:
    sink = _sink.get()
    if sink is not None:
        sink.register(group)


def record_check(name: str, passed: bool, message: str = '') -> None:
    sink = _sink.get()
    if sink is not None and hasattr(sink, 'record_check'):
        sink.record_check(name, passed, message)


@contextmanager
def capture(sink: Any):
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)
