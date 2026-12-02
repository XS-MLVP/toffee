"""@xtrigger declarations reject async and valueless predicates early."""

import gc
import warnings
from types import SimpleNamespace

import pytest

from toffee import xtrigger


def test_async_xtrigger_is_rejected_without_runtime_warning():
    @xtrigger()
    async def predicate(dut):
        return False

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(TypeError, match="synchronous"):
            predicate.program
        gc.collect()

    assert not [warning for warning in caught if issubclass(warning.category, RuntimeWarning)]


def test_xtrigger_missing_return_is_rejected():
    @xtrigger()
    def predicate(dut):
        pass

    with pytest.raises(TypeError, match=r"returned None.*return"):
        predicate.program


def test_xtrigger_rejects_unsupported_return_type_with_its_name():
    @xtrigger()
    def predicate(dut):
        return "not an expression"

    with pytest.raises(TypeError, match="str"):
        predicate.program


def test_sync_xtrigger_predicates_still_build_and_evaluate():
    dut = SimpleNamespace(ready=SimpleNamespace(value=1))

    @xtrigger()
    def symbolic(pins):
        return pins.ready.value == 1

    @xtrigger()
    def always(pins):
        return True

    @xtrigger()
    def never(pins):
        return False

    @xtrigger()
    def count(pins):
        return 3

    assert symbolic.program.evaluate(dut) is True
    assert always.program.evaluate(object()) is True
    assert never.program.evaluate(object()) is False
    assert count.program.evaluate(object()) == 3
