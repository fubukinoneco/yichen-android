"""Retired legacy YiChen planning leaf surface.

The UI service remains unchanged. Model and sequence calls now use the actual
registry in mobile_personal_tools, with content-only reads and human consent.
"""
from core.beichen_hub.sidecar_protocol import SidecarHostGatewayError

PACKAGE_ID = "yichen.planning"
WRITE_TOOL = PACKAGE_ID + ".calendar.write"


class MobilePlanningGateway:
    definitions = {}

    def __init__(self, formal_host, planning_service):
        self.package = {"package_id": PACKAGE_ID, "provider_module": "module.planning", "tools": []}

    def bind_registration(self, registration, *, gateway):
        return registration

    def prepare(self, *args, **kwargs):
        raise SidecarHostGatewayError("planning.legacy_tools_retired")

    def execute(self, *args, **kwargs):
        raise SidecarHostGatewayError("planning.legacy_tools_retired")
