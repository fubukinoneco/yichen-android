"""Fixed APK runner; all candidate code runs in the Android isolated process."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.abc
import importlib.util
import hashlib
import inspect
import io
import json
from pathlib import PurePosixPath
import re
import sys
import unittest

MAX_MATERIAL_BYTES = 2 * 1024 * 1024
MAX_FILE_BYTES = 256 * 1024
MAX_OUTPUT_BYTES = 512 * 1024
PREFIX = "yichen_frozen_candidate"
_ENTRYPOINT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
_ARGUMENT_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,127}\Z")


def _path(value):
    if (not isinstance(value, str) or not value or len(value) > 512 or "\\" in value
            or ":" in value or value.startswith("/")
            or any(part in {"", ".", ".."} for part in value.split("/"))
            or any(ord(char) < 32 for char in value)):
        raise ValueError("candidate_path_invalid")
    return PurePosixPath(value)


class _QuietOutput(io.TextIOBase):
    """Discard script prints rather than retaining an unbounded in-memory log."""
    def writable(self):
        return True

    def write(self, text):
        return len(text)

    def flush(self):
        pass


class _CandidateLoader(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, materials):
        if not isinstance(materials, list) or not 1 <= len(materials) <= 64:
            raise ValueError("candidate_materials_invalid")
        self.files = {}
        self.modules = {}
        self.packages = {PREFIX}
        total = 0
        for item in materials:
            if not isinstance(item, dict) or set(item) != {"path", "content"}:
                raise ValueError("candidate_material_invalid")
            path = str(_path(item["path"]))
            text = item["content"]
            if not isinstance(text, str) or path in self.files:
                raise ValueError("candidate_material_invalid")
            size = len(text.encode("utf-8"))
            total += size
            if size > MAX_FILE_BYTES or total > MAX_MATERIAL_BYTES:
                raise ValueError("candidate_material_budget")
            self.files[path] = text
            if path.endswith(".py"):
                parts = list(PurePosixPath(path).with_suffix("").parts)
                if any(not part.isidentifier() for part in parts):
                    raise ValueError("candidate_module_name_invalid")
                if parts[-1] == "__init__":
                    parts.pop()
                    self.packages.add(".".join([PREFIX, *parts]))
                name = ".".join([PREFIX, *parts])
                if name in self.modules:
                    raise ValueError("candidate_module_duplicate")
                self.modules[name] = path
                for end in range(len(parts)):
                    self.packages.add(".".join([PREFIX, *parts[:end]]))

    def find_spec(self, fullname, path=None, target=None):
        if fullname not in self.modules and fullname not in self.packages:
            return None
        return importlib.util.spec_from_loader(fullname, self, is_package=fullname in self.packages)

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        path = self.modules.get(module.__name__)
        if path is None:
            return
        module.__file__ = "sequence-candidate://" + path
        module.read_resource = self.read_resource
        exec(compile(self.files[path], module.__file__, "exec"), module.__dict__)

    def read_resource(self, path):
        return self.files[str(_path(path))]

    def load(self, path):
        target = str(_path(path))
        name = next((key for key, value in self.modules.items() if value == target), None)
        if name is None:
            raise ValueError("candidate_entry_unavailable")
        return importlib.import_module(name)


def _script_contracts(payload):
    if "script_contracts" not in payload:
        return None
    contracts = payload["script_contracts"]
    if not isinstance(contracts, list) or not contracts:
        raise ValueError("candidate_script_contracts_invalid")
    for contract in contracts:
        if not isinstance(contract, dict) or set(contract) != {"source_path", "entrypoint", "argument_names"}:
            raise ValueError("candidate_script_contract_invalid")
        path = str(_path(contract["source_path"]))
        names = contract["argument_names"]
        if (not path.endswith(".py") or not isinstance(contract["entrypoint"], str)
                or _ENTRYPOINT.fullmatch(contract["entrypoint"]) is None
                or not isinstance(names, list)
                or any(not isinstance(name, str) or _ARGUMENT_NAME.fullmatch(name) is None for name in names)
                or len(names) != len(set(names))):
            raise ValueError("candidate_script_contract_invalid")
    return contracts


def _entry(loader, source_path, entrypoint):
    entry = getattr(loader.load(source_path), entrypoint, None)
    if not callable(entry):
        raise ValueError("candidate_entry_unavailable")
    return entry


def _check_script_contracts(loader, contracts):
    if contracts is None:
        return {}
    for contract in contracts:
        entry = _entry(loader, contract["source_path"], contract["entrypoint"])
        # Match the real keyword-only dispatch without executing the business entry.
        try:
            inspect.signature(entry).bind(**{name: None for name in contract["argument_names"]})
        except (TypeError, ValueError) as error:
            raise ValueError("candidate_script_arguments_invalid") from error
    encoded = json.dumps(contracts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"script_contracts_checked": len(contracts), "script_contracts_hash": hashlib.sha256(encoded).hexdigest()}


def execute_json(payload_json):
    """Return data only; the native owner, not this result, issues bound receipts."""
    if not isinstance(payload_json, str) or len(payload_json.encode("utf-8")) > 4 * 1024 * 1024:
        raise ValueError("candidate_request_budget")
    payload = json.loads(payload_json)
    if (not isinstance(payload, dict) or not isinstance(payload.get("operation"), str)
            or payload["operation"] not in {"run", "test"}):
        raise ValueError("candidate_operation_invalid")
    if payload["operation"] == "run":
        if set(payload) != {"operation", "files", "source_path", "entrypoint", "arguments"}:
            raise ValueError("candidate_request_invalid")
    elif set(payload) not in ({"operation", "files"}, {"operation", "files", "script_contracts"}):
        raise ValueError("candidate_request_invalid")
    contracts = _script_contracts(payload) if payload["operation"] == "test" else None
    loader = _CandidateLoader(payload.get("files"))
    before = set(sys.modules)
    quiet = _QuietOutput()
    sys.meta_path.append(loader)
    try:
        with redirect_stdout(quiet), redirect_stderr(quiet):
            if payload["operation"] == "run":
                if (not isinstance(payload["entrypoint"], str) or not payload["entrypoint"].isidentifier()
                        or not isinstance(payload["arguments"], dict)):
                    raise ValueError("candidate_entry_invalid")
                entry = _entry(loader, payload["source_path"], payload["entrypoint"])
                value = entry(**payload["arguments"])
                result = {"completed": True, "output": value if isinstance(value, dict) else {"result": value}}
            else:
                contract_result = _check_script_contracts(loader, contracts)
                suite = unittest.TestSuite()
                for path in sorted(loader.files):
                    if path.startswith("tests/") and PurePosixPath(path).name.startswith("test_") and path.endswith(".py"):
                        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(loader.load(path)))
                if suite.countTestCases() < 1:
                    raise ValueError("candidate_tests_missing")
                actual = unittest.TextTestRunner(stream=quiet, verbosity=0).run(suite)
                result = {"completed": True, "tests_run": actual.testsRun,
                    "failures": len(actual.failures), "errors": len(actual.errors),
                    "skipped": len(actual.skipped), "expected_failures": len(actual.expectedFailures),
                    "unexpected_successes": len(actual.unexpectedSuccesses),
                    "passed": actual.wasSuccessful() and actual.testsRun > 0 and not actual.skipped
                        and not actual.expectedFailures, **contract_result}
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_OUTPUT_BYTES:
            raise ValueError("candidate_result_budget")
        return encoded
    finally:
        if loader in sys.meta_path:
            sys.meta_path.remove(loader)
        for name in set(sys.modules) - before:
            if name == PREFIX or name.startswith(PREFIX + "."):
                sys.modules.pop(name, None)
