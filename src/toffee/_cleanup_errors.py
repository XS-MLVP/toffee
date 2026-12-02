"""Preserve the original failure while reporting independent cleanup errors."""

from __future__ import annotations

import asyncio


def raise_cleanup_errors(
    message: str, errors: list[BaseException], primary: BaseException | None = None,
) -> None:
    unique: list[BaseException] = [primary] if primary is not None else []
    wrapped: dict[int, RuntimeError] = {}

    def normalize(error: BaseException) -> BaseException:
        # A cleanup path that raises CancelledError while the body itself was
        # not cancelled is a cleanup failure, not a cancellation of the host.
        # Preserve it as an explicit RuntimeError so TaskGroup/pytest fail.
        if isinstance(error, asyncio.CancelledError) and not isinstance(
            primary, asyncio.CancelledError
        ):
            replacement = wrapped.get(id(error))
            if replacement is None:
                replacement = RuntimeError("cleanup was cancelled")
                replacement.__cause__ = error
                wrapped[id(error)] = replacement
            return replacement
        return error

    def retain(error: BaseException) -> None:
        # When the body itself was cancelled, a cleanup cancellation is part
        # of that same cancellation and must not turn the task into a failure.
        if isinstance(primary, asyncio.CancelledError) and isinstance(
            error, asyncio.CancelledError
        ):
            return
        error = normalize(error)
        if any(error is previous for previous in unique):
            return
        if isinstance(error, BaseExceptionGroup):
            for nested in error.exceptions:
                retain(nested)
        else:
            unique.append(error)

    for error in errors:
        retain(error)
    if len(unique) == 1:
        if unique[0] is not primary:
            raise unique[0]
    elif unique:
        raise BaseExceptionGroup(message, unique)
    # With only the primary failure, let the owning context propagate it.
