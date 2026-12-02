import asyncio
import unittest

from toffee import ClockCycles, Execution, FallingEdge, MemoryBackend, on


class ReactorCloseOrderTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_subscription_cleanup_finishes_before_release(self):
        clock = object()
        gate = asyncio.Event()
        events = []

        backend = MemoryBackend(clock)
        original_release = backend.release

        def release(owner):
            events.append("release")
            return original_release(owner)

        backend.release = release

        @on(FallingEdge(clock))
        async def handler(event):
            events.append("handler")
            try:
                await gate.wait()
            finally:
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                events.append("cleanup")

        async with Execution(backend) as execution:
            subscription = execution.subscribe(handler.bind())
            await ClockCycles(clock, 2)
            await asyncio.sleep(0)
            self.assertIn("handler", events)
            execution.reactor.cancel_subscription(subscription)

        self.assertIn("cleanup", events)
        self.assertIn("release", events)
        self.assertLess(events.index("cleanup"), events.index("release"))

    async def test_failed_cancelled_subscription_task_finishes_before_release(self):
        clock = object()
        gate = asyncio.Event()
        events = []

        backend = MemoryBackend(clock)
        original_release = backend.release

        def release(owner):
            events.append("release")
            return original_release(owner)

        backend.release = release

        @on(FallingEdge(clock))
        async def handler(event):
            events.append("handler")
            try:
                await gate.wait()
            finally:
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                events.append("cleanup")
                raise RuntimeError("handler failed while unwinding cancellation")

        with self.assertRaisesRegex(
            RuntimeError, "handler failed while unwinding cancellation"
        ):
            async with Execution(backend) as execution:
                subscription = execution.subscribe(handler.bind())
                await ClockCycles(clock, 2)
                await asyncio.sleep(0)
                self.assertIn("handler", events)
                execution.reactor.cancel_subscription(subscription)

        self.assertIn("cleanup", events)
        self.assertIn("release", events)
        self.assertLess(events.index("cleanup"), events.index("release"))

    async def test_aclose_is_idempotent(self):
        clock = object()
        backend = MemoryBackend(clock)

        async with Execution(backend) as execution:
            await ClockCycles(clock, 1)
            reactor = execution.reactor

        # Execution already closed the reactor; another close/aclose must not
        # raise or touch released backend state.
        await reactor.aclose()
        reactor.close()
