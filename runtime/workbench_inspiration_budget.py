"""Android's fixed output allowance for authenticated Inspiration tasks only."""

from __future__ import annotations

from workbench_bootstrap import bootstrap_workbench

bootstrap_workbench()

from core.yichen_llm_workbench.contracts import Operation
from core.yichen_llm_workbench.providers import ProviderClient, ProviderExecutionError
from core.yichen_llm_workbench.v2.contracts import TaskOriginKind
from core.yichen_llm_workbench.v2.standard_port_contracts import (
    StandardTaskCallerGrant, StandardTaskSubmitRequest,
)


INSPIRATION_TASK_PORT = "port:component-inspiration"
INSPIRATION_CALLER_REF = "component:yichen.inspiration_generator"
INSPIRATION_OUTPUT_TOKENS = 8192


def inspiration_output_parameters(caller, request):
    """Called after original origin authentication, never on caller JSON alone."""
    if (type(caller) is StandardTaskCallerGrant
            and type(request) is StandardTaskSubmitRequest
            and request.task_port_ref == INSPIRATION_TASK_PORT
            and request.task_port_ref in caller.allowed_task_port_refs
            and caller.origin.authenticated is True
            and caller.origin.origin_kind is TaskOriginKind.COMPONENT
            and caller.origin.caller_ref == INSPIRATION_CALLER_REF):
        return {"max_tokens": INSPIRATION_OUTPUT_TOKENS}
    return {}


class InspirationBudgetProviderClient(ProviderClient):
    """Keep original transport/receipts; specialize only its parameter merge."""

    def bind_task_output_budget(self, resolver):
        if not callable(resolver) or hasattr(self, "_task_output_budget_resolver"):
            raise ValueError("provider task output budget must be bound once")
        self._task_output_budget_resolver = resolver

    def _parameters(self, model, request):
        parameters = super()._parameters(model, request)
        resolver = getattr(self, "_task_output_budget_resolver", None)
        if resolver is None:
            raise ProviderExecutionError("llm.provider_output_budget_unbound",
                "Android task output policy requires its current kernel authority.", retryable=False)
        budget = resolver(request)
        if budget is None:
            return parameters
        if (request.operation is not Operation.CHAT or type(budget) is not int
                or budget != INSPIRATION_OUTPUT_TOKENS):
            raise ProviderExecutionError("llm.provider_output_budget_invalid",
                "The current task output policy is invalid.", retryable=False)

        # Original CHAT merging deliberately removed all inherited output caps.
        # Add exactly one field for the already selected physical API variant.
        if self.channel.adapter == "ollama" and self.channel.options.get("api_variant", "native") == "native":
            key = "num_predict"
        elif self.channel.adapter == "openai" and self.channel.options.get("api_variant") == "responses":
            key = "max_output_tokens"
        elif self.channel.adapter in {"openai", "ollama", "deepseek", "qwen", "glm", "volcengine"}:
            key = "max_tokens"
        else:
            raise ProviderExecutionError("llm.provider_output_budget_unsupported",
                "This physical adapter does not implement the Inspiration output policy.", retryable=False)
        parameters[key] = budget
        return parameters
