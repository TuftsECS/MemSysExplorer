"""Standard-library artifact, preflight, and trace helpers."""

import hashlib
import json
import math
import os
import socket
import tempfile
from datetime import datetime, timezone
from pathlib import Path


FAMILIES = ("gemm", "rmsnorm", "siluandmul", "fa2_ragged", "fa2_paged")
WORKSPACE_BYTES = 128 * 1024**2
REFERENCE_BYTES = 128 * 1024**2
METADATA_ROOT = Path(__file__).resolve().parents[3] / "results" / "gpu_stressor"


def metadata_output(path):
    """Keep generated experiment artifacts in the GPU stressor results directory."""
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(METADATA_ROOT.resolve()):
        raise ValueError(f"Output must be inside {METADATA_ROOT}; received {path}")
    return resolved


def encode(value):
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def file_hash(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text())


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encode(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def context():
    # Identity checks only: no capability probing in execution.
    boot = Path("/proc/sys/kernel/random/boot_id")
    return {"hostname": socket.gethostname(), "boot_id": boot.read_text().strip() if boot.exists() else None,
            "scheduler_job_id": os.environ.get("SLURM_JOB_ID") or os.environ.get("PBS_JOBID"),
            "cuda_visible_devices": os.environ.get("CUDA_VISIBLE_DEVICES")}


def load_env_report(path, current=None, now=None):
    report = read_json(path)
    if report.get("schema_version") != 1:
        raise ValueError("Unsupported environment schema; run discover")
    current = current or context()
    for field in ("hostname", "boot_id", "scheduler_job_id", "cuda_visible_devices"):
        if report["context"].get(field) != current.get(field):
            raise ValueError(f"Environment context changed ({field}); run discover in this allocation")
    age = ((now or datetime.now(timezone.utc)) - datetime.fromisoformat(report["discovered_at_utc"])).total_seconds()
    if not 0 <= age <= 86400:
        raise ValueError("Environment report is stale; run discover")
    return report


def require(report, name):
    cap = report.get("capabilities", {}).get(name, {})
    if not cap.get("available", False):
        raise ValueError(f"{name}: {cap.get('reason', 'not discovered')}")
    return cap


def validate_case(case):
    if case["family"] not in FAMILIES or case["dtype"] != "bfloat16":
        raise ValueError("Only the baseline BF16 operator families are supported")
    shape = case["shape"]
    values = [v for v in shape.values() if isinstance(v, int)]
    if any(v <= 0 for v in values):
        raise ValueError("Shape dimensions must be positive")
    if case["family"] == "siluandmul" and shape["dim"] % 2:
        raise ValueError("SiLU input width must be even")
    if case["family"].startswith("fa2"):
        q, k = shape["q_lengths"], shape["kv_lengths"]
        if len(q) != shape["bs"] or len(k) != shape["bs"] or any(x <= 0 for x in q + k):
            raise ValueError("Attention lengths must be positive and match bs")
        if shape["nh"] % shape["nkv"]:
            raise ValueError("Query heads must be divisible by KV heads")


def memory_estimate(case):
    """Conservative tensor/reference budgets; runtime OOM is still recorded."""
    s = case["shape"]
    if case["family"] == "gemm":
        inputs = [s["M"] * s["K"], s["K"] * s["N"]]
        output = s["M"] * s["N"]
    elif case["family"] in ("rmsnorm", "siluandmul"):
        inputs = [s["seq"] * s["dim"], s["dim"] if case["family"] == "rmsnorm" else 0]
        output = inputs[0] if case["family"] == "rmsnorm" else inputs[0] // 2
    else:
        page = case["settings"]["page_size_tokens"]
        tokens = sum(((k + page - 1) // page) * page for k in s["kv_lengths"]) if case["family"] == "fa2_paged" else sum(s["kv_lengths"])
        inputs = [sum(s["q_lengths"]) * s["nh"] * s["hd"], tokens * s["nkv"] * s["hd"]] * 1
        inputs.append(inputs[1])
        output = inputs[0]
    gpu = 2 * (sum(inputs) + output) + REFERENCE_BYTES + WORKSPACE_BYTES + 256 * 1024**2
    if case["family"] == "fa2_paged":
        gpu += 2 * sum(inputs[1:])  # Temporary ragged K/V during page packing.
    return {"gpu_bytes": gpu, "host_bytes": 6 * max(inputs) + 128 * 1024**2}


def runtime_identity(report):
    gpu = report.get("selected_gpu") or {}
    identity = {k: gpu.get(k) for k in ("uuid", "name", "total_memory_bytes", "num_sms", "compute_capability")}
    return {"hostname": report["hostname"], "gpu": identity,
            "python": report["python"]["version"], "packages": report["python"]["packages"],
            "cuda_build": report.get("cuda_build"), "driver": report.get("driver_version")}
