"""One bounded Green Context memory-pressure point in a fresh GPU process.

This module does not build native code, install packages, change GPU clocks, or
run predictors. The controller supplies discovery and immutable input artifacts.
"""

import argparse
import math
from pathlib import Path
import statistics
import sys
import traceback

from apps.stressors.gpu.common import (
    atomic_json, context, digest, file_hash, metadata_output, read_json, utc_now,
)


PROTOCOL = "green_context_target_stream_event_median_v1"
PRESSURE_MODES = ("read_host", "compute_host", "read_device")
PROTOCOLS = {
    "read_host": PROTOCOL,
    "compute_host": "green_context_compute_host_target_stream_event_median_v1",
    "read_device": "green_context_read_device_target_stream_event_median_v1",
}


def pressure_properties(mode):
    return {
        "mode": mode,
        "steady_state_array_reads": mode != "compute_host",
        "repeated_mapped_host_polling": mode != "read_device",
        "early_stop_supported": mode != "read_device",
        "scope": ("Device-timed streaming reads; mapped host control is used only at startup/completion"
                  if mode == "read_device" else
                  "Register arithmetic with mapped host control polling"
                  if mode == "compute_host" else
                  "Original streaming reads with mapped host control polling"),
    }


def validate_request(request):
    request = dict(request)
    defaults = dict(device=0, stressor_footprint_mib=512, probe_footprint_mib=256,
                    blocks_per_sm=0.0, threads=256, pressure_duration_ms=5000,
                    samples=25, warmups=10, operator_calibration=False,
                    pressure_mode="read_host")
    for key, value in defaults.items():
        request.setdefault(key, value)
    if request.get("kind") not in ("probe", "calibration", "prepare", "operator"):
        raise ValueError("kind must be probe, calibration, prepare, or operator")
    if request["pressure_mode"] not in PRESSURE_MODES:
        raise ValueError(f"pressure_mode must be one of {PRESSURE_MODES}")
    if not request.get("library"):
        raise ValueError("An explicitly built native library is required")
    for key in ("target_sms", "threads", "samples", "stressor_footprint_mib", "probe_footprint_mib"):
        if type(request.get(key)) is not int or request[key] <= 0:
            raise ValueError(f"{key} must be a positive integer")
    for key in ("device", "warmups"):
        if type(request[key]) is not int or request[key] < 0:
            raise ValueError(f"{key} must be a nonnegative integer")
    if request["samples"] > 1000 or request["warmups"] > 1000:
        raise ValueError("samples and warmups are bounded at 1000")
    if request["threads"] > 1024 or request["threads"] % 32:
        raise ValueError("threads must be a multiple of 32, at most 1024")
    if type(request["pressure_duration_ms"]) is not int:
        raise ValueError("pressure_duration_ms must be an integer")
    for key, lower, upper in (("blocks_per_sm", 0, 32), ("pressure_duration_ms", 50, 10000)):
        value = request[key]
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not lower <= value <= upper:
            raise ValueError(f"{key} must be finite and between {lower} and {upper}")
    if type(request["operator_calibration"]) is not bool:
        raise ValueError("operator_calibration must be boolean")
    if request["kind"] in ("prepare", "operator"):
        if not request.get("cache"):
            raise ValueError("Operator preparation and measurement require an explicit cache path")
        metadata_output(request["cache"])
        if request["kind"] == "operator":
            for key in ("expected_compiled_assets", "expected_libraries"):
                if not isinstance(request.get(key), dict):
                    raise ValueError(f"Operator measurement requires prepared {key}")
        case = request.get("case", {})
        if not case.get("case_id"):
            raise ValueError("Operator request requires a stable case_id")
        from apps.stressors.gpu.common import validate_case
        validate_case(case)
    return request


def verify_prepared_assets(cache, expected):
    """Later prepared cases may add assets; each originally prepared hash must match."""
    from apps.stressors.gpu.worker import compiled_assets
    current = compiled_assets(cache)
    if any(current.get(path) != value for path, value in expected.items()):
        raise ValueError("Prepared kernel cache changed; run explicit preparation in a fresh campaign")
    return current


def verify_library_files(expected):
    """Check saved binary identities before executing any GPU work."""
    for filename, identity in expected.items():
        path = Path(filename)
        if not path.is_file():
            raise ValueError(f"Prepared CUDA library is missing: {filename}")
        stat = path.stat()
        if identity != {"size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}:
            raise ValueError(f"Prepared CUDA library changed: {filename}")


def verify_cache_unchanged(cache, before):
    from apps.stressors.gpu.worker import compiled_assets
    current = compiled_assets(cache)
    if current != before:
        raise ValueError("Compiled cache changed during measurement; run explicit preparation")
    return current


def require_active(native, enabled):
    """Conservative coverage gate; elapsed pressure windows are never usable."""
    if enabled and not native.pressure_active():
        raise RuntimeError("Pressure expired or was inactive during target measurement; sample batch invalid")


def pressure_window(native, request, measure):
    """Start pressure only after all target buffers/events have been prepared."""
    blocks = math.ceil(request["blocks_per_sm"] * native.info()["stressor_sms"])
    enabled = blocks > 0
    started = None
    stopped = None
    try:
        if enabled:
            started = native.start_pressure(
                blocks, threads=request["threads"],
                duration_ms=request["pressure_duration_ms"],
                mode=request.get("pressure_mode", "read_host"))
            require_active(native, True)
        value = measure(enabled)
        require_active(native, enabled)
    finally:
        if enabled:
            stopped = native.stop_pressure()
    return value, dict(enabled=enabled, mode=request.get("pressure_mode", "read_host"),
                       requested_blocks=blocks,
                       requested_blocks_per_stressor_sm=request["blocks_per_sm"],
                       requested_duration_ms=request["pressure_duration_ms"],
                       start=started, stop=stopped,
                       coverage="pressure active before and after each synchronized target sample"
                       if enabled else "pressure off, unchanged target SM allocation")


def prepare_events(torch, stream, count):
    """Materialize CUDA events before starting the bounded pressure window."""
    events = [(torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True))
              for _ in range(count)]
    for start, end in events:
        start.record(stream)
        end.record(stream)
    events[-1][1].synchronize()
    return events


def timed_calls(call, events, native, stream, enabled):
    """Time only the target stream; never synchronize the whole device."""
    samples = []
    output = None
    for start, end in events:
        require_active(native, enabled)
        start.record(stream)
        output = call()
        end.record(stream)
        end.synchronize()
        require_active(native, enabled)
        value = start.elapsed_time(end) * 1000.0
        if not math.isfinite(value) or value <= 0:
            raise ValueError("Invalid target-stream event latency")
        samples.append(value)
    return samples, output


def warmed_timed_calls(call, events, native, stream, enabled, warmups):
    """Warm the target under the same pressure before collecting samples."""
    output = None
    for _ in range(warmups):
        require_active(native, enabled)
        output = call()
    if warmups:
        events[0][1].record(stream)
        events[0][1].synchronize()
        require_active(native, enabled)
    del output
    return timed_calls(call, events, native, stream, enabled)


def calibrate(native, request):
    """Independent read/copy measurements, not inferred from operator timing."""
    probes = {}
    for kind in ("read", "copy"):
        # Initialize probe kernels and buffers with pressure off.
        for _ in range(max(1, request["warmups"])):
            native.measure_probe(kind=kind, footprint_mib=request["probe_footprint_mib"], repeats=1)

        def measure(enabled):
            rows = []
            for _ in range(request["warmups"]):
                require_active(native, enabled)
                native.measure_probe(kind=kind, footprint_mib=request["probe_footprint_mib"], repeats=1)
                require_active(native, enabled)
            for _ in range(request["samples"]):
                require_active(native, enabled)
                row = native.measure_probe(kind=kind, footprint_mib=request["probe_footprint_mib"], repeats=1)
                require_active(native, enabled)
                elapsed_ms, logical_bytes = row["elapsed_ms"], row["logical_bytes"]
                if (not math.isfinite(elapsed_ms) or elapsed_ms <= 0 or
                        not math.isfinite(logical_bytes) or logical_bytes <= 0):
                    raise ValueError("Invalid independent bandwidth probe")
                rows.append(dict(elapsed_us=elapsed_ms * 1000,
                                 logical_bytes=logical_bytes,
                                 bandwidth_GB_s=logical_bytes / (elapsed_ms * 1e6)))
            return rows

        rows, receipt = pressure_window(native, request, measure)
        probes[kind] = dict(bandwidth_GB_s=statistics.median(r["bandwidth_GB_s"] for r in rows),
                            samples=rows, footprint_mib=request["probe_footprint_mib"],
                            pressure=receipt,
                            scope="Independent target-stream logical streaming bandwidth; not measured DRAM traffic")
    return probes


def worker(request):
    request = validate_request(request)
    from apps.stressors.gpu.worker import compiled_assets, library_versions
    cache = Path(request["cache"]) if "cache" in request else None
    cache_before = None
    if request["kind"] == "operator":
        cache_before = verify_prepared_assets(cache, request["expected_compiled_assets"])
        verify_library_files(request["expected_libraries"])
    import torch
    from apps.stressors.gpu.pressure_native import GreenContexts
    torch.set_num_threads(1)
    torch.set_default_dtype(torch.float32)
    torch.cuda.set_device(request["device"])
    torch.cuda.init()
    torch.backends.cudnn.benchmark = True
    torch.backends.cudnn.allow_tf32 = False
    native = GreenContexts(request["library"], target_sms=request["target_sms"],
                           device=request["device"], footprint_mib=request["stressor_footprint_mib"])
    native.make_target_current()
    stream = torch.cuda.ExternalStream(native.target_stream, device=request["device"])
    info = native.info()
    expected = request.get("expected_green_context", {})
    for key in ("target_sms", "stressor_sms", "total_sms"):
        if key in expected and expected[key] != info[key]:
            raise ValueError(f"Green Context allocation changed: {key}")
    base = dict(state="done", schema_version=1, kind=request["kind"],
                started_at_utc=utc_now(), context=context(), request_sha256=digest(request),
                green_context=info, protocol=PROTOCOLS[request["pressure_mode"]],
                pressure_mode=request["pressure_mode"],
                stressor_properties=pressure_properties(request["pressure_mode"]),
                blocks_per_sm=request["blocks_per_sm"], session=request.get("session"),
                effective_warmup_invocations=max(2, request["warmups"])
                if request["kind"] in ("prepare", "operator") else None,
                torch_version=torch.__version__, cuda_version=torch.version.cuda,
                python=sys.version, native_library_sha256=file_hash(request["library"]),
                scope="Software memory pressure at fixed SM allocation; not a physical HBM bandwidth sweep",
                software_variant="Green Context timing on installed stack; not original paper timing/software parity")
    # Native resources deliberately outlive all Torch allocations in this fresh
    # worker process. Do not destroy a CUDA context beneath Torch's caching allocator.
    with torch.cuda.stream(stream), torch.no_grad():
        native.make_target_current()
        if request["kind"] == "calibration" or (
                request["kind"] == "operator" and request["operator_calibration"]):
            native.prepare_probe(request["probe_footprint_mib"])
        if request["kind"] == "probe":
            x = torch.ones(4096, device=f"cuda:{request['device']}")
            output = torch.empty_like(x)
            call = lambda: torch.add(x, 1.0, out=output)
            call()
            events = prepare_events(torch, stream, request["samples"])
            (samples, _), receipt = pressure_window(
                native, request, lambda active: timed_calls(call, events, native, stream, active))
            torch.testing.assert_close(output, torch.full_like(output, 2.0))
            base.update(samples_us=samples, measured_us=statistics.median(samples),
                        pressure=receipt, correctness=dict(passed=True, kind="Torch add on target Green Context stream"))
        elif request["kind"] == "calibration":
            base["probes"] = calibrate(native, request)
        else:
            case = request["case"]
            torch.manual_seed(case["input_seed"])
            from apps.stressors.gpu.operators import prepare_operator, check_correctness
            if case["family"] != "gemm" and request["kind"] != "prepare":
                from apps.stressors.gpu.worker import disable_compilation
                disable_compilation()
            call, tensors, output, identity = prepare_operator(case, f"cuda:{request['device']}")
            call()
            quality = dict(correctness_rtol=.02, correctness_atol=.02)
            correctness = check_correctness(case, tensors, output, quality)
            check = lambda actual: check_correctness(case, tensors, output, quality)
            if not correctness["passed"]:
                raise ValueError("Initial numerical correctness check failed")
            warm_output = None
            for _ in range(max(2, request["warmups"])):
                warm_output = call()
            del warm_output
            if request.get("expected_identity") is not None and identity != request["expected_identity"]:
                raise ValueError("Operator identity changed since explicit preparation")
            base.update(case_id=case["case_id"], family=case["family"], shape=case["shape"],
                        dtype=case["dtype"], case_sha256=digest(case), identity=identity,
                        grad_enabled=torch.is_grad_enabled(),
                        matmul_allow_tf32=torch.backends.cuda.matmul.allow_tf32)
            if request["kind"] == "prepare":
                # Preparation is an explicit phase where kernel compilation is
                # allowed. No pressure or performance samples are produced.
                stream.synchronize()
                base.update(correctness=correctness, prepared=True,
                            compiled_assets=compiled_assets(cache),
                            libraries=library_versions(), finished_at_utc=utc_now())
                return base
            verify_cache_unchanged(cache, cache_before)
            if library_versions() != request["expected_libraries"]:
                raise ValueError("Loaded CUDA library identities differ from explicit preparation")
            events = prepare_events(torch, stream, request["samples"])
            # The controller ordinarily calibrates once per pressure/session.
            # Optional standalone calibration still never consumes target latency.
            if request["operator_calibration"]:
                base["calibration_probes"] = calibrate(native, request)
            (samples, last_output), receipt = pressure_window(
                native, request, lambda active: warmed_timed_calls(
                    call, events, native, stream, active, request["warmups"]))
            after = check(last_output)
            if not after["passed"]:
                raise ValueError("Post-pressure numerical correctness check failed")
            base.update(measured_us=statistics.median(samples), samples_us=samples,
                        fastest5_us=statistics.mean(sorted(samples)[:5]),
                        correctness=dict(before=correctness, after=after, passed=True),
                        pressure=receipt, compiled_assets=verify_cache_unchanged(cache, cache_before))
    base.update(libraries=library_versions(), finished_at_utc=utc_now())
    return base


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    output = metadata_output(args.output)
    output.mkdir(parents=True, exist_ok=True)
    request = {}
    try:
        request = read_json(args.request)
        result = worker(request)
    except Exception as exc:
        traceback.print_exc()
        result = dict(state="failed", kind=request.get("kind"),
                      case_id=request.get("case", {}).get("case_id"),
                      reason=f"{type(exc).__name__}: {exc}", finished_at_utc=utc_now(),
                      protocol=PROTOCOLS.get(request.get("pressure_mode", "read_host"), PROTOCOL),
                      pressure_mode=request.get("pressure_mode", "read_host"))
    atomic_json(output / "result.json", result)
    return 0 if result["state"] == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
