"""Explicit fixtures through the production Python owner and installed Java port."""
import json
from uuid import uuid4

from mobile_beichen_tool_authoring import MobileBeichenToolAuthoringProvider
from mobile_sequence_sandbox import MobileSequenceIsolationError, MobileSequenceSandboxOwner


def run_json(bridge):
    host, port = bridge._formal_host, bridge._sequence_execution_port
    if host is None or port is None:
        raise RuntimeError("sequence_fixture_authenticated_host_and_native_port_required")
    owner = MobileSequenceSandboxOwner(host, port)
    files = [{"path": "implementation/main.py", "content":
        "def run(value):\n return {'value': value * 3, 'resource': read_resource('resources/label.txt')}\n"},
        {"path": "resources/label.txt", "content": "frozen fixture"}]
    test = ("import unittest\nfrom ..implementation.main import run\n"
        "class Actual(unittest.TestCase):\n def test_value(self):\n"
        "  self.assertEqual(run(7)['value'], 21)\n")

    def call(material, operation="test"):
        payload = {"operation": operation, "files": material}
        if operation == "run":
            payload.update(source_path="implementation/main.py", entrypoint="run", arguments={"value": 7})
        return owner.execute("python-fixture-" + uuid4().hex, payload,
            timeout_seconds=15, cancellation_check=lambda: False)

    try:
        executed = call(files, "run")
        MobileBeichenToolAuthoringProvider._isolation(executed)
        assert executed["result"]["output"] == {"value": 21, "resource": "frozen fixture"}
        good = call(files + [{"path": "tests/test_main.py", "content": test}])
        MobileBeichenToolAuthoringProvider._isolation(good)
        owner._passed(good)
        bad = call(files + [{"path": "tests/test_main.py", "content": test.replace("], 21", "], 22")}])
        MobileBeichenToolAuthoringProvider._isolation(bad)
        assert bad["result"]["passed"] is False and bad["result"]["failures"] == 1
        try:
            call(files + [{"path": "tests/test_main.py", "content": test.replace(
                "from ..implementation.main import run", "from implementation.main import run")}])
        except MobileSequenceIsolationError as error:
            assert error.native_failure is not None
            imported = {"phase": "native_unittest", "error_code": error.code,
                "exception_type": type(error).__name__, "native_error_type": error.native_failure["error_type"]}
        else:
            raise AssertionError("sequence_fixture_absolute_import_should_fail")
        return json.dumps({"passed": True, "python_boundary_verified": True,
            "explicit_fixture": True, "model_run_created": False, "publication_approved": False,
            "ordinary_author_registration_verified": False, "script_execution": executed,
            "test_success": good, "test_failure": bad, "import_failure": imported}, allow_nan=False)
    finally:
        owner.stop()
