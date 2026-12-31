#!/usr/bin/env python3
"""Compare what validation costs in two checkouts, one process per workload.

Usage: measure_validation_cost.py RESULT_JSON BEFORE_CHECKOUT AFTER_CHECKOUT [WORKLOAD...]

Both must be disposable copies of the repository: the probe is copied into their
examples/ and built there in release mode. Wall-clock time, CPU time and peak
resident memory are the kernel's figures for the whole process.
With workloads, only those are measured, and the others in RESULT_JSON stay.
"""

import json
import os
from pathlib import Path
import platform
import resource
import shutil
import statistics
import subprocess
import sys
import time

PROBE = Path(__file__).with_suffix(".rs")
CRATE = Path("crates/clouddialect-contracts")
WORKLOADS = ("ordinary-contract", "ordinary-manifest", "long-id", "long-version", "long-pack-id", "repeated-valid",
             "repeated-invalid", "independent-errors", "independent-fidelity", "independent-gaps")
ADDRESS_SPACE = 8 << 30
SECONDS = 60


def build(checkout):
    crate = checkout / CRATE
    (crate / "examples").mkdir(exist_ok=True)
    shutil.copy(PROBE, crate / "examples/measure.rs")
    subprocess.run(["cargo", "build", "--release", "--locked", "--quiet", "--example", "measure"], cwd=crate, check=True)
    return crate / "target/release/examples/measure"


def once(program, workload):
    def limit():
        resource.setrlimit(resource.RLIMIT_AS, (ADDRESS_SPACE, ADDRESS_SPACE))
        resource.setrlimit(resource.RLIMIT_CPU, (SECONDS, SECONDS))

    begin = time.monotonic()
    child = subprocess.Popen([program, workload], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, preexec_fn=limit)
    output = child.stdout.read()
    _, status, used = os.wait4(child.pid, 0)
    child.returncode = os.waitstatus_to_exitcode(status)
    return {"exit": child.returncode, "wall_s": time.monotonic() - begin, "cpu_s": used.ru_utime + used.ru_stime,
            "peak_mb": used.ru_maxrss / 1024, "result": json.loads(output) if output else None}


def measure(program, workload):
    runs = [once(program, workload)]
    while len(runs) < 5 and runs[0]["wall_s"] < 3:
        runs.append(once(program, workload))
    middle = {name: round(statistics.median(run[name] for run in runs), 3) for name in ("wall_s", "cpu_s", "peak_mb")}
    return {"runs": len(runs), "exit": sorted({run["exit"] for run in runs}), **middle, "result": runs[0]["result"]}


def main():
    target, *checkouts = map(Path, sys.argv[1:4])
    chosen = sys.argv[4:]
    programs = [build(checkout.resolve()) for checkout in checkouts]
    report = {
        "rustc": subprocess.run(["rustc", "--version"], cwd=checkouts[0] / CRATE, capture_output=True, text=True).stdout.strip(),
        "profile": "release", "kernel": platform.release(), "cpus": os.cpu_count(),
        "limits": {"address space": ADDRESS_SPACE, "CPU seconds": SECONDS}, "values": "median of the runs",
        "revisions": [subprocess.run(["git", "describe", "--always", "--dirty", "--abbrev=40"], cwd=checkout,
                                     capture_output=True, text=True).stdout.strip() for checkout in checkouts],
        "workloads": {},
    }
    if chosen:
        report["workloads"] = json.loads(target.read_text())["workloads"]
        assert report == json.loads(target.read_text()), "the others were measured under other conditions"
    for workload in chosen or WORKLOADS:
        report["workloads"][workload] = dict(zip(("before", "after"), (measure(program, workload) for program in programs)))
        print(workload, json.dumps(report["workloads"][workload]), flush=True)
    target.write_text(json.dumps(report, indent=1) + "\n")


if __name__ == "__main__":
    main()
