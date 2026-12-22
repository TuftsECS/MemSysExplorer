"""Read-only runtime probe, isolated so CUDA/import failures cannot kill discovery."""

import importlib.metadata
import json
import sys


def main():
    import torch
    result = {"torch": torch.__version__, "cuda_build": torch.version.cuda, "gpus": [],
              "cuda_available": False, "profiler_available": False}
    try:
        if not torch.cuda.is_available():
            raise RuntimeError("torch.cuda.is_available() is false")
        selected = int(sys.argv[1])
        torch.cuda.set_device(selected)
        for index in range(torch.cuda.device_count()):
            prop = torch.cuda.get_device_properties(index)
            free, total = torch.cuda.mem_get_info(index)
            result["gpus"].append({"index": index, "uuid": str(getattr(prop, "uuid", "")),
                                   "name": prop.name, "num_sms": prop.multi_processor_count,
                                   "total_memory_bytes": total, "free_memory_bytes": free,
                                   "compute_capability": [prop.major, prop.minor]})
        data = torch.ones(16, device=f"cuda:{selected}")
        data.add_(1)
        torch.cuda.synchronize(selected)
        assert data.sum().item() == 32
        result["cuda_available"] = True
        # No files, installs or JIT builds. This exercises CUDA activity collection.
        try:
            from torch.profiler import profile, ProfilerActivity
            with profile(activities=[ProfilerActivity.CPU, ProfilerActivity.CUDA]) as prof:
                data.add_(1)
                torch.cuda.synchronize(selected)
            events = [e for e in prof.events() if str(e.device_type).endswith("CUDA")]
            if not events:
                raise RuntimeError("No CUDA profiler events (CUPTI activity collection may be unavailable)")
            result["profiler_available"] = True
        except Exception as exc:
            result["profiler_reason"] = str(exc)
    except Exception as exc:
        result["cuda_reason"] = str(exc)
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
