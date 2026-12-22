"""Explicit build/load boundary for the bounded CUDA memory-pressure bridge.

Importing this module does not load CUDA, build code, or launch GPU work.
Inspired by the SoCC 2025 interference artifact:
https://github.com/eth-easl/vllm_profile/tree/main/inter_sm/mem_bw
The native implementation uses two disjoint Green Context SM resources, a
streaming-read stressor and target-stream SM read/copy probes. Their throughput
is logical payload throughput, not a measurement of physical DRAM transactions.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time
from typing import Any

SOURCE = Path(__file__).with_suffix(".cu")
METADATA = Path(__file__).resolve().parents[3] / "results" / "gpu_stressor"


def _metadata_path(path: str | Path) -> Path:
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_relative_to(METADATA.resolve()):
        raise ValueError(f"native build outputs must be inside {METADATA}")
    return resolved


def build(library_path: str | Path, nvcc_path: str | Path, timeout: float = 120,
          architecture: str | None = None) -> dict[str, Any]:
    """Compile explicitly; return a success/failure receipt and preserve logs.

    `architecture` is a discovered nvcc architecture such as ``sm_90``.
    If omitted, nvcc's ``native`` target queries the local device architecture.
    It does not execute a benchmark or change hardware settings.
    """
    library = _metadata_path(library_path)
    nvcc = Path(nvcc_path).expanduser().resolve()
    if not nvcc.is_file():
        raise ValueError(f"nvcc does not exist: {nvcc}")
    if timeout <= 0:
        raise ValueError("build timeout must be positive")
    library.parent.mkdir(parents=True, exist_ok=True)
    arch = architecture or "native"
    if arch != "native" and not (
        arch.startswith(("sm_", "compute_")) and
        arch.split("_", 1)[1].rstrip("af").isdigit()
    ):
        raise ValueError("architecture must be native, sm_NN, or compute_NN")
    temporary = library.with_name(library.name + ".building")
    command = [str(nvcc), "-std=c++17", "-O3", "--shared", "--cudart=static", "-Xcompiler", "-fPIC",
               f"-arch={arch}", str(SOURCE), "-o", str(temporary), "-lcuda"]
    start = time.monotonic()
    receipt: dict[str, Any] = {
        "schema_version": 1, "command": command, "source": str(SOURCE),
        "source_sha256": hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
        "library": str(library), "architecture": arch, "timeout_s": timeout,
        "status": "failed",
    }
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, start_new_session=True)
        try:
            log, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            log, _ = process.communicate(timeout=5)
            receipt.update(returncode=124, reason="native compilation timed out")
        else:
            receipt["returncode"] = process.returncode
        if receipt.get("returncode") == 0:
            os.replace(temporary, library)
            receipt["status"] = "built"
            receipt["library_sha256"] = hashlib.sha256(library.read_bytes()).hexdigest()
    except OSError as error:
        log = str(error)
        receipt.update(returncode=None, reason=str(error))
    finally:
        temporary.unlink(missing_ok=True)
    receipt["duration_s"] = time.monotonic() - start
    log_path = library.with_suffix(library.suffix + ".build.log")
    log_path.write_text(log)
    receipt["log"] = str(log_path)
    library.with_suffix(library.suffix + ".build.json").write_text(
        json.dumps(receipt, indent=2) + "\n")
    return receipt


def verify_build(library_path: str | Path) -> dict[str, Any]:
    """Verify a transferred build receipt without loading CUDA.

    Build-host absolute paths remain provenance only. The adjacent receipt is
    checked against the supplied binary and the local versioned native source.
    This establishes file consistency, not GPU/driver compatibility or trust in
    an untrusted binary; the executed discovery probe establishes compatibility.
    """
    library = _metadata_path(library_path)
    receipt_path = library.with_suffix(library.suffix + ".build.json")
    try:
        receipt = json.loads(receipt_path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"native build receipt unavailable or invalid: {receipt_path}") from error
    if not isinstance(receipt, dict) or receipt.get("schema_version") != 1:
        raise ValueError("unsupported native build receipt schema")
    if receipt.get("status") != "built" or receipt.get("returncode") != 0:
        raise ValueError("native build receipt does not record a successful compilation")
    try:
        library_hash = hashlib.sha256(library.read_bytes()).hexdigest()
        source_hash = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    except OSError as error:
        raise ValueError(f"native build input unavailable: {error}") from error
    if receipt.get("library_sha256") != library_hash:
        raise ValueError("native library differs from its build receipt")
    if receipt.get("source_sha256") != source_hash:
        raise ValueError("native library was built from a different source; rebuild explicitly")
    return {
        "status": "verified", "library": str(library), "receipt": str(receipt_path),
        "library_sha256": library_hash, "source_sha256": source_hash,
        "architecture": receipt.get("architecture"), "build": receipt,
    }


class GreenContexts:
    """One-thread ownership; call close only after target work has completed.

    Target operators must use ``target_stream`` through torch.ExternalStream.
    Device-wide synchronization must not be used while the stressor is active.
    The controller must additionally enforce a subprocess deadline.
    """

    def __init__(self, library: str | Path, target_sms: int, device: int = 0,
                 footprint_mib: int = 512):
        self._handle = ctypes.c_void_p()
        self._library = ctypes.CDLL(str(Path(library).expanduser().resolve()))
        lib = self._library
        pointer, integer, size = ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t
        signatures = {
            "gp_create": [ctypes.c_int, integer, size, ctypes.POINTER(pointer)],
            "gp_info": [pointer, pointer, size],
            "gp_make_target_current": [pointer],
            "gp_start": [pointer, integer, integer, integer],
            "gp_start_mode": [pointer, integer, integer, integer, ctypes.c_int],
            "gp_status": [pointer, pointer, size],
            "gp_stop": [pointer],
            "gp_launch_tiny": [pointer],
            "gp_check_tiny": [pointer],
            "gp_measure_control": [pointer, ctypes.c_int, integer,
                                   ctypes.POINTER(ctypes.c_float)],
            "gp_prepare_probe": [pointer, size],
            "gp_measure_probe": [pointer, ctypes.c_int, size, integer,
                                 ctypes.POINTER(ctypes.c_float),
                                 ctypes.POINTER(ctypes.c_ulonglong)],
            "gp_destroy": [pointer],
        }
        for name, arguments in signatures.items():
            function = getattr(lib, name)
            function.argtypes = arguments
            function.restype = ctypes.c_int
        lib.gp_last_error.argtypes = []
        lib.gp_last_error.restype = ctypes.c_char_p
        if int(target_sms) <= 0 or int(device) < 0:
            raise ValueError("target_sms must be positive; device must be nonnegative")
        self._check(lib.gp_create(int(device), int(target_sms), self._bytes(footprint_mib),
                                  ctypes.byref(self._handle)))
        self._info = self._json("gp_info")
        if self._info.get("native_abi_version") != 1:
            self.close()
            raise RuntimeError("incompatible native library ABI; rebuild explicitly")

    @staticmethod
    def _bytes(footprint_mib: int) -> int:
        if int(footprint_mib) != footprint_mib or footprint_mib < 1:
            raise ValueError("footprint_mib must be a positive integer")
        return int(footprint_mib) * 1024 * 1024

    def _check(self, result: int) -> None:
        if result:
            message = self._library.gp_last_error()
            raise RuntimeError(message.decode(errors="replace") if message else "native CUDA failure")

    def _open(self) -> None:
        if not self._handle.value:
            raise RuntimeError("Green Contexts session is closed")

    def _json(self, name: str) -> dict[str, Any]:
        self._open()
        buffer = ctypes.create_string_buffer(4096)
        self._check(getattr(self._library, name)(self._handle, buffer, len(buffer)))
        return json.loads(buffer.value)

    @property
    def target_stream(self) -> int:
        self._open()
        return self._info["target_stream"]

    def info(self) -> dict[str, Any]:
        self._open()
        return dict(self._info)

    def make_target_current(self) -> None:
        self._open()
        self._check(self._library.gp_make_target_current(self._handle))

    def start_pressure(self, blocks: int, threads: int = 256,
                       duration_ms: int = 5000,
                       mode: str = "read_host") -> dict[str, Any]:
        """Start a bounded stressor; ``read_host`` preserves the original mode.

        ``compute_host`` replaces streaming reads with register arithmetic.
        ``read_device`` checks a device timer, without repeated mapped-host stop
        polling; stop_pressure therefore waits for its remaining bounded timer.
        """
        self._open()
        modes = {"read_host": 0, "compute_host": 1, "read_device": 2}
        if mode not in modes:
            raise ValueError("mode must be read_host, compute_host, or read_device")
        if any(type(value) is not int for value in (blocks, threads, duration_ms)):
            raise ValueError("blocks, threads, and duration_ms must be integers")
        if not 1 <= blocks <= 32 * self._info["stressor_sms"]:
            raise ValueError("blocks must be between 1 and 32 per stressor SM")
        if threads < 32 or threads > 1024 or threads % 32:
            raise ValueError("threads must be warp-aligned and within 32..1024")
        if not 50 <= duration_ms <= 10000:
            raise ValueError("duration_ms must be within 50..10000")
        try:
            if mode == "read_host":
                self._check(self._library.gp_start(self._handle, blocks, threads, duration_ms))
            else:
                self._check(self._library.gp_start_mode(
                    self._handle, blocks, threads, duration_ms, modes[mode]))
        except Exception:
            self.stop_pressure()
            raise
        return self.pressure_status()

    def pressure_status(self) -> dict[str, Any]:
        return self._json("gp_status")

    def pressure_active(self) -> bool:
        return bool(self.pressure_status()["pressure_active"])

    def stop_pressure(self) -> dict[str, Any]:
        self._open()
        self._check(self._library.gp_stop(self._handle))
        return self.pressure_status()

    def prepare_tiny(self) -> dict[str, Any]:
        """The constructor explicitly allocates and primes this control kernel."""
        self._open()
        return {"prepared": True, "blocks": 1, "threads": 32,
                "logical_write_bytes": 128}

    def launch_tiny(self) -> None:
        """Asynchronous preloaded target-stream launch, also usable in capture."""
        self._open()
        self._check(self._library.gp_launch_tiny(self._handle))

    def check_tiny(self) -> dict[str, Any]:
        """Validate the tiny kernel output after pressure has stopped."""
        self._open()
        self._check(self._library.gp_check_tiny(self._handle))
        return {"passed": True, "elements_checked": 32,
                "kind": "exact FP32 thread-index write"}

    def measure_control(self, kind: str = "event_only",
                        repeats: int = 1) -> dict[str, Any]:
        """Native event interval excluding Python submission between events.

        The interval still includes GPU launch/queueing effects. It is not a
        kernel-activity trace or an independent DRAM access-latency measurement.
        Empty event pairs may legitimately quantize to zero.
        """
        self._open()
        if kind not in {"event_only", "tiny_kernel"}:
            raise ValueError("control kind must be event_only or tiny_kernel")
        if type(repeats) is not int or not 1 <= repeats <= 1000:
            raise ValueError("control repeats must be an integer within 1..1000")
        if kind == "event_only" and repeats != 1:
            raise ValueError("event_only requires repeats=1")
        elapsed = ctypes.c_float()
        self._check(self._library.gp_measure_control(
            self._handle, int(kind == "tiny_kernel"), repeats, ctypes.byref(elapsed)))
        return {"kind": kind, "repeats": repeats, "elapsed_ms": elapsed.value,
                "per_invocation_us": elapsed.value * 1000.0 / repeats,
                "scope": "Native target-stream event interval; includes launch and queueing"}

    def prepare_probe(self, footprint_mib: int = 256) -> None:
        self._open()
        self._check(self._library.gp_prepare_probe(self._handle, self._bytes(footprint_mib)))

    def measure_probe(self, kind: str = "read", footprint_mib: int = 256,
                      repeats: int = 10) -> dict[str, Any]:
        self._open()
        if kind not in {"read", "copy"}:
            raise ValueError("probe kind must be read or copy")
        if not 1 <= repeats <= 1000:
            raise ValueError("probe repeats must be within 1..1000")
        elapsed, payload = ctypes.c_float(), ctypes.c_ulonglong()
        self._check(self._library.gp_measure_probe(
            self._handle, int(kind == "copy"), self._bytes(footprint_mib), repeats,
            ctypes.byref(elapsed), ctypes.byref(payload)))
        return {"kind": kind, "footprint_mib": footprint_mib, "repeats": repeats,
                "elapsed_ms": elapsed.value, "logical_bytes": payload.value,
                "bandwidth_gbps": payload.value / (elapsed.value * 1e6),
                "scope": "SM-executed logical payload, not DRAM counter bytes"}

    def close(self) -> None:
        if self._handle.value:
            self._check(self._library.gp_destroy(self._handle))
            self._handle = ctypes.c_void_p()

    def __enter__(self) -> GreenContexts:
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()
