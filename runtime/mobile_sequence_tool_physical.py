"""Scoped physical proof for nested calls in the original capability executor."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from core.beichen_hub.capabilities.executor import CapabilityExecutor
from core.beichen_hub.capabilities.provider import ToolExecutionContext


_current_batch = ContextVar("mobile_sequence_physical_tool_batch", default=None)


@dataclass
class _PhysicalBatch:
    pool: object
    run_id: str
    invocation_id: str
    parent_execution_id: str
    futures: dict = field(default_factory=dict)

    def record(self, function, arguments, keywords):
        if (len(arguments) != 2 or keywords
                or not isinstance(arguments[1], ToolExecutionContext)
                or getattr(function, "__name__", None) != "execute"
                or getattr(function, "__self__", None) is None):
            raise RuntimeError("mobile.sequence.tool_physical.submit_contract_changed")
        context = arguments[1]
        caller = context.caller_binding
        if (context.current_execution_id is None or caller is None
                or str(context.run_id) != self.run_id
                or str(context.invocation_id) != self.invocation_id
                or str(caller.run_id) != self.run_id
                or str(caller.invocation_id) != self.invocation_id
                or caller.parent_operation_id != self.parent_execution_id
                or str(context.current_execution_id) == self.parent_execution_id):
            raise RuntimeError("mobile.sequence.tool_physical.execution_binding_changed")
        return str(context.current_execution_id)

    def wait(self, results=None):
        # A terminal Future proves the actual submitted handler returned or was
        # cancelled before starting. A tool journal label alone does not.
        if self.futures:
            wait(tuple(self.futures.values()))
        if results is not None and not set(self.futures) <= {str(item.execution_id) for item in results}:
            raise RuntimeError("mobile.sequence.tool_physical.batch_result_changed")


class _ScopedSubmitPool:
    def __init__(self, delegate):
        self.delegate = delegate

    def __getattr__(self, name):
        return getattr(self.delegate, name)

    def submit(self, function, /, *arguments, **keywords):
        batch = _current_batch.get()
        execution_id = batch.record(function, arguments, keywords) if batch is not None and batch.pool is self else None
        future = self.delegate.submit(function, *arguments, **keywords)
        if execution_id is not None:
            batch.futures[execution_id] = future
        return future


@contextmanager
def physical_tool_batch(executor, context):
    """Observe one synchronous submit window without taking over its scheduling."""
    if type(executor) is not CapabilityExecutor or not isinstance(context, ToolExecutionContext):
        raise RuntimeError("mobile.sequence.tool_physical.executor_contract_changed")
    caller = context.caller_binding
    if (caller is None or context.current_execution_id is not None
            or not caller.parent_operation_id
            or str(caller.run_id) != str(context.run_id)
            or str(caller.invocation_id) != str(context.invocation_id)):
        raise RuntimeError("mobile.sequence.tool_physical.parent_binding_changed")
    with executor._lock:
        pool = executor._executor
        if isinstance(pool, _ScopedSubmitPool):
            if type(pool.delegate) is not ThreadPoolExecutor:
                raise RuntimeError("mobile.sequence.tool_physical.pool_contract_changed")
        elif type(pool) is ThreadPoolExecutor:
            pool = executor._executor = _ScopedSubmitPool(pool)
        else:
            raise RuntimeError("mobile.sequence.tool_physical.pool_contract_changed")
    batch = _PhysicalBatch(pool, str(context.run_id), str(context.invocation_id), caller.parent_operation_id)
    token = _current_batch.set(batch)
    try:
        yield batch
    finally:
        _current_batch.reset(token)
