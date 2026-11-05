"""DeepSeek's channel override for the original Workbench physical provider.

Workbench uses its original managed JSON proposal protocol, not this module's
Beichen native-tool continuation bridge.
"""
from mobile_deepseek import thinking_mode
from workbench_inspiration_budget import InspirationBudgetProviderClient


class MobileDeepSeekWorkbenchProvider(InspirationBudgetProviderClient):
    def _parameters(self, model, request):
        parameters = super()._parameters(model, request)
        mode = thinking_mode(self.channel)
        if mode is not None:
            parameters["thinking"] = {"type": mode}
        return parameters
