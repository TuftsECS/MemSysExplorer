"""Discover capabilities on the execution node; absence is data, not failure."""

import argparse
import csv
import importlib.metadata
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from apps.stressors.gpu.progress import Progress
from apps.stressors.gpu.common import METADATA_ROOT, metadata_output, atomic_json, context, utc_now


TOOLS = {
    "gcc": ["gcc", "--version"], "gpp": ["g++", "--version"], "clang": ["clang", "--version"],
    "make": ["make", "--version"], "cmake": ["cmake", "--version"], "nvcc": ["nvcc", "--version"],
    "nvidia_smi": ["nvidia-smi", "--version"], "ncu": ["ncu", "--version"],
    "perf": ["perf", "--version"], "git": ["git", "--version"], "jq": ["jq", "--version"],
    "numactl": ["numactl", "--version"], "taskset": ["taskset", "--version"],
    "slurm": ["sinfo", "--version"], "pbs": ["qstat", "--version"],
    "dynamorio": ["drrun", "-version"], "sniper": ["run-sniper", "--help"],
    "pip": [sys.executable, "-m", "pip", "--version"], "python3": [sys.executable, "--version"],
    "perf_permitted": ["perf", "stat", "-e", "cycles", "--", "true"],
}


def probe(command, timeout):
    path = shutil.which(command[0])
    if not path:
        return {"available": False, "reason": f"Executable not found: {command[0]}",
                "probe": command, "probe_exit_code": 127, "version": None, "path": None}
    try:
        proc = subprocess.run([path, *command[1:]], capture_output=True, text=True, timeout=timeout)
        output = (proc.stdout + proc.stderr).strip()
        return {"available": proc.returncode == 0, "reason": None if proc.returncode == 0 else output[:2000] or f"exit {proc.returncode}",
                "probe": command, "probe_exit_code": proc.returncode, "version": output.splitlines()[0][:300] if output else None,
                "path": path, "output": output[:30000]}
    except subprocess.TimeoutExpired:
        return {"available": False, "reason": f"Probe timed out after {timeout}s", "probe": command,
                "probe_exit_code": 124, "version": None, "path": path}
    except OSError as exc:
        return {"available": False, "reason": str(exc), "probe": command,
                "probe_exit_code": 126, "version": None, "path": path}


def read_text(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def read_limit(path):
    value = read_text(path)
    return int(value) if value and value.isdigit() else None


def memory_info():
    info = {}
    for line in (read_text("/proc/meminfo") or "").splitlines():
        key, value = line.split(":", 1)
        info[key] = int(value.split()[0]) * (1024 if "kB" in value else 1)
    available = info.get("MemAvailable")
    # Resolve the process's cgroup rather than assuming it is at mount root.
    group = next((line[3:] for line in (read_text("/proc/self/cgroup") or "").splitlines() if line.startswith("0::")), "/")
    base = Path("/sys/fs/cgroup") / group.lstrip("/")
    limit, used = read_limit(base / "memory.max"), read_limit(base / "memory.current")
    if limit is not None and used is not None:
        available = min(available, max(0, limit - used)) if available is not None else max(0, limit - used)
    return {"dram_bytes": info.get("MemTotal"), "available_bytes": available,
            "swap_bytes": info.get("SwapTotal"), "hugepages_2mb": info.get("HugePages_Total"),
            "cgroup_limit_bytes": limit}


def discover(output, device, timeout):
    start = time.monotonic()
    output.mkdir(parents=True, exist_ok=True)
    current = context()
    progress = Progress("Discovery", len(TOOLS) + 9 + bool(current["scheduler_job_id"]))
    def checked(label, command, seconds=timeout):
        return progress.call(label, probe, command, seconds)
    capabilities = {name: checked(f"Check {name}", command) for name, command in TOOLS.items()}
    capabilities["modules"] = checked("Check environment modules", ["bash", "-lc", "type module >/dev/null 2>&1 && module -t avail"], timeout)
    # NVBit is a library, not a standalone program; presence cannot establish a working instrumentation tool.
    capabilities["nvbit"] = {"available": False, "reason": "No standalone NVBit probe configured; not required by microbenchmarks",
                              "version": None, "path": None, "probe": None, "probe_exit_code": None}
    gpu_command = [sys.executable, "-B", "-m", "apps.stressors.gpu.gpu_probe", str(device)]
    gpu_probe = checked("Check CUDA and PyTorch profiler", gpu_command, max(timeout, 30))
    gpu_data = {}
    if gpu_probe["available"]:
        try:
            gpu_data = json.loads(next(line for line in reversed(gpu_probe["output"].splitlines()) if line.startswith("{")))
        except (ValueError, StopIteration):
            gpu_probe["reason"] = "GPU probe did not return JSON"
    for name, key, reason_key in [("torch_cuda", "cuda_available", "cuda_reason"), ("torch_profiler", "profiler_available", "profiler_reason")]:
        available = bool(gpu_data.get(key))
        capabilities[name] = {"available": available, "path": sys.executable, "version": gpu_data.get("torch"),
                              "probe": gpu_command, "probe_exit_code": gpu_probe["probe_exit_code"],
                              "reason": None if available else gpu_data.get(reason_key) or gpu_data.get("cuda_reason") or gpu_probe.get("reason") or "Probe unavailable"}
    capabilities["cuda"] = dict(capabilities["torch_cuda"])
    capabilities["flashinfer_package"] = checked("Check FlashInfer package", [sys.executable, "-c", "import importlib.metadata; print(importlib.metadata.version('flashinfer-python'))"], timeout)
    capabilities["transformers_gpt2"] = checked("Check Transformers GPT2 CPU forward", [sys.executable, "-B", "-c",
        "import torch, transformers; from transformers import GPT2Config, GPT2LMHeadModel; "
        "torch.set_num_threads(1); c=GPT2Config(n_layer=1,n_head=1,n_embd=8,n_positions=8,vocab_size=16); "
        "c._attn_implementation='eager'; m=GPT2LMHeadModel(c).eval(); "
        "assert m(torch.ones((1,2),dtype=torch.long)).logits.shape == (1,2,16); print(transformers.__version__)"], max(timeout, 30))
    with progress.step("Record Python packages"):
        packages = {}
        for name in ("torch", "transformers", "tokenizers", "flashinfer-python", "flashinfer-cubin", "flashinfer-jit-cache", "numpy", "pandas", "scikit-learn", "joblib", "PyYAML",
                     "nvidia-cublas-cu12", "nvidia-cuda-runtime-cu12", "nvidia-cuda-cupti-cu12"):
            try:
                packages[name] = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                packages[name] = None
    lscpu = checked("Read CPU topology", ["lscpu", "-J"], timeout)
    cpu = {"effective_affinity_cpus": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count(),
           "machine": platform.machine(), "topology": lscpu.get("output"), "reason": lscpu.get("reason")}
    gpu_rows = checked("Read GPU telemetry", ["nvidia-smi", "--query-gpu=index,uuid,name,driver_version,memory.total,memory.free,clocks.sm,temperature.gpu,power.draw", "--format=csv,noheader,nounits"], timeout)
    telemetry = list(csv.reader(gpu_rows.get("output", "").splitlines())) if gpu_rows["available"] else []
    gpus = gpu_data.get("gpus", [])
    selected = next((gpu for gpu in gpus if gpu["index"] == device), None)
    scheduler = "slurm" if os.environ.get("SLURM_JOB_ID") or capabilities["slurm"]["available"] else "pbs" if os.environ.get("PBS_JOBID") or capabilities["pbs"]["available"] else "none"
    deadline = None
    job_details = None
    if scheduler == "slurm" and current["scheduler_job_id"]:
        job_details = checked("Read allocation limits", ["scontrol", "show", "job", "-o", current["scheduler_job_id"]], timeout)
        match = re.search(r"\bEndTime=([^ ]+)", job_details.get("output", ""))
        if match:
            try:
                deadline = datetime.fromisoformat(match[1]).astimezone(timezone.utc).timestamp()
            except ValueError:
                pass
    elif scheduler == "pbs" and current["scheduler_job_id"]:
        job_details = checked("Read allocation limits", ["qstat", "-f", current["scheduler_job_id"]], timeout)
        text = job_details.get("output", "")
        granted = re.search(r"Resource_List.walltime\s*=\s*(\d+):(\d+):(\d+)", text)
        elapsed = re.search(r"resources_used.walltime\s*=\s*(\d+):(\d+):(\d+)", text)
        if granted and elapsed:
            seconds = lambda m: sum(int(x) * scale for x, scale in zip(m.groups(), (3600, 60, 1)))
            deadline = time.time() + max(0, seconds(granted) - seconds(elapsed))
    memory = memory_info()
    job = None if not current["scheduler_job_id"] else {
        "scheduler_job_id": current["scheduler_job_id"], "granted_cpus": cpu["effective_affinity_cpus"],
        "granted_gpus": len(gpus), "allocation_node_list": [current["hostname"]],
        "cuda_visible_devices": current["cuda_visible_devices"], "deadline_epoch_s": deadline,
        "time_remaining_s": max(0, deadline - time.time()) if deadline else None,
        "details": job_details}
    report = {"schema_version": 1, "hostname": current["hostname"], "boot_id": current["boot_id"], "context": current,
              "discovered_at_utc": utc_now(), "capabilities": capabilities, "cpu": cpu, "memory": memory,
              "gpus": gpus, "selected_gpu": selected, "selected_device": device,
              "gpu_telemetry": {"columns": ["index", "uuid", "name", "driver_version", "memory_total_mb", "memory_free_mb", "clock_sm_mhz", "temperature_c", "power_w"],
                                "rows": telemetry, "reason": gpu_rows.get("reason")},
              "driver_version": telemetry[0][3].strip() if telemetry else None,
              "cuda_build": gpu_data.get("cuda_build"), "job": job, "scheduler": {"kind": scheduler},
              "modules": {"loaded": os.environ.get("LOADEDMODULES"), "available": capabilities["modules"].get("output")},
              "perf": {"paranoid": read_text("/proc/sys/kernel/perf_event_paranoid")},
              "shell": {"login": os.environ.get("SHELL"), "bash_available": bool(shutil.which("bash"))},
              "python": {"executable": sys.executable, "version": platform.python_version(), "venv": os.environ.get("VIRTUAL_ENV"), "packages": packages},
              "storage": [{"path": str(output), "writable": True, "free_bytes": shutil.disk_usage(output).free,
                           "fs": checked("Check output filesystem", ["stat", "-f", "-c", "%T", str(output)], timeout).get("output")}],
              "warnings": [f"{name}: {cap['reason']}" for name, cap in capabilities.items() if not cap["available"]]}
    report["discovery_duration_s"] = time.monotonic() - start
    with progress.step("Write environment report and shell files"):
        atomic_json(output / "env_report.json", report)
        value = str((output / "env_report.json").resolve())
        if any(char in value for char in "\n\r"):
            raise ValueError("Output path must not contain newlines")
        (output / "env.sh").write_text(f"export MICROBENCHMARKS_ENV_REPORT={shlex.quote(value)}\n")
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`").replace("!", "\\!")
        (output / "env.csh").write_text(f'setenv MICROBENCHMARKS_ENV_REPORT "{escaped}"\n')
    print(f"Discovery: {output / 'env_report.json'}")
    print(f"GPU: {selected['name'] if selected else 'unavailable'}; scheduler: {scheduler}")
    for name in ("torch_cuda", "torch_profiler", "flashinfer_package"):
        print(f"  {name}: {capabilities[name]['available']} {capabilities[name].get('reason') or ''}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=METADATA_ROOT / "discovery/gpu_env")
    parser.add_argument("--device", type=int, default=0, help="Logical CUDA device in the current allocation")
    parser.add_argument("--timeout", type=float, default=10)
    args = parser.parse_args()
    if args.device < 0 or args.timeout <= 0:
        parser.error("device must be nonnegative and timeout must be positive")
    try:
        discover(metadata_output(args.output), args.device, args.timeout)
    except (OSError, ValueError) as exc:
        print(f"Cannot write discovery outputs: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
