# CPU2017

* [Baseline counters](counters.csv) cover 80 observations from 19 workloads.
* [Validation measurements](runtime.csv) cover 1,223 workload and latency combinations. Coverage differs across samples.
* The 16 MiB SPECspeed runs use measured array counters. Each row describes a measured instruction window.
* The frozen model uses a held-out calibration for each workload family. The training snapshot contains 1,183 nonreference targets. The validation inventory has a different scope.

See the [dataset guide](../README.md) for workload names, units and sample selection.
