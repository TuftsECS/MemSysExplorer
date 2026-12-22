# MemSysExplorer

**MemSysExplorer (MSX)** helps researchers evaluate how application behavior, system settings, and memory technology affect performance, energy, and area.

## Key Components

1. **[Workload Profilers](apps/profilers/README.md)**
   Collect memory access patterns with Sniper, Perf, DynamoRIO, Nsight Compute, or NVBit.

2. **[GPU Stressors](apps/stressors/README.md)**
   Measure how an operator's latency changes as a second CUDA workload increases memory pressure.

3. **[Memory Technology](tech/README.md)**
   Explore array area, latency, and energy with ArrayCharacterization. Use msxFI for fault injection and resilience studies.

4. **[Analytical Models](run_src/)**
   Combine access counts with technology costs or predict CPU runtime and cache energy from a baseline profile.

5. **[Data Visualization](dataviz/README.md)**
   Explore and filter design results using the interactive visualization tools.

---

## Getting Started

Run the commands from the repository root with Python 3.10 or later.

```bash
python3 -m pip install -r run_src/requirements.txt
```

> Both examples print JSON and run without a simulator or GPU. The GPU example uses recorded H100 measurements. The CPU example uses a measured CPU2026 baseline and illustrative SRAM properties.

### Example 1. Analyze GPU Memory Pressure

```bash
python3 run.py -c configs/gpu_stressor/analysis.yaml
```

* Compare FlashInfer paged attention on an NVIDIA H100 at three memory pressure levels.
* At one stressor block per SM, median latency rose from 17.696 to 219.552 µs, or **12.41×** the pressure-off latency.
* To collect your own measurements, follow the [GPU stressor workflow](apps/stressors/README.md#running-the-gpu-stressor).

### Example 2. Predict CPU Runtime and Cache Energy

```bash
python3 run.py -c configs/cpu_prediction/example.yaml
```

* Edit [example.yaml](configs/cpu_prediction/example.yaml) to select a dataset and short workload name, such as `cpu2026` and `fotonik3d`.
* Compare predicted runtime with the baseline for each matching sample. Add SRAM access energies and leakage power to estimate cache energy and energy–delay product (EDP).
* See [CPU prediction](configs/cpu_prediction/README.md) for optional suite and sample filters and [datasets](run_src/datasets/README.md) for available workloads and units.

---

## End-to-End Pipeline

Use the [pipeline configuration guide](configs/README.md) to combine profiling and array characterization. Install pandas and follow the [application](apps/README.md) and [technology](tech/README.md) setup instructions for your selected tools.

### Example Configuration

The following example reuses existing Sniper and array results.

```bash
python3 -m pip install pandas
python3 run.py -c configs/sniper_run_config_existing/sniper_existing_run.yaml
```

A pipeline configuration contains three sections.

* **`system`** defines the design target, capacity, word width, and optimization target. Supply multiple capacities for a sweep. System settings take precedence over overlapping technology settings.
* **`apps`** selects a profiler or a saved workload profile. For example, use Sniper for a cache study or DynamoRIO for a RAM study.
* **`tech`** selects new array characterizations or existing result files. Match the capacity and optimization target to the system configuration.

[The access-cost model](run_src/model.py) combines access counts with per-access latency, dynamic energy, and leakage power. The [results directory](results/README.md) contains a numbered folder for each pipeline run.

```text
results/<config_name>_<N>/
├── apps_output/     # New profiler outputs, when requested
├── tech_output/     # New array results, when requested
└── model_output/    # CSV by workload, memory technology, and capacity
```

> Use a standalone `model` section for the two offline examples above. Keep it separate from the three-section pipeline configuration.

---

## Testing

Run the offline CPU and GPU tests from the repository root.

```bash
python3 -B -m unittest discover -s testing -p 'test_*.py'
```

---

## Further Reading

* [Profiler development](apps/profilers/README.md) covers interfaces and registration.
* [GPU stressors](apps/stressors/README.md) covers workload selection, CUDA setup, and result interpretation.
* [MSX project website](https://msx.ece.tufts.edu/) provides updates, example data, and contact information.

This project is supported by [NSF CIRC Award #2346435](https://www.nsf.gov/awardsearch/showAward?AWD_ID=2346435&HistoricalAwards=false).
