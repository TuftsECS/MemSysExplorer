"""Frozen two-stage MSX runtime inference and per-window SRAM cache energy.

The fixed reference is one active thread at 2.2 GHz, 16 MiB LLC, R5W3.
Prediction uses only baseline counters and target organization properties.
"""

import csv
import json
import math
from pathlib import Path
import re

import yaml

DATASETS = Path(__file__).with_name("datasets")
MODELS = DATASETS / "models"
OPERATIONS = ("read", "write", "fill", "wb", "tag")
ENERGIES = ("read_energy_pJ", "write_energy_pJ", "tag_read_pJ", "tag_write_pJ")
REFERENCE = {"read_cycles": 5, "write_cycles": 3, "capacity_KiB": 16384, "frequency_GHz": 2.2}


def number(value, name, *, positive=False):
    if (type(value) not in (float, int) or not math.isfinite(value)
            or value < 0 or (positive and value == 0)):
        raise ValueError(f"Invalid {name}: {value!r}")
    return value


def features(counters):
    """Derive the 13 calibration features. Missing ratios use training imputation."""
    # Even when a ratio has a zero denominator, its numerator must be a
    # registered counter. Otherwise an unsupported profiler could look idle.
    if not isinstance(counters, dict):
        raise ValueError("Expected a mapping of baseline counters")
    for key in ("outstandingLongLatencyInsns", "stores-latency", "store_queue.total-delay"):
        number(counters["rob_timer." + key], key)

    def get(key):
        return number(counters[key], key)

    def timer(key):
        return get("rob_timer." + key)

    n = number(get("performance_model.instruction_count"), "instructions", positive=True)
    elapsed = number(get("performance_model.elapsed_time"), "elapsed fs", positive=True)
    loads, stores, lm, sm = (get("L3." + k) for k in
                             ("loads", "stores", "load-misses", "store-misses"))
    if lm > loads or sm > stores:
        raise ValueError("LLC misses cannot exceed accesses")
    cycles = timer("outstandingLongLatencyCycles")
    writes = timer("stores-count")
    values = {
        "read_hits_per_ki": (loads - lm) / n * 1000,
        "write_hits_per_ki": (stores - sm) / n * 1000,
        "fills_per_ki": (lm + sm) / n * 1000,
        "writebacks_per_ki": (get("L2.evict-M") + get("L2.evict-O")) / n * 1000,
        "l3_miss_rate": (lm + sm) / (loads + stores) if loads + stores else None,
        "mem_mlp": timer("outstandingLongLatencyInsns") / cycles if cycles else None,
        "l3_stall_fraction": timer("cpiDataCacheL3") / elapsed,
        "stores_per_ki": writes / n * 1000,
        "avg_store_latency_ns": timer("stores-latency") / writes / 1e6 if writes else None,
        "store_queue_full_per_ki": timer("store_queue.no-free-slots") / n * 1000,
        "store_queue_wait_ns_per_store": timer("store_queue.total-delay") / writes / 1e6 if writes else None,
        "dram.reads_per_ki": get("dram.reads") / n * 1000,
        "dram.writes_per_ki": get("dram.writes") / n * 1000,
    }
    # Energy accounting uses physical counters when available. Its proxies
    # intentionally differ from the miss and eviction features used for training.
    keys = ["L3.array-" + op + "-ops" for op in OPERATIONS]
    if any(key in counters for key in keys):
        return values, elapsed / 1e12, [get(key) for key in keys], "array_counters"
    proxy = [loads - lm, stores - sm, get("dram.reads"), get("L2.evict-M"), lm + sm]
    return values, elapsed / 1e12, proxy, "reconstructed"


def calibration(family):
    """Use the family-held-out fold for a known family, FINAL for unseen families."""
    if not isinstance(family, str) or family.endswith(("_r", "_s")) or not re.fullmatch(r"[a-z0-9_+-]+", family):
        raise ValueError("Expected a lowercase workload family without suite suffix")
    fold = family if (MODELS / (family + ".json")).is_file() else "FINAL"
    model = json.loads((MODELS / (fold + ".json")).read_text())
    if (model["version"] != 1 or model["fold"] != fold
            or model["transform"] != "log1p_nonnegative" or family in model["training_families"]):
        raise ValueError("Incompatible calibration or workload family included in training")
    return model


def response(model, values):
    """Return response class and fractional read/write sensitivity per extra cycle."""
    z = []
    for name, impute, mean, scale in zip(model["features"], model["impute"],
                                        model["mean"], model["scale"], strict=True):
        value = values[name]
        transformed = impute if value is None else math.log1p(number(value, name))
        z.append((transformed - mean) / scale)
    costs = [sum(w * x for w, x in zip(row, z, strict=True)) + bias
             for row, bias in zip(model["coefficients"], model["intercepts"], strict=True)]
    best = min(range(4), key=costs.__getitem__)
    if best == 0 and costs[0] - costs[4] > model["delta"]:
        best = 4
    a, b = model["centers"][best]
    return ("C0", "C1", "C2", "C3", "Zero")[best], a, b


def _processed(row, family):
    """Read calibrated features directly. Empty ratios use the training imputer."""
    model = calibration(family)
    values = {k: float(row[k]) if row[k] else None for k in model["features"]}
    ops = None
    if any(k in row for k in OPERATIONS):
        ops = [number(float(row[k]), k) for k in OPERATIONS]
    source = row.get("activity_source", "processed_estimate") if ops else "unavailable"
    return family, model, values, float(row["baseline_ms"]), ops, source


def _dataset(config, targets):
    """Keep repeated measurements separate. No validation targets enter inference."""
    if set(config) - {"dataset", "workload", "suite", "sample", "targets"}:
        raise ValueError("Use dataset and workload without separate baseline settings")
    dataset = config["dataset"]
    if dataset not in ("cpu2017", "cpu2026"):
        raise ValueError("Expected dataset cpu2017 or cpu2026")
    workload = config.get("workload")
    if not isinstance(workload, str) or not workload.strip():
        raise ValueError("Supply a short workload name such as fotonik3d")
    workload = workload.strip().lower()
    suite = config.get("suite")
    sample = config.get("sample")
    if sample is not None and (type(sample) is not int or sample < 1):
        raise ValueError("sample must be a positive integer")
    with (DATASETS / dataset / "counters.csv").open(newline="") as stream:
        rows = [r for r in csv.DictReader(stream) if r["workload"] == workload
                and (suite is None or r["suite"] == suite)
                and (sample is None or int(r["sample"]) == sample)]
    if not rows:
        raise ValueError(f"No matching {dataset} observation for {workload}, suite={suite}, sample={sample}")
    results = []
    for row in rows:
        result = _evaluate_profile(_processed(row, workload), targets)
        result.update(suite=row["suite"], sample=int(row["sample"]), instructions=int(row["instructions"]))
        results.append(result)
    return dict(dataset=dataset, workload=workload, samples=results)


def _profile(baseline):
    if "csv" in baseline:
        if set(baseline) != {"csv", "profile"}:
            raise ValueError("Specify only csv and profile for a processed baseline")
        with open(baseline["csv"], newline="") as stream:
            matches = [row for row in csv.DictReader(stream) if row["profile"] == baseline["profile"]]
        if len(matches) != 1:
            raise ValueError("Expected exactly one matching baseline profile")
        row = matches[0]
        return _processed(row, row["family"])
    if "file" in baseline:
        if set(baseline) != {"file"}:
            raise ValueError("Specify only file for a saved counter profile")
        with open(baseline["file"]) as stream:
            baseline = json.load(stream)
    if not isinstance(baseline, dict) or set(baseline) != {"family", "counters", *REFERENCE}:
        raise ValueError("Provide a counter profile (family, counters and reference settings), file or CSV")
    if any(baseline[k] != v for k, v in REFERENCE.items()):
        raise ValueError(f"Expected baseline {REFERENCE}")
    family = baseline["family"]
    return family, calibration(family), *features(baseline["counters"])


def organization(path):
    """Load one native cache characterization. Use data-array timing, including writes."""
    with open(path) as stream:
        record = yaml.safe_load(stream)
    if not isinstance(record, dict):
        raise ValueError("Expected one SRAM cache characterization mapping")
    cap = record["Capacity"]
    size = cap["Value"] * {"B": 1/1024, "KB": 1, "MB": 1024, "GB": 1024**2}[cap["Unit"]]
    if str(record["MemoryCell"]["MemoryCellType"]).upper() != "SRAM":
        raise ValueError("The energy model currently supports SRAM only")
    cache = record["CacheDesign"]
    data = record["DataArray"]["Results"]
    tag = record["TagArray"]["Results"]
    return {
        "capacity_KiB": size,
        "read_ns": data["Timing"]["Read"]["Latency_ns"],
        "write_ns": data["Timing"]["Write"]["Latency_ns"],
        "total_area_mm2": cache["Area"]["Total_mm2"],
        "total_leakage_mW": cache["Power"]["CacheTotalLeakagePower_mW"],
        "read_energy_pJ": data["Power"]["Read"]["DynamicEnergy_pJ"],
        "write_energy_pJ": data["Power"]["Write"]["DynamicEnergy_pJ"],
        "tag_read_pJ": tag["Power"]["Read"]["DynamicEnergy_pJ"],
        "tag_write_pJ": tag["Power"]["Write"]["DynamicEnergy_pJ"],
    }


# Counterclockwise latency pairs from the MSX SRAM study's edp_study/hull.txt.
# This flag reproduces the DSE filter, independently of runtime calibration.
STUDY_HULL = ((4, 443), (5, 3), (256, 3), (774, 36), (104, 3051),
              (22, 2977), (17, 2970), (5, 2048))


def in_study_hull(r, w):
    return all((x2 - x1) * (w - y1) >= (y2 - y1) * (r - x1)
               for (x1, y1), (x2, y2) in zip(STUDY_HULL, STUDY_HULL[1:] + STUDY_HULL[:1]))


def predict(target, baseline_ms, a, b, ops):
    """Evaluate one cycle pair or one organization with fixed baseline activity."""
    if "characterization" in target:
        if len(target) != 1:
            raise ValueError("Do not override a characterization with inline fields")
        target = organization(target["characterization"])
    allowed = {"read_cycles", "write_cycles", "read_ns", "write_ns", "total_area_mm2",
               "total_leakage_mW", "capacity_KiB", *ENERGIES}
    if set(target) - allowed:
        raise ValueError(f"Unexpected target fields: {sorted(set(target) - allowed)}")
    if target.get("capacity_KiB", 16384) != 16384:
        raise ValueError("Target must match the 16 MiB baseline")
    if "read_ns" in target or "write_ns" in target:
        if "read_cycles" in target or "write_cycles" in target:
            raise ValueError("Supply one timing representation")
        r, w = (math.ceil(2.2 * number(target[k], k, positive=True)) for k in ("read_ns", "write_ns"))
    else:
        r, w = target["read_cycles"], target["write_cycles"]
        if any(type(x) is not int or x < 1 for x in (r, w)):
            raise ValueError("Latency cycles must be positive integers")
    ratio = number(1 + a * (r - 5) + b * (w - 3), "runtime ratio", positive=True)
    ms = number(baseline_ms * ratio, "runtime ms", positive=True)
    result = dict(read_cycles=r, write_cycles=w, runtime_ratio=ratio, runtime_ms=ms,
                  within_study_hull=in_study_hull(r, w))
    if "total_area_mm2" in target:
        result["total_area_mm2"] = number(target["total_area_mm2"], "area", positive=True)
    if any(k in target for k in (*ENERGIES, "total_leakage_mW")):
        if ops is None:
            raise ValueError("Energy requires baseline array operation counts")
        read, write, fill, wb, tag = ops
        counts = (read, write + fill + wb, read + write + tag + wb, fill)
        dynamic = sum(n * number(target[k], k) for n, k in zip(counts, ENERGIES)) * 1e-9
        leakage = number(target["total_leakage_mW"], "leakage") * ms * 1e-3
        result.update(dynamic_mJ=dynamic, leakage_mJ=leakage, energy_mJ=dynamic + leakage,
                      edp_mJ_ms=(dynamic + leakage) * ms)
    return result


def _evaluate_profile(profile, targets):
    family, model, values, ms, ops, source = profile
    number(ms, "baseline_ms", positive=True)
    category, a, b = response(model, values)
    return dict(fold=model["fold"], source_sha256=model["source_sha256"],
                category=category, a=a, b=b, baseline_ms=ms, activity_source=source,
                predictions=[predict(t, ms, a, b, ops) for t in targets])


def evaluate(config):
    """Predict each matching dataset sample or a single user-provided baseline."""
    if not isinstance(config, dict):
        raise ValueError("Expected a CPU model configuration")
    targets = config.get("targets")
    if not isinstance(targets, list) or not targets or not all(isinstance(t, dict) for t in targets):
        raise ValueError("Expected a nonempty list of target mappings")
    if "dataset" in config:
        return _dataset(config, targets)
    if set(config) != {"baseline", "targets"} or not isinstance(config["baseline"], dict):
        raise ValueError("Supply dataset and workload, or a baseline mapping")
    baseline = config["baseline"]
    profile = _profile(baseline)
    return dict(family=profile[0], profile=baseline.get("profile"), **_evaluate_profile(profile, targets))
