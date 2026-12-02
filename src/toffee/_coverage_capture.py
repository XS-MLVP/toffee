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


@contextmanager
def capture(sink: Any):
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)
