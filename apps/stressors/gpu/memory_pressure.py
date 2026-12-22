"""Fixed-SM operator experiments under independently characterized memory pressure.

All GPU execution is opt-in: plan -> build -> discover -> prepare -> run.
This is software-induced memory contention, not a physical HBM frequency knob.
"""
import argparse
import copy
import math
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import time
from collections import Counter

from apps.stressors.gpu.common import (
    FAMILIES, atomic_json, digest, file_hash, load_env_report,
    memory_estimate, metadata_output, read_json, require, runtime_identity,
    utc_now, validate_case,
)
from apps.stressors.gpu.runner import HELD_LOCKS, ROOT, exclusive, terminate_group

DEFAULT_CASES = ROOT / "configs/gpu_stressor/operators.json"
PRESSURE_MODES = ("read_host", "compute_host", "read_device")
SCOPE = ("Fixed target SM allocation with software-generated streaming memory pressure. "
         "Independent probe throughput is not physical HBM bandwidth; cache and queueing "
         "effects remain coupled. New target-stream timing protocol, not paper reproduction.")


def positive(value, name, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    if integer and type(value) is not int:
        raise ValueError(f"{name} must be an integer")
    return value


def validate_pressure_case(case):
    if case.get("family") not in FAMILIES:
        raise ValueError(f"Unsupported pressure operator: {case.get('family')}")
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", case.get("case_id", "")):
        raise ValueError("Case ID must be a safe nonempty file identifier")
    if type(case.get("input_seed")) is not int:
        raise ValueError("Expected an integer input_seed")
    if not isinstance(case.get("settings"), dict) or not case["settings"].get("implementation"):
        raise ValueError("Expected settings.implementation")
    for value in case["shape"].values():
        for v in (value if isinstance(value, list) else [value]):
            positive(v, "shape", integer=True)
    validate_case(case)


def case_budget(case):
    validate_pressure_case(case)
    return memory_estimate(case)


def validate_plan(plan):
    if plan.get("schema_version") != 1 or plan.get("kind") != "memory_pressure_plan":
        raise ValueError("Invalid memory-pressure plan")
    if plan.get("pressure_mode", "read_host") not in PRESSURE_MODES:
        raise ValueError(f"pressure_mode must be one of {PRESSURE_MODES}")
    for name in ("target_sms", "sessions", "samples", "warmups", "threads",
                 "stressor_footprint_mib", "probe_footprint_mib"):
        positive(plan[name], name, integer=True)
    positive(plan["pressure_duration_ms"], "pressure_duration_ms", integer=True)
    if not 50 <= plan["pressure_duration_ms"] <= 10000 or plan["threads"] > 1024 or plan["threads"] % 32:
        raise ValueError("Pressure duration must be 50..10000ms; threads a warp multiple <=1024")
    if plan["samples"] > 1000 or plan["warmups"] > 1000:
        raise ValueError("Samples and warmups must each be <=1000")
    levels = plan.get("pressure_levels", [])
    if not levels or 0 not in levels or len(set(levels)) != len(levels):
        raise ValueError("Pressure levels must be unique and include the pressure-off baseline 0")
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x < 0 or x > 32 for x in levels):
        raise ValueError("Pressure levels must be finite blocks/SM between 0 and 32")
    if len({f"{v:g}" for v in levels}) != len(levels):
        raise ValueError("Pressure levels must have distinct serialized point IDs")
    if not plan.get("cases"):
        raise ValueError("Plan contains no supported operators")
    ids = set()
    for case in plan["cases"]:
        validate_pressure_case(case)
        if case["case_id"] in ids:
            raise ValueError("Duplicate operator identity")
        ids.add(case["case_id"])
    durations = plan.get("case_pressure_duration_ms", {})
    if not isinstance(durations, dict) or not set(durations) <= ids:
        raise ValueError("case_pressure_duration_ms must map only selected case IDs")
    for value in durations.values():
        if type(value) is not int or not 50 <= value <= 10000:
            raise ValueError("Per-case pressure duration must be an integer within 50..10000ms")
    return plan


def make_plan(args):
    path = Path(args.cases)
    cases = read_json(path)["cases"]
    sources = {"cases": {"path": str(path), "sha256": file_hash(path)}}
    if args.families:
        families = set(args.families.split(","))
        if not families <= {c["family"] for c in cases}:
            raise ValueError("Unknown or unavailable operator family")
        cases = [c for c in cases if c["family"] in families]
    if args.case_ids:
        ids = set(args.case_ids.split(","))
        if not ids <= {c["case_id"] for c in cases}:
            raise ValueError("Unknown case ID")
        cases = [c for c in cases if c["case_id"] in ids]
    elif args.preset != "all":
        selected = []
        for family in sorted({c["family"] for c in cases}):
            population = sorted((c for c in cases if c["family"] == family),
                                key=lambda c: (case_budget(c)["gpu_bytes"], c["case_id"]))
            indexes = [0] if args.preset == "smoke" else sorted({0, len(population)//2, len(population)-1})
            selected.extend(population[i] for i in indexes)
        cases = selected
    plan = dict(schema_version=1, kind="memory_pressure_plan", scope=SCOPE,
                suite="bf16", preset=args.preset, cases=cases, unsupported=[],
                source_inputs=sources, target_sms=args.target_sms, sessions=args.sessions,
                samples=args.samples, warmups=args.warmups, threads=args.threads,
                pressure_levels=[float(x) for x in args.pressure_levels.split(",")],
                stressor_footprint_mib=args.stressor_footprint_mib,
                probe_footprint_mib=args.probe_footprint_mib,
                pressure_duration_ms=args.pressure_duration_ms,
                pressure_mode=getattr(args, "pressure_mode", "read_host"))
    validate_plan(plan)
    output = metadata_output(args.output)
    if output.exists():
        raise ValueError("Plan output exists; select a fresh file")
    atomic_json(output, plan)
    print(f"{output}: {len(cases)} cases; families {dict(Counter(c['family'] for c in cases))}")
    return 0


def code_hashes():
    # Bind execution code. Offline plotting/join changes do not alter a GPU
    # measurement and must not invalidate an otherwise resumable campaign.
    folder = Path(__file__).parent
    files = [*folder.glob("*.py"), folder / "pressure_native.cu"]
    return {str(p.relative_to(ROOT)): file_hash(p) for p in sorted(set(files)) if p.is_file()}


def gpu_lock(report):
    uuid = (report.get("selected_gpu") or {}).get("uuid")
    if not uuid:
        raise ValueError("Discovery has no GPU UUID")
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", uuid)
    return Path(os.environ.get("TMPDIR", "/tmp")) / f"microbenchmarks-{os.getuid()}-{safe}.lock"


def allocation_guard(report, time_budget=None):
    if report.get("scheduler", {}).get("kind", "none") != "none" and not report.get("job"):
        raise ValueError("Discover and execute inside an existing scheduler allocation")
    deadline = (report.get("job") or {}).get("deadline_epoch_s")
    if time_budget is not None:
        positive(time_budget, "time_budget")
        deadline = min(deadline or float("inf"), time.time() + time_budget)
    if report.get("job") and deadline is None:
        raise ValueError("Allocation deadline unknown; supply a conservative --time-budget")
    return deadline


def invoke_worker(request, directory, timeout, environment=None):
    module = "apps.stressors.gpu.pressure_worker"
    directory.mkdir(parents=True, exist_ok=False)
    atomic_json(directory / "request.json", request)
    command = [sys.executable, "-B", "-m", module,
               "--request", str(directory / "request.json"), "--output", str(directory)]
    atomic_json(directory / "command.json", command)
    process = None
    try:
        with (directory / "stdout.log").open("w") as stdout, (directory / "stderr.log").open("w") as stderr:
            process = subprocess.Popen(command, cwd=ROOT, env=environment, stdout=stdout, stderr=stderr,
                                       start_new_session=True, pass_fds=tuple(HELD_LOCKS))
            try:
                rc = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                terminate_group(process)
                result = {"state": "failed", "reason": f"Worker timed out after {timeout}s"}
            else:
                path = directory / "result.json"
                result = read_json(path) if path.exists() else {"state": "failed", "reason": f"Worker exit {rc} without result"}
                if rc != 0 and result.get("state") == "done":
                    result = {"state": "failed", "reason": f"Worker exit {rc} contradicts result"}
    except BaseException:
        if process is not None and process.poll() is None:
            terminate_group(process)
        raise
    result["artifact_dir"] = str(directory)
    return result


def discover(args):
    from apps.stressors.gpu.discover_env import discover as base_discover
    from apps.stressors.gpu.pressure_native import verify_build
    output = metadata_output(args.output)
    output.mkdir(parents=True, exist_ok=True)
    if args.base_report:
        report = copy.deepcopy(load_env_report(args.base_report))
    else:
        base_discover(output, 0, min(args.timeout, 10))
        report = read_json(output / "env_report.json")
    if report.get("selected_device") != 0:
        raise ValueError("This experiment uses logical device 0; set CUDA_VISIBLE_DEVICES before discovery")
    if Path(report["python"]["executable"]).resolve() != Path(sys.executable).resolve():
        raise ValueError("Use the discovery Python interpreter")
    library = Path(args.library).resolve()
    request = dict(kind="probe", library=str(library), target_sms=args.target_sms,
                   stressor_footprint_mib=8, probe_footprint_mib=8,
                   blocks_per_sm=1.0, threads=256, pressure_duration_ms=2000, samples=3, warmups=2,
                   pressure_mode=getattr(args, "pressure_mode", "read_host"))
    cap = dict(available=False, reason=None, path=str(library),
               version="pressure-v1/" + request["pressure_mode"],
               probe=request, probe_exit_code=None)
    result, build_receipt = {}, None
    try:
        require(report, "torch_cuda")
        allocation_guard(report, args.timeout + 20)
        if not library.is_file():
            raise ValueError("Native library missing; run the explicit build command")
        build_receipt = verify_build(library)
        with exclusive(gpu_lock(report)):
            probe_dir = output / f"green_probe_{time.time_ns()}"
            result = invoke_worker(request, probe_dir, args.timeout)
        cap.update(available=result.get("state") == "done", probe_exit_code=0 if result.get("state") == "done" else 1,
                   reason=result.get("reason"), result_path=str(probe_dir / "result.json"))
    except (ValueError, OSError, KeyError) as exc:
        cap["reason"] = str(exc)
        cap["probe_exit_code"] = 1
    if not cap["available"] and not cap["reason"]:
        cap["reason"] = "Green Context interoperability/pressure probe did not complete"
    report["capabilities"]["green_contexts"] = cap
    report["capabilities"]["memory_pressure_streams"] = dict(cap)
    report["memory_pressure"] = dict(
        library=str(library), library_sha256=file_hash(library) if library.is_file() else None,
        code_sha256=code_hashes(), requested_target_sms=args.target_sms,
        green_context=result.get("green_context"), discovery_probe=result,
        build_verification=build_receipt, scope=SCOPE, pressure_mode=request["pressure_mode"],
    )
    atomic_json(output / "env_report.json", report)
    value = str(output / "env_report.json")
    (output / "env.sh").write_text("export MEMORY_PRESSURE_ENV_REPORT=" + shlex.quote(value) + "\n")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`").replace("!", "\\!")
    (output / "env.csh").write_text(f'setenv MEMORY_PRESSURE_ENV_REPORT "{escaped}"\n')
    print(f"green_contexts: {cap['available']} {cap.get('reason') or ''}\n{output / 'env_report.json'}")
    return 0  # Capability absence is a recorded discovery result.


def pressure_report(path, target_sms=None, pressure_mode=None):
    from apps.stressors.gpu.pressure_native import verify_build
    report = load_env_report(path)
    for cap in ("python3", "torch_cuda", "green_contexts", "memory_pressure_streams"):
        require(report, cap)
    if report.get("selected_device") != 0:
        raise ValueError("Only logical CUDA device 0 is admitted")
    if Path(report["python"]["executable"]).resolve() != Path(sys.executable).resolve():
        raise ValueError("Use the Python executable recorded in discovery")
    p = report["memory_pressure"]
    executed_mode = p.get("discovery_probe", {}).get("pressure_mode", "read_host")
    if p.get("pressure_mode", executed_mode) != executed_mode:
        raise ValueError("Discovery pressure mode disagrees with its executed probe")
    if pressure_mode is not None and (
            pressure_mode not in PRESSURE_MODES or executed_mode != pressure_mode):
        raise ValueError("Plan pressure mode differs from the executed discovery probe; rediscover that mode")
    if target_sms is not None and p["requested_target_sms"] != target_sms:
        raise ValueError("Plan SM request differs from the executed discovery probe")
    if p["code_sha256"] != code_hashes() or p["library_sha256"] != file_hash(p["library"]):
        raise ValueError("Code or native library changed; run discovery again")
    verify_build(p["library"])
    info = p.get("green_context") or {}
    if not all(type(info.get(k)) is int and info[k] > 0 for k in ("total_sms", "target_sms", "stressor_sms")):
        raise ValueError("Discovery did not record actual SM allocations")
    if info["total_sms"] != report["selected_gpu"]["num_sms"] or info["target_sms"] + info["stressor_sms"] > info["total_sms"]:
        raise ValueError("Green Context allocation disagrees with the selected GPU")
    return report


def enumerate_points(plan):
    points = {}
    for session in range(1, plan["sessions"] + 1):
        # Calibration always precedes its operator population. Alternate pressure order
        # across sessions; never select cases by model prediction or error.
        levels = plan["pressure_levels"] if session % 2 else list(reversed(plan["pressure_levels"]))
        for level in levels:
            prefix = f"pressure_{level:g}.session{session}"
            points[prefix + ".calibration"] = dict(
                kind="calibration", blocks_per_sm=level, session=session, state="pending", attempt=0)
            for case in sorted(plan["cases"], key=lambda c: digest([session, c["case_id"]])):
                points[prefix + "." + case["case_id"]] = dict(
                    kind="operator", blocks_per_sm=level, session=session,
                    case_id=case["case_id"], state="pending", attempt=0)
    return points


def initialize(output, plan, report):
    # Stream handles identify one discovery process, not a reproducible device
    # allocation. Probe footprints also belong to discovery; the run's own
    # footprints are already bound in plan. Keep the full native info in env.
    discovered_green_context = report["memory_pressure"]["green_context"]
    stable_green_context = {key: discovered_green_context[key] for key in (
        "native_abi_version", "total_sms", "target_sms", "stressor_sms",
        "driver_version", "split_flags", "stressor_partition",
    ) if key in discovered_green_context}
    config = dict(schema_version=1, plan=plan, plan_sha256=digest(plan), scope=SCOPE,
                  runtime_identity=runtime_identity(report),
                  green_context=stable_green_context,
                  library_sha256=report["memory_pressure"]["library_sha256"], code_sha256=code_hashes())
    path = output / "config.json"
    if path.exists():
        if read_json(path) != config:
            raise ValueError("Run identity changed; use a fresh output directory")
    else:
        if any(output.iterdir()):
            raise ValueError("Output has artifacts without config.json; use a fresh directory")
        atomic_json(path, config)
        atomic_json(output / "cases.json", {"schema_version": 1, "cases": plan["cases"]})
        atomic_json(output / "preparation.json", dict(config_sha256=digest(config), points={
            c["case_id"]: dict(kind="prepare", case_id=c["case_id"], state="pending", attempt=0)
            for c in plan["cases"]}))
        atomic_json(output / "manifest.json", dict(config_sha256=digest(config), points=enumerate_points(plan)))
    return config


def admission(point, case, report, plan):
    require(report, "memory_pressure_streams")
    overhead = (2 * plan["stressor_footprint_mib"] + 2 * plan["probe_footprint_mib"]) * 1024**2 + 512 * 1024**2
    budget = case_budget(case) if case is not None else {"gpu_bytes": 0, "host_bytes": 0}
    if case is not None and case["family"] in ("rmsnorm", "siluandmul", "fa2_ragged", "fa2_paged"):
        require(report, "flashinfer_package")
    if overhead + budget["gpu_bytes"] > .8 * report["selected_gpu"]["free_memory_bytes"]:
        raise ValueError("Operator plus stressor/probes exceeds conservative GPU memory budget")
    available = report.get("memory", {}).get("available_bytes")
    if available is not None and budget["host_bytes"] > .8 * available:
        raise ValueError("Operator exceeds conservative host memory budget")
    return dict(operator=budget, stressor_and_probe_bytes=overhead)


def execute(args):
    output = metadata_output(args.output)
    output.mkdir(parents=True, exist_ok=True)
    plan = validate_plan(read_json(args.plan) if args.plan else read_json(output / "config.json")["plan"])
    mode = plan.get("pressure_mode", "read_host")
    report = pressure_report(args.env_report, plan["target_sms"], pressure_mode=mode)
    deadline = allocation_guard(report, args.time_budget)
    with exclusive(gpu_lock(report)), exclusive(output.parent / (output.name + ".pressure.lock")):
        config = initialize(output, plan, report)
        path = output / ("preparation.json" if args.command == "prepare" else "manifest.json")
        manifest = read_json(path)
        if manifest["config_sha256"] != digest(config):
            raise ValueError("Manifest/config identity mismatch")
        preparation = read_json(output / "preparation.json")
        if preparation["config_sha256"] != digest(config):
            raise ValueError("Preparation/config identity mismatch")
        cases = {c["case_id"]: c for c in plan["cases"]}
        atomic_json(output / "environments" / (digest(report) + ".json"), report)
        cache = output / "cache"
        cache.mkdir(exist_ok=True)
        environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1",
                           FLASHINFER_WORKSPACE_BASE=str(cache), TORCH_EXTENSIONS_DIR=str(cache / "torch"),
                           CUDA_CACHE_PATH=str(cache / "cuda"), MAX_JOBS=str(min(4, report["cpu"]["effective_affinity_cpus"])))
        if args.command == "run":
            environment["FLASHINFER_DISABLE_JIT"] = "1"
        else:
            environment.pop("FLASHINFER_DISABLE_JIT", None)
        manifest["stop_reason"] = None
        completed_now = 0
        # Dict serialization sorts keys, so restore deliberate session/pressure order.
        order = list(preparation["points"]) if args.command == "prepare" else list(enumerate_points(plan))
        for key in order:
            point = manifest["points"][key]
            if point["state"] in ("done", "skipped"):
                continue
            if point["state"] == "running":
                point.update(state="failed", reason="Recovered orphan under inherited exclusive GPU/run locks")
            if point["attempt"] >= args.max_attempts:
                continue
            if (deadline and time.time() + args.timeout + 15 >= deadline) or (
                    args.max_points is not None and completed_now >= args.max_points):
                manifest["stop_reason"] = "Reached point/time budget; remaining points retained"
                break
            current_report = pressure_report(args.env_report, plan["target_sms"], pressure_mode=mode)
            if runtime_identity(current_report) != config["runtime_identity"]:
                raise ValueError("Runtime identity changed during execution; use a fresh run")
            case = cases.get(point.get("case_id"))
            try:
                budget = admission(point, case, report, plan)
            except ValueError as exc:
                point.update(state="skipped", reason=str(exc))
                atomic_json(path, manifest)
                continue
            if point["kind"] == "operator" and preparation["points"][case["case_id"]]["state"] != "done":
                point["reason"] = "Explicit preparation incomplete; run prepare and retry"
                continue
            request = {k: plan[k] for k in ("target_sms", "samples", "warmups", "threads",
                       "stressor_footprint_mib", "probe_footprint_mib", "pressure_duration_ms")}
            request.update(kind=point["kind"], library=report["memory_pressure"]["library"],
                           cache=str(cache), pressure_mode=mode,
                           blocks_per_sm=point.get("blocks_per_sm", 0), session=point.get("session", 0),
                           expected_green_context=config["green_context"])
            if case is not None:
                request["case"] = case
                request["pressure_duration_ms"] = plan.get(
                    "case_pressure_duration_ms", {}).get(case["case_id"], plan["pressure_duration_ms"])
            if point["kind"] == "operator":
                prepared = preparation["points"][case["case_id"]]["result"]
                request["expected_identity"] = prepared.get("identity")
                request["expected_compiled_assets"] = prepared.get("compiled_assets", {})
                request["expected_libraries"] = prepared.get("libraries", {})
            point.update(state="running", attempt=point["attempt"] + 1, started_at_utc=utc_now(),
                         scheduler_job_id=report["context"]["scheduler_job_id"], controller_pid=os.getpid(),
                         environment_sha256=digest(report), admission=budget)
            atomic_json(path, manifest)
            folder = output / ("prepare" if args.command == "prepare" else "points") / key / f"attempt{point['attempt']}"
            print(f"{key} START", flush=True)
            try:
                result = invoke_worker(request, folder, args.timeout, environment)
            except KeyboardInterrupt:
                point.update(state="failed", reason="Interrupted; worker process group terminated")
                manifest["stop_reason"] = "Interrupted"
                atomic_json(path, manifest)
                return 130
            except (OSError, ValueError, KeyError) as exc:
                result = {"state": "failed", "reason": str(exc)}
            if result.get("state") not in ("done", "failed", "skipped"):
                result = {"state": "failed", "reason": "Invalid worker result state", "raw_result": result}
            point.update(state=result["state"], result=result, reason=result.get("reason"),
                         artifact_dir=str(folder), finished_at_utc=utc_now())
            atomic_json(path, manifest)
            completed_now += 1
            print(f"{key} {point['state']} {point.get('reason') or ''}", flush=True)
        manifest["updated_at_utc"] = utc_now()
        atomic_json(path, manifest)
        counts = dict(Counter(p["state"] for p in manifest["points"].values()))
        atomic_json(output / ("prepare_progress.json" if args.command == "prepare" else "progress.json"),
                    dict(counts=counts, updated_at_utc=utc_now(), stop_reason=manifest["stop_reason"], scope=SCOPE))
        print(counts, flush=True)
        return 0 if all(p["state"] == "done" for p in manifest["points"].values()) else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("plan", help="Serialize existing operator cases; no CUDA execution")
    p.add_argument("--output", required=True)
    p.add_argument("--cases", default=str(DEFAULT_CASES))
    p.add_argument("--preset", choices=("smoke", "pilot", "all"), default="smoke")
    p.add_argument("--families")
    p.add_argument("--case-ids")
    p.add_argument("--target-sms", type=int, required=True)
    p.add_argument("--pressure-levels", default="0,0.25,0.5,1,2")
    p.add_argument("--sessions", type=int, default=3)
    p.add_argument("--samples", type=int, default=25)
    p.add_argument("--warmups", type=int, default=10)
    p.add_argument("--threads", type=int, default=256)
    p.add_argument("--stressor-footprint-mib", type=int, default=512)
    p.add_argument("--probe-footprint-mib", type=int, default=256)
    p.add_argument("--pressure-duration-ms", type=int, default=5000)
    p.add_argument("--pressure-mode", choices=PRESSURE_MODES, default="read_host",
                   help="Stressor mode; requires discovery executing the same mode")
    p = commands.add_parser("build", help="Explicit native compilation; no GPU execution")
    p.add_argument("--output", required=True, help="Shared-library path inside results/gpu_stressor")
    p.add_argument("--nvcc", required=True, help="Explicit compiler path")
    p.add_argument("--architecture", help="Compile target, e.g. sm_90 for a discovered H100")
    p.add_argument("--timeout", type=float, default=180)
    p = commands.add_parser("discover", help="Execute bounded Green Context/Torch interoperability probe")
    p.add_argument("--output", required=True)
    p.add_argument("--library", required=True)
    p.add_argument("--target-sms", type=int, required=True)
    p.add_argument("--pressure-mode", choices=PRESSURE_MODES, default="read_host")
    p.add_argument("--base-report")
    p.add_argument("--timeout", type=float, default=60)
    for name in ("prepare", "run"):
        p = commands.add_parser(name)
        p.add_argument("--output", required=True)
        p.add_argument("--env-report", required=True)
        p.add_argument("--plan", required=name == "prepare")
        p.add_argument("--timeout", type=float, default=180)
        p.add_argument("--time-budget", type=float)
        p.add_argument("--max-attempts", type=int, default=2)
        p.add_argument("--max-points", type=int)
    args = parser.parse_args(argv)
    try:
        if hasattr(args, "timeout"):
            positive(args.timeout, "timeout")
        if hasattr(args, "max_attempts"):
            positive(args.max_attempts, "max_attempts", integer=True)
        if getattr(args, "max_points", None) is not None:
            positive(args.max_points, "max_points", integer=True)
        if args.command == "plan":
            return make_plan(args)
        if args.command == "build":
            from apps.stressors.gpu.pressure_native import build
            out = metadata_output(args.output)
            out.parent.mkdir(parents=True, exist_ok=True)
            receipt = build(out, args.nvcc, timeout=args.timeout, architecture=args.architecture)
            print(receipt)
            return 0 if receipt.get("status") == "built" else 1
        if args.command == "discover":
            positive(args.target_sms, "target_sms", integer=True)
            return discover(args)
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
        return execute(args)
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"memory_pressure: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted; completed artifacts retained.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
