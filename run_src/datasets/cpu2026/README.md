# CPU2026

* [Baseline counters](counters.csv) cover 17 workloads and 18 variants. Both Rate and Speed are available for `ntest`.
* [Validation measurements](runtime.csv) cover 15 variants at 33 latency pairs each. The Speed variant of `ntest` and Rate variants of `roms` and `zstd` have no matched targets.
* Runtime comes from measured windows with different instruction counts and warmups. Cache activity is reconstructed from baseline counters.
* CPU2026 measurements were excluded from training. The comparison excludes 31 runs lacking launch metadata and six shorter read-only runs.

See the [dataset guide](../README.md) for workload names, units and sample selection.
