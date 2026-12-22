# CPU Runtime and Cache EDP

MSX uses a measured workload baseline to predict runtime, cache energy, and energy–delay product (EDP) for different LLC organizations.

## Running the Example

From the repository root, use Python 3.10 or later.

```bash
python3 -m pip install -r run_src/requirements.txt
python3 run.py -c configs/cpu_prediction/example.yaml
```

---

## 1. Select a Workload

Edit [example.yaml](example.yaml) and rerun the command above.

* **`dataset`** — Choose `cpu2017` or `cpu2026`.
* **`workload`** — Use a short name from the [workload list](../../run_src/datasets/README.md), such as `gcc` or `fotonik3d`.
* **`suite` and `sample`** — Optional filters. For example, select `intrate` or `intspeed` for CPU2026 `ntest`. Omit both filters to see every matching sample separately.

## 2. Specify Memory Technology Parameters

The example compares a measured baseline with an illustrative 16 MiB SRAM design.

```yaml
model:
  type: cpu_analytical
  dataset: cpu2026
  workload: fotonik3d
  targets:
    - {read_cycles: 5, write_cycles: 3}
    - read_ns: 3.5
      write_ns: 4
      capacity_KiB: 16384
      read_energy_pJ: 40
      write_energy_pJ: 50
      tag_read_pJ: 5
      tag_write_pJ: 6
      total_leakage_mW: 25
      total_area_mm2: 4.2
```

* **Runtime** — Supply read and write latencies in cycles or nanoseconds. MSX rounds each latency up to whole cycles at 2.2 GHz.
* **Cache energy and EDP** — Include all four data and tag access energies in pJ and total cache leakage in mW. Area is optional.
* **Existing characterization** — Replace the second target with `- characterization: results/sram_cache.yaml` to load a matching 16 MiB SRAM cache result from ArrayCharacterization.

## 3. Read the Predictions

Open `samples` in the JSON output. Each sample lists its `predictions` in the same order as `targets`.

| Output | Meaning | Example SRAM target |
|---|---|---:|
| `runtime_ms` | Predicted application runtime | 423.779 ms |
| `energy_mJ` | Dynamic plus leakage energy for the cache and tags | 17.756 mJ |
| `edp_mJ_ms` | Cache energy × application runtime | 7,524.607 mJ·ms |

* Compare designs for the same sample. The example baseline takes 421.285 ms at five read cycles and three write cycles.
* The predictor holds access counts fixed. CPU2017 uses measured array counters and CPU2026 uses reconstructed activity.
* Treat `within_study_hull: false` as a warning that the latency pair falls outside the original SRAM study range.

For your own counters, use [inline.yaml](inline.yaml) in place of the dataset example.
