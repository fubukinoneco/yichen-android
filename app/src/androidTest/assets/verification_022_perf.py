"""Opt-in synthetic identity only. Instrument current-thread call shapes, never arguments."""
import json
import statistics
import sys
import time
from collections import Counter


def measure(data_dir):
    import android_bridge as bridge
    if sys.getprofile() is not None:
        raise RuntimeError("perf.existing_profiler")
    def stamp():
        return time.monotonic_ns()
    def ms(delta):
        return round(delta / 1000000, 2)
    def sample():
        t = stamp()
        bridge.prepare_local(data_dir)
        p = stamp()
        raw = bridge.component_invoke("skill", "snapshot", "{}")
        r = stamp()
        result = json.loads(raw)
        assert isinstance(result["skills"], list) and len(result["skills"]) >= 7
        return [ms(p-t), ms(r-p), ms(stamp()-r)]
    existing = bridge._owner is not None
    first = sample()
    warm = [sample() for _ in range(5)]
    counts = Counter()
    def profile(frame, event, arg):
        if event == "call":
            name = frame.f_code.co_name
            if name in {"_require_owner", "_require_identity", "authorize", "prepare_local",
                        "inspection_snapshot", "cards", "invoke_skill_catalog"}:
                counts[frame.f_globals.get("__name__", "").split(".")[-1]+"."+name] += 1
        elif event == "c_call" and type(getattr(arg, "__self__", None)).__module__ == "sqlite3":
            name = getattr(arg, "__name__", "")
            if name in {"execute", "executemany", "executescript"}:
                counts["sqlite3."+name] += 1
    try:
        sys.setprofile(profile)
        sample()
    finally:
        sys.setprofile(None)
    return json.dumps({"test_only": True, "owner_already_present": existing,
        "columns": ["prepare_local_ms", "catalog_bridge_ms", "decode_verify_ms"],
        "first": first, "warm_samples": warm,
        "warm_median": [statistics.median(col) for col in zip(*warm)],
        "counts_one_separate_warm_sample_current_thread": counts})


def cold_attribution(data_dir):
    import android_bridge as bridge
    import cProfile
    if bridge._owner is not None or sys.getprofile() is not None:
        raise RuntimeError("perf.fresh_local_owner_required")
    profiler = cProfile.Profile()
    start = time.monotonic()
    profiler.enable()
    try:
        bridge.prepare_local(data_dir)
    finally:
        profiler.disable()
    total = round((time.monotonic()-start)*1000, 2)
    methods = []
    for stat in profiler.getstats():
        code = stat.code
        if isinstance(code, str):
            continue
        path = code.co_filename.replace("\\", "/").split("/")[-1]
        if not path.endswith(".py") or path.startswith("<"):
            continue
        methods.append({"module": path, "function": code.co_name, "line": code.co_firstlineno,
            "calls": stat.callcount, "inclusive_ms": round(stat.totaltime*1000, 2),
            "exclusive_ms": round(stat.inlinetime*1000, 2)})
    return json.dumps({"profiled_total_ms": total, "scope": "prepare_local_current_thread",
        "inclusive_spans_overlap": True,
        "inclusive_top": sorted(methods,key=lambda x:-x["inclusive_ms"])[:24],
        "exclusive_top": sorted(methods,key=lambda x:-x["exclusive_ms"])[:18]})
