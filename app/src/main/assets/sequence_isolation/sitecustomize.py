"""Fixed signed-APK extension loader for the isolated runtime feasibility probe."""
import importlib.machinery
import importlib.util
import json
import os
import sys

_ALLOWED = frozenset({"_bz2", "_ctypes", "_datetime", "_lzma", "_opcode", "_random",
    "_struct", "binascii", "math", "mmap", "zlib", "java.chaquopy"})
_raw = os.environ.pop("YICHEN_SEQUENCE_NATIVE_LIBRARIES", "")
_paths = json.loads(_raw)
if (not isinstance(_paths, dict) or set(_paths) != _ALLOWED
        or any(not isinstance(path, str)
            or not path.startswith("/data/app/") or "/../" in path
            or not path.endswith("/libsequence_py_" + name.replace(".", "_") + ".so")
            for name, path in _paths.items())):
    raise RuntimeError("sequence_bootstrap_native_inventory_invalid")


class _RuntimeNativeFinder:
    def find_spec(self, fullname, path=None, target=None):
        source = _paths.get(fullname)
        if source is None:
            return None
        loader = importlib.machinery.ExtensionFileLoader(fullname, source)
        return importlib.util.spec_from_file_location(fullname, source, loader=loader)


sys.dont_write_bytecode = True
sys.meta_path.insert(0, _RuntimeNativeFinder())
