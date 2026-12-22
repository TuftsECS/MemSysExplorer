# GPU Stressors

MSX measures how much a GPU operator slows down under memory contention. CUDA Green Contexts reserve separate groups of streaming multiprocessors (SMs) for the operator and the stressor.

* **Standalone binaries** such as `./matrixMul` are unsupported. MSX launches the operator inside its worker so it can control the CUDA stream and time the kernel.
* **Existing operators** need only a case in [operators.json](../../configs/gpu_stressor/operators.json).
* **Custom CUDA kernels** need a [Python adapter](#adding-a-custom-cuda-kernel).

Run commands from the repository root with Python 3.10 or later.

---

## Try the Recorded Example

Analyze [H100 paged attention measurements](../../configs/gpu_stressor/example_results/) without a GPU.

```bash
python3 -m pip install -r run_src/requirements.txt
python3 run.py -c configs/gpu_stressor/analysis.yaml
```

| Blocks per stressor SM | Operator latency | Slowdown |
|---:|---:|---:|
| 0 | 17.696 µs | 1.00× |
| 0.5 | 87.840 µs | 4.96× |
| 1 | 219.552 µs | 12.41× |

The operator kept 64 SMs while the stressor used the remaining 68. At the highest pressure, attention took 12.41 times as long as it did with pressure off.

---

## Choosing an Operator

* **Use the default** — The commands below select the recorded BF16 paged attention case.
* **Change the workload** — Copy a case in [operators.json](../../configs/gpu_stressor/operators.json), give it a unique `case_id`, and edit its `shape`. Keep the settings for that operator family.
* **Add a matrix multiplication** — Append this object to the `cases` list and set `CASE=gemm_1024` before planning.

```json
{
  "case_id": "gemm_1024",
  "family": "gemm",
  "dtype": "bfloat16",
  "shape": {"M": 1024, "N": 1024, "K": 1024},
  "settings": {"implementation": "torch.mm", "allow_bf16_reduced_precision_reduction": false},
  "input_seed": 42
}
```

## Running the GPU Stressor

* Use Linux, a BF16 GPU supporting CUDA Green Contexts, a compatible driver, CUDA Toolkit 12.5+ with `nvcc`, CUDA-enabled PyTorch, and NumPy.
* Install FlashInfer for `fa2_paged`, `fa2_ragged`, `rmsnorm`, or `siluandmul`. The worker uses the FlashInfer 0.5.2 JIT API. GEMM uses PyTorch alone.

### 1. Select the case and compile the native stressor

Use the same shell throughout. Adjust `TARGET_SMS` to leave SMs available for the stressor. Use a fresh output folder for each experiment.

```bash
CASE=fa2_paged-b48f26608cfcb21f8cbb
TARGET_SMS=64
tool=apps.stressors.gpu.memory_pressure
out=results/gpu_stressor/$CASE
mkdir -p "$out"
python3 -m "$tool" build --nvcc "$(command -v nvcc)" --output "$out/native.so"
```

### 2. Plan the pressure sweep and check GPU support

```bash
python3 -m "$tool" plan --cases configs/gpu_stressor/operators.json \\
  --case-ids "$CASE" --target-sms "$TARGET_SMS" --pressure-levels 0,0.5,1 --output "$out/plan.json"
python3 -m "$tool" discover --target-sms "$TARGET_SMS" --library "$out/native.so" --output "$out/env"
```

* Keep level `0` as the pressure-off baseline. Other levels specify blocks per stressor SM.
* Before continuing, check that `green_contexts` and `memory_pressure_streams` both show `available: true` in `$out/env/env_report.json`. Repeat discovery after 24 hours or a device, allocation, or build change.

### 3. Prepare, measure, and analyze

```bash
python3 -m "$tool" prepare --env-report "$out/env/env_report.json" --plan "$out/plan.json" --output "$out/run" --time-budget 600
python3 -m "$tool" run --env-report "$out/env/env_report.json" --output "$out/run" --time-budget 900
printf 'model:\n  type: gpu_stressor\n  action: analyze\n  records: %s/run\n' "$out" > "$out/analysis.yaml"
python3 run.py -c "$out/analysis.yaml"
```

* **`prepare`** checks operator correctness. **`run`** collects timings. Time budgets are in seconds. Repeat the run command to resume pending work.
* **`measured_us`** is the median of session medians. **`latency_ratio`** divides it by the pressure-off median for the same operator.
* For a **`null`** ratio, check `reasons` and `$out/run/manifest.json`. Analysis requires a complete baseline and all planned sessions, with at least three per level.

## Adding a Custom CUDA Kernel

* Extend [common.py](gpu/common.py) with the family name, input checks, and memory estimate.
* In [operators.py](gpu/operators.py), prepare inputs, provide a reference for correctness, and return the callable, tensors, output, and implementation identity from `prepare_operator`.
* Launch the kernel on the worker's current CUDA stream. Update [worker preparation](gpu/pressure_worker.py) and [dependency checks](gpu/memory_pressure.py) for your backend, then add its case to `operators.json`.
