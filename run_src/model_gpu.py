"""Offline analysis of CUDA target-stream timing and independent pressure probes."""
import hashlib
import json
import math
import statistics
from pathlib import Path

from apps.stressors.gpu.common import digest


def validate(workload):
    cases = workload["cases"]
    if not cases or len({c["case_id"] for c in cases}) != len(cases):
        raise ValueError("Workload must have nonempty cases with unique IDs")
    for c in cases:
        for key in ("family", "dtype", "shape", "settings"):
            if key not in c:
                raise ValueError(f"Missing case field {key}")
        if type(c.get("count", 1)) is not int or c.get("count", 1) < 1:
            raise ValueError("Case count must be a positive integer")
        values = [v for v in c["shape"].values() if isinstance(v, (int, float))]
        if any(type(v) is not int or v <= 0 for v in values):
            raise ValueError("Shape dimensions must be positive integers")
    return workload


REQUIRED_SESSIONS = 3
APPROXIMATION = (
    "Software memory pressure; independently calibrated effective-service "
    "approximation, not a physical HBM bandwidth or access-latency intervention. "
    "Contention can also affect L2, queueing, clocks and latency hiding."
)


def positive(value):
    return (type(value) in (int, float) and math.isfinite(value) and value > 0)


def pressure_key(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("blocks_per_sm must be finite and nonnegative")
    return format(value, ".12g")


def _load(path, sources):
    path = Path(path).resolve()
    # Hash precisely the snapshot read, even when a live controller atomically
    # replaces its manifest between file operations.
    raw = path.read_bytes()
    value = json.loads(raw)
    sources[str(path)] = hashlib.sha256(raw).hexdigest()
    return value


def _artifact_path(run, value):
    """Resolve only recorded paths; downloaded runs retain relative artifacts."""
    path = (run / value).resolve()
    if not path.is_relative_to(run):
        raise ValueError("Referenced measurement must reside inside the run directory")
    return path


def _result(run, point, sources):
    result = point.get("result")
    if isinstance(result, dict):
        return result
    if isinstance(result, str):
        return _load(_artifact_path(run, result), sources)
    directory = point.get("artifact_dir")
    if directory:
        return _load(_artifact_path(run, Path(directory) / "result.json"), sources)
    raise ValueError("No result or artifact_dir recorded")


def _summary(values, expected, issues):
    complete = len(values) == expected and not issues
    vals = list(values.values())
    return {
        "status": "complete" if complete else "incomplete",
        "expected_sessions": expected,
        "completed_sessions": len(values),
        "session_values": {str(k): v for k, v in sorted(values.items())},
        "value": statistics.median(vals) if complete else None,
        "partial_median": statistics.median(vals) if vals else None,
        "minimum": min(vals) if complete else None,
        "maximum": max(vals) if complete else None,
        "reasons": issues,
    }


def summarize_run(run):
    """Read serialized results; no CUDA, predictors or plotting imports."""
    run = Path(run).resolve()
    sources = {}
    config = _load(run / "config.json", sources)
    manifest = _load(run / "manifest.json", sources)
    if manifest.get("config_sha256") and manifest["config_sha256"] != digest(config):
        raise ValueError("Manifest/config identity mismatch")
    plan = config.get("plan", config)
    planned = plan.get("sessions", REQUIRED_SESSIONS)
    if type(planned) is not int or planned < 1:
        raise ValueError("Expected a positive integer session count")
    # Preserve the three-session qualification floor for short pilots.
    expected = max(planned, REQUIRED_SESSIONS)
    cases = plan.get("cases", config.get("cases", []))
    validate({"cases": cases})
    cases_by_id = {c["case_id"]: c for c in cases}
    points = manifest["points"]
    if isinstance(points, dict):
        points = [dict(point, point_id=key) for key, point in points.items()]
    if not isinstance(points, list):
        raise ValueError("Manifest points must be a dictionary or list")
    levels = set()
    for value in plan.get("pressure_levels", []):
        levels.add(pressure_key(value))
    groups, receipts = {}, []
    for point in points:
        key = pressure_key(point["blocks_per_sm"])
        levels.add(key)
        kind = point["kind"]
        if kind not in ("calibration", "operator"):
            continue
        case_id = point.get("case_id") if kind == "operator" else None
        if kind == "operator" and case_id not in cases_by_id:
            raise ValueError(f"Unknown manifest case: {case_id}")
        group = groups.setdefault((kind, key, case_id), [])
        group.append(point)
    if "0" not in levels:
        raise ValueError("Missing pressure-off baseline level")
    calibration, operators = [], []
    for key in sorted(levels, key=float):
        for kind, case_id in [("calibration", None)] + [
            ("operator", c["case_id"]) for c in cases
        ]:
            group = groups.get((kind, key, case_id), [])
            fields = ("read", "copy") if kind == "calibration" else ("measured_us",)
            observations = {field: {} for field in fields}
            issues = {field: [] for field in fields}
            seen = set()
            for point in group:
                session = point.get("session")
                reason = None
                result = {}
                if type(session) is not int or not 1 <= session <= planned:
                    reason = "Invalid session identity"
                elif session in seen:
                    reason = f"Duplicate session {session}"
                if type(session) is int:
                    seen.add(session)
                if not reason and point.get("state") != "done":
                    reason = point.get("reason") or f"Point state: {point.get('state')}"
                if not reason:
                    try:
                        result = _result(run, point, sources)
                        if result.get("state", "done") != "done":
                            reason = result.get("reason") or "Worker result is not done"
                    except (OSError, ValueError, TypeError) as exc:
                        reason = f"{type(exc).__name__}: {exc}"
                receipt = dict(
                    point_id=point.get("point_id"), kind=kind, blocks_per_sm=float(key),
                    case_id=case_id, session=session, state=point.get("state"),
                    artifact_dir=point.get("artifact_dir"), reason=reason,
                )
                receipts.append(receipt)
                for field in fields:
                    value = (result.get("probes", {}).get(field, {}).get("bandwidth_GB_s")
                             if kind == "calibration" else result.get("measured_us"))
                    if reason or not positive(value):
                        issues[field].append(reason or f"Invalid or absent {field}")
                    else:
                        observations[field][session] = value
            summaries = {
                field: _summary(observations[field], expected, issues[field])
                for field in fields
            }
            if kind == "calibration":
                calibration.append({"blocks_per_sm": float(key), "probes": summaries})
            else:
                c = cases_by_id[case_id]
                stats = summaries["measured_us"]
                operators.append({
                    "case_id": case_id, "family": c["family"], "dtype": c["dtype"],
                    "shape": c["shape"], "blocks_per_sm": float(key),
                    "status": stats["status"], "measured_us": stats["value"],
                    "minimum_session_us": stats["minimum"],
                    "maximum_session_us": stats["maximum"],
                    "partial_median_us": stats["partial_median"],
                    "session_medians_us": stats["session_values"],
                    "completed_sessions": stats["completed_sessions"],
                    "expected_sessions": expected, "reasons": stats["reasons"],
                })
    return {
        "schema_version": 1, "run": str(run), "config": config,
        "config_sha256": digest(config), "sources_sha256": sources,
        "scope": APPROXIMATION,
        "calibration_scope": "Independent streaming logical bytes per CUDA-event time; not DRAM counters",
        "timing_scope": "Target-stream operator CUDA-event timing; excludes setup",
        "aggregation": f"Median of {expected} independently executed session medians; incomplete values remain null",
        "calibration": calibration, "operators": operators, "point_receipts": receipts,
    }


def evaluate(config):
    """Read a run directory and report operator slowdown at each pressure.

    Each operator is compared with its own pressure-off median in this run.
    Partial measurements are diagnostic only and never populate the ratio.
    """
    if not isinstance(config, dict) or set(config) - {"action", "records"}:
        raise ValueError("Expected action and records for GPU stressor analysis")
    if config.get("action", "analyze") != "analyze":
        raise ValueError("Only offline analysis is available here. Use the stressor CLI for collection.")
    if not isinstance(config.get("records"), (str, Path)) or not str(config["records"]).strip():
        raise ValueError("records must name a run directory containing config.json and manifest.json")
    report = summarize_run(config["records"])
    baseline = {item["case_id"]: item["measured_us"]
                for item in report["operators"] if item["blocks_per_sm"] == 0}
    for item in report["operators"]:
        reference = baseline.get(item["case_id"])
        item["baseline_us"] = reference
        item["latency_ratio"] = (item["measured_us"] / reference
                                 if reference and item["measured_us"] else None)
    return report
