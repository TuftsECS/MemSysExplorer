# CPU Workload Datasets

Select a dataset and short workload name in the [CPU prediction example](../../configs/cpu_prediction/example.yaml). The baseline uses a 16 MiB LLC with five read cycles and three write cycles.

## Available Workloads

| Dataset | Suite | Workloads |
|---|---|---|
| [cpu2017](cpu2017/README.md) | fpspeed | bwaves, cactubssn, cam4, fotonik3d, lbm, nab, pop2, roms, wrf |
| [cpu2017](cpu2017/README.md) | intspeed | deepsjeng, exchange2, gcc, leela, mcf, omnetpp, perlbench, x264, xalancbmk, xz |
| [cpu2026](cpu2026/README.md) | fprate | astcenc, flightdm, fotonik3d, lbm, nest, ocio, palm, roms |
| [cpu2026](cpu2026/README.md) | intrate | cppcheck, cpython, ntest, omnetpp, sealcrypto, sqlite, vpr, zstd |
| [cpu2026](cpu2026/README.md) | intspeed | ntest, xz |

## Key Components

1. **`counters.csv`** contains the instruction count, baseline runtime in milliseconds, five activity counts, and 13 model features for each observation.
2. **`runtime.csv`** contains target latencies in cycles and measured runtime in milliseconds. It is used only for validation.
3. **[`models/`](models/)** contains frozen numerical parameters. Known workload families use their held-out model. Unseen families use FINAL.

Join the CSVs by `workload`, `suite`, and `sample` within the same dataset. Sample numbers start at 1 for each workload and suite. Each sample has its own baseline. Omitting the sample selector returns all matches separately.

## Counter Definitions

* `read` and `write` count data-array read and write hits. `fill` counts fills, `wb` counts incoming dirty writebacks and `tag` counts miss tag probes. The `activity_source` field distinguishes array counters from estimated counts.
* `_per_ki` means per 1,000 instructions. Store times use nanoseconds. Miss rate and stall fraction are fractions. Memory-level parallelism is dimensionless.
* Empty ratios use the training imputer. Miss-based fills and L2 modified/owned evictions are model features. Energy accounting uses the five activity counts.

## Model Selection

The predictor applies log1p to nonnegative features, imputes missing values and standardizes the result. It selects the lowest predicted cost among C0 through C3. It selects a flat response only when C0 wins and its cost exceeds the flat cost by more than the fitted threshold.

> Local research data. Review redistribution rights for measurements and fitted parameters before publication. The private source mapping and dataset generation tools remain outside this repository.
