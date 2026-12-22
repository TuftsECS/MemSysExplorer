"""Prepared GPU operator asset checks."""
from pathlib import Path

from .common import file_hash


def compiled_assets(cache):
    return {str(p.relative_to(cache)): file_hash(p) for p in sorted(cache.rglob("*"))
            if p.is_file() and p.suffix in (".so", ".cubin", ".ptx")}


def library_versions():
    """Record loaded binary identities, not a second capability probe."""
    libraries = {}
    maps = Path("/proc/self/maps")
    if maps.exists():
        for line in maps.read_text().splitlines():
            path = line.split()[-1]
            if path.startswith("/") and any(name in path for name in ("libcublas.so", "libcublasLt.so", "libcudart.so")) and Path(path).is_file():
                stat = Path(path).stat()
                libraries[path] = {"size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    return libraries


def disable_compilation():
    """Permit cache loads, but never compile inside a measurement worker."""
    import flashinfer.jit.core as core
    def cached_only(self, *args, **kwargs):
        # FlashInfer 0.5.2 calls build() unconditionally from build_and_load(),
        # even on cache hits. Skip Ninja entirely and let its existing loader
        # load the prepared library. The runner verifies prepared asset hashes.
        path = getattr(self, "jit_library_path", None)
        if path is None or not Path(path).is_file():
            raise RuntimeError("Missing compiled kernel; run microbenchmarks prepare")
    found = False
    for name in ("JitSpec", "JitSpecNvcc"):
        cls = getattr(core, name, None)
        if cls is not None and hasattr(cls, "build"):
            cls.build = cached_only
            found = True
    if not found:
        raise RuntimeError("Unsupported FlashInfer JIT API; cannot enforce preparation-only compilation")
