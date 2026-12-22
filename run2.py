#!/usr/bin/env python

from argparse import ArgumentParser
from pathlib import Path
from run_src.model import evaluate
from run_src.utils import parse_array_char_output, results_to_csv
import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import yaml


def get_deep(dictionary, key, default=None):
    key = key.split(".", 1)
    if not isinstance(dictionary, dict) or not key[0] in dictionary:
        return default
    if len(key) > 1:
        return get_deep(dictionary[key[0]], key[1])
    else:
        return dictionary[key[0]]


def merge(a, b):
    """Merge dict b into dict a."""
    for k, v in b.items():
        if k not in a or not isinstance(a[k], dict) or not isinstance(v, dict):
            a[k] = v
        else:
            merge(a[k], v)


def load_config(path):
    """Load a config file with the specified path."""
    path = Path(path)
    if not path.is_file():
        sys.exit("config file must exist")

    with path.open() as file:
        config = yaml.load(file, Loader=yaml.FullLoader)

    return config, path.stem


def load_external_configs(config):
    # If a system config path was specified, load it and replace the existing
    # config section with its contents.
    sys_config_path = get_deep(config, "system.sys_config_path")
    if sys_config_path is not None:
        with open(sys_config_path, "r") as file:
            merge(config["system"], yaml.load(file.read(), Loader=yaml.FullLoader))

    # If an array characterization config path was specified, load it and
    # replace the existing config section with its contents.
    array_characterization_config = get_deep(config, "tech.array_characterization_config")
    if array_characterization_config is not None:
        with open(array_characterization_config, "r") as file:
            merge(config["tech"], yaml.load(file.read(), Loader=yaml.FullLoader))


check_config_funcs = []


def check_config(config):
    # This should return either OK, fatal error, or skip
    # Warnings can just be printed
    for func in check_config_funcs:
        func(config)


def check_config_func(func):
    check_config_funcs.append(func)
    return func


# @check_config_func
# def check_basics(config):
#     ...


def create_base_output_dir(base_dir, config_name):
    """Create a new output directory of the form results/config_name_#."""
    output_dir = None
    i = 1
    while output_dir is None or output_dir.exists():
        output_dir = base_dir / "results" / f"{config_name}_{i}"
        i += 1
    output_dir.mkdir()
    return output_dir


def sweep(super_config):
    """Given a dict, generate every combination of values such that there are
    no lists in the resulting dicts."""
    if isinstance(super_config, list):
        yield from super_config
    elif isinstance(super_config, dict):
        if len(super_config) == 0:
            yield {}
            return
        key, values = next(iter(super_config.items()))
        for value in sweep(values):
            config = copy.deepcopy(super_config)
            del config[key]
            yield from [c | {key: value} for c in sweep(config)]
    else:
        yield super_config


def hash_config(config):
    """Generate a simple 6-character hash for a given config dict."""
    return hashlib.sha1(json.dumps(config, sort_keys=True).encode("utf-8")).hexdigest()[:6]


def load_apps_results(output_dir):
    results = []
    for path in output_dir.glob("*pattern*.json"):
        with path.open() as file:
            results.append(json.load(file))
    return results


def generate_apps_config_name(config):
    if config["run"] == "new":
        return f"apps_{config["profiler"]}_{config["executable"]}_{hash_config(config)}"
    else:
        path = Path(config["patternconfig_path"])
        return f"apps_{config["profiler"]}_{path.stem}_{hash_config(config)}"


def run_apps(base_dir, base_output_dir, config_name, config):
    """Runs the apps interface with the provided configuration."""

    # First, check if we're loading an existing run.
    if config["run"] == "existing":
        with open(config["patternconfig_path"]) as file:
            return [json.load(file)]

    # Otherwise, create a new output directory and run the command.
    output_dir = base_output_dir / config_name
    if output_dir.is_dir():
        return load_apps_results(output_dir)
    output_dir.mkdir()

    # Construct the command to run the apps interface.
    apps_dir = base_dir / "apps"
    command = [
        "python3", apps_dir / "main.py",
        "--profiler", config["profiler"],
        "--action", "both",
    ]

    if config["profiler"] != "perf":
        command += ["--config", config.get("config", apps_dir / "config" / "memcount_config.txt")]

    if "arch" in config:
        command += ["--arch", config["arch"]]
    if "level" in config:
        command += ["--level", config["level"]]

    # The executable must be the last argument.
    command += ["--executable", config["executable"]]

    print(f"[apps]: running {config_name}")
    subprocess.run(command, cwd=output_dir, check=True, capture_output=True)
    return load_apps_results(output_dir)


def load_tech_results(output_dir):
    results = []
    for path in output_dir.glob("*.yaml"):
        results.append(parse_array_char_output(path))
    return results


def generate_tech_config_name(config):
    if config["run"] == "new":
        memory_cell = Path(config["MemoryCellInputFile"]).stem
        capacity = f"{config["Capacity"]["Value"]}{config["Capacity"]["Unit"]}"
        return f"tech_{memory_cell}_{capacity}_{config["OptimizationTarget"]}_{hash_config(config)}"
    else:
        path = Path(config["array_characterization_result_path"])
        return f"tech_{path.stem}_{hash_config(config)}"



def run_tech(base_dir, base_output_dir, config_name, config):
    """Runs the array characterizer with the provided configuration."""

    # First, check if we're loading an existing run.
    if config["run"] == "existing":
        return [parse_array_char_output(config["array_characterization_result_path"])]

    # Otherwise, create a new output directory and run the command.
    output_dir = base_output_dir / f"tech_{config_name}"
    if output_dir.is_dir():
        return load_tech_results(output_dir)
    output_dir.mkdir()

    # Set the output directory in the config.
    config["OutputDirectory"] = str(output_dir) + "/"

    msxac_path = base_dir / "tech" / "ArrayCharacterization" / "msxac"

    # Write the config to a temporary YAML file and run msxac.
    print(f"[tech]: running {config_name}")
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yml") as config_file:
        yaml.dump(config, config_file)
        subprocess.run([msxac_path, config_file.name], check=True, capture_output=True)

    return load_tech_results(output_dir)


def main():
    parser = ArgumentParser()
    parser.add_argument("-c", "--config", required=True)
    args = parser.parse_args()

    super_config, config_name = load_config(args.config)

    base_dir = Path(__file__).parent
    base_output_dir = create_base_output_dir(base_dir, config_name)

    # Each config must be sweeped, and then any external configs that were
    # loaded must be sweeped as well, hence the "two-layer" sweep here.
    configs = []
    for config in sweep(super_config):
        load_external_configs(config)
        configs += list(sweep(config))

    for i, config in enumerate(configs):
        print(f"[main]: config {i+1}/{len(configs)}")

        check_config(config)

        # Run apps interface
        apps_config_name = generate_apps_config_name(config["apps"])
        try:
            apps_results = run_apps(base_dir, base_output_dir, apps_config_name, config["apps"])
        except:
            print(f"[apps]: skipping {apps_config_name} (tool failed)")
            continue

        # Run array characterizer
        tech_config_name = generate_tech_config_name(config["tech"])
        try:
            tech_results = run_tech(base_dir, base_output_dir, tech_config_name, config["tech"])
        except:
            print(f"[tech]: skipping {tech_config_name} (tool failed)")
            continue

        print(f"[model]: running {apps_config_name} x {tech_config_name}")
        for apps_result, tech_result in zip(apps_results, tech_results):
            # Sniper has a slightly different JSON schema for the apps result.
            if config["apps"]["profiler"] == "sniper":
                for benchmark in apps_result:
                    model_result = evaluate(config["tech"], benchmark, tech_result)
                    results_to_csv(config["apps"], config["tech"], apps_config_name, benchmark, tech_result, model_result, base_output_dir / "results.csv")
            else:
                model_result = evaluate(config["tech"], apps_result, tech_result)
                results_to_csv(config["apps"], config["tech"], apps_config_name, apps_result, tech_result, model_result, base_output_dir / "results.csv")


if __name__ == "__main__":
    main()
