"""Explicit operator adapters. Torch/FlashInfer are imported only in workers."""

import hashlib
import inspect
import math

from .common import WORKSPACE_BYTES, validate_case


def input_shapes(case):
    s = case["shape"]
    if case["family"] == "gemm":
        return {"a": (s["M"], s["K"]), "b": (s["K"], s["N"])}
    if case["family"] in ("rmsnorm", "siluandmul"):
        return {"x": (s["seq"], s["dim"])}
    return {"q": (sum(s["q_lengths"]), s["nh"], s["hd"]),
            "k": (sum(s["kv_lengths"]), s["nkv"], s["hd"]),
            "v": (sum(s["kv_lengths"]), s["nkv"], s["hd"])}


def make_inputs(case, device):
    import torch
    validate_case(case)
    generator = torch.Generator(device="cpu").manual_seed(case["input_seed"])
    tensors, hashes = {}, {}
    for name, shape in input_shapes(case).items():
        host = torch.randn(shape, generator=generator, dtype=torch.float32).to(torch.bfloat16)
        h = hashlib.sha256()
        raw = host.view(torch.uint8).reshape(-1)
        for offset in range(0, raw.numel(), 4 * 1024**2):
            h.update(raw[offset:offset + 4 * 1024**2].numpy().tobytes())
        hashes[name] = {"sha256": h.hexdigest(), "shape": list(shape), "dtype": "bfloat16"}
        tensors[name] = host.to(device)
        del raw, host
    if case["family"] == "rmsnorm":
        tensors["weight"] = torch.ones(case["shape"]["dim"], dtype=torch.bfloat16, device=device)
        hashes["weight"] = {"generation": "ones", "shape": [case["shape"]["dim"]], "dtype": "bfloat16"}
    return tensors, hashes


def reference_chunks(case, tensors, rows=32, columns=128):
    """Yield complete FP32 reference coverage using bounded temporary tensors."""
    import torch
    s = case["shape"]
    family = case["family"]
    if family == "gemm":
        for i in range(0, s["M"], rows):
            for j in range(0, s["N"], columns):
                yield (slice(i, i + rows), slice(j, j + columns)), tensors["a"][i:i + rows].float() @ tensors["b"][:, j:j + columns].float()
    elif family in ("rmsnorm", "siluandmul"):
        for i in range(0, s["seq"], rows):
            x = tensors["x"][i:i + rows].float()
            if family == "rmsnorm":
                expected = x * torch.rsqrt(x.square().mean(dim=-1, keepdim=True) + case["settings"]["eps"]) * tensors["weight"].float()
            else:
                left, right = x.chunk(2, dim=-1)
                expected = torch.nn.functional.silu(left) * right
            yield (slice(i, i + rows), slice(None)), expected
    else:
        q_offset, kv_offset = 0, 0
        heads_per_kv = s["nh"] // s["nkv"]
        for q_len, kv_len in zip(s["q_lengths"], s["kv_lengths"]):
            positions = torch.arange(kv_len, device=tensors["q"].device)
            for head in range(s["nh"]):
                kv_head = head // heads_per_kv
                k = tensors["k"][kv_offset:kv_offset + kv_len, kv_head].float()
                v = tensors["v"][kv_offset:kv_offset + kv_len, kv_head].float()
                for i in range(0, q_len, rows):
                    end = min(i + rows, q_len)
                    q = tensors["q"][q_offset + i:q_offset + end, head].float()
                    scores = (q @ k.T) / math.sqrt(s["hd"])
                    # Bottom-right causal alignment for unequal query and KV lengths.
                    last_key = torch.arange(i, end, device=q.device) + kv_len - q_len
                    scores.masked_fill_(positions[None, :] > last_key[:, None], -float("inf"))
                    weights = torch.nan_to_num(torch.softmax(scores, dim=-1), nan=0.0)
                    yield (slice(q_offset + i, q_offset + end), head, slice(None)), weights @ v
            q_offset += q_len
            kv_offset += kv_len


def check_correctness(case, tensors, output, quality):
    import torch
    stats = {"passed": True, "elements_checked": 0, "elements_failed": 0, "max_absolute_error": 0.0,
             "rtol": quality["correctness_rtol"], "atol": quality["correctness_atol"]}
    with torch.inference_mode():
        for index, expected in reference_chunks(case, tensors):
            actual = output[index].float()
            finite = torch.isfinite(actual) & torch.isfinite(expected)
            error = (actual - expected).abs()
            good = finite & (error <= stats["atol"] + stats["rtol"] * expected.abs())
            stats["elements_checked"] += actual.numel()
            stats["elements_failed"] += int((~good).sum().item())
            if bool(finite.all()):
                stats["max_absolute_error"] = max(stats["max_absolute_error"], float(error.max().item()))
            else:
                stats["nonfinite_outputs"] = True
    stats["passed"] = stats["elements_failed"] == 0 and stats["elements_checked"] == output.numel()
    return stats


def require_arguments(function, names):
    parameters = inspect.signature(function).parameters
    missing = set(names) - set(parameters)
    if missing:
        raise ValueError(f"Unsupported API {function.__qualname__}; missing arguments {sorted(missing)}")


def prepare_operator(case, device):
    import torch
    tensors, hashes = make_inputs(case, device)
    s, settings = case["shape"], case["settings"]
    family = case["family"]
    identity = {"implementation": settings["implementation"], "input_hashes": hashes}
    if family == "gemm":
        torch.backends.cuda.matmul.allow_tf32 = False
        torch.backends.cuda.matmul.allow_bf16_reduced_precision_reduction = settings["allow_bf16_reduced_precision_reduction"]
        identity["blas_backend"] = str(torch.backends.cuda.preferred_blas_library("cublas"))
        output = torch.empty((s["M"], s["N"]), dtype=torch.bfloat16, device=device)
        call = lambda: torch.mm(tensors["a"], tensors["b"], out=output)
    else:
        import flashinfer
        if family == "rmsnorm":
            require_arguments(flashinfer.norm.rmsnorm, ["out", "eps", "enable_pdl"])
            output = torch.empty_like(tensors["x"])
            call = lambda: flashinfer.norm.rmsnorm(tensors["x"], tensors["weight"], eps=settings["eps"], out=output, enable_pdl=settings["enable_pdl"])
        elif family == "siluandmul":
            require_arguments(flashinfer.activation.silu_and_mul, ["out", "enable_pdl"])
            output = torch.empty((s["seq"], s["dim"] // 2), dtype=torch.bfloat16, device=device)
            call = lambda: flashinfer.activation.silu_and_mul(tensors["x"], out=output, enable_pdl=settings["enable_pdl"])
        else:
            output = torch.empty_like(tensors["q"])
            workspace = torch.empty(WORKSPACE_BYTES, dtype=torch.uint8, device=device)
            def indptr(lengths):
                values = [0]
                for length in lengths:
                    values.append(values[-1] + length)
                return torch.tensor(values, dtype=torch.int32, device=device)
            qo_indptr = indptr(s["q_lengths"])
            plan_options = {"causal": settings["causal"], "pos_encoding_mode": settings["pos_encoding_mode"],
                            "window_left": settings["window_left"], "logits_soft_cap": settings["logits_soft_cap"],
                            "sm_scale": 1 / math.sqrt(s["hd"]), "q_data_type": torch.bfloat16,
                            "kv_data_type": torch.bfloat16, "use_fp16_qk_reduction": settings["use_fp16_qk_reduction"]}
            if family == "fa2_ragged":
                wrapper = flashinfer.BatchPrefillWithRaggedKVCacheWrapper(workspace, settings["kv_layout"], backend="fa2", use_cuda_graph=False)
                wrapper.plan(qo_indptr, indptr(s["kv_lengths"]), s["nh"], s["nkv"], s["hd"], **plan_options)
                args = (tensors["q"], tensors["k"], tensors["v"])
            else:
                page = settings["page_size_tokens"]
                counts = [(length + page - 1) // page for length in s["kv_lengths"]]
                pages = []
                for name in ("k", "v"):
                    packed = torch.zeros((sum(counts), page, s["nkv"], s["hd"]), dtype=torch.bfloat16, device=device)
                    kv_offset = page_offset = 0
                    for length, count in zip(s["kv_lengths"], counts):
                        packed[page_offset:page_offset + count].view(-1, s["nkv"], s["hd"])[:length].copy_(tensors[name][kv_offset:kv_offset + length])
                        kv_offset += length
                        page_offset += count
                    pages.append(packed)
                wrapper = flashinfer.BatchPrefillWithPagedKVCacheWrapper(workspace, settings["kv_layout"], backend="fa2", use_cuda_graph=False)
                wrapper.plan(qo_indptr, indptr(counts), torch.arange(sum(counts), dtype=torch.int32, device=device),
                             torch.tensor([(length - 1) % page + 1 for length in s["kv_lengths"]], dtype=torch.int32, device=device),
                             s["nh"], s["nkv"], s["hd"], page, **plan_options)
                args = (tensors["q"], tuple(pages))
            require_arguments(wrapper.run, ["out", "return_lse"])
            if getattr(wrapper, "_backend", "fa2") != "fa2":
                raise ValueError("Requested FA2 backend was not selected")
            identity["backend"] = "fa2"
            run_options = {"out": output, "return_lse": False}
            if "enable_pdl" in inspect.signature(wrapper.run).parameters:
                run_options["enable_pdl"] = False
            call = lambda: wrapper.run(*args, **run_options)
    return call, tensors, output, identity
