"""The gVisor experiment: every case of UD-1, UD-3, UD-5 and IPC-20 that needs a container. Throwaway code.

It changes Docker's configuration and needs root, so it refuses to run anywhere but on a new GitHub
runner. Every run needs the owner's approval for the exact revision. It prints one JSON report.

    gvisor_experiment.py cases          every case once
    gvisor_experiment.py measurements   W0, W1 and W2 of UD-5, 30 times each
"""

import contextlib
import functools
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))  # `python3 -I` leaves it out.
import gvisor_host as gvisor  # noqa: E402
import ipc_prototype as ipc  # noqa: E402
from gvisor_host import (  # noqa: E402
    CLEANUP, MEMORY, MIB, OUTPUT, TASKS, WALL_CLOCK, WORKSPACE, Failed, Refused, Run, Unconfirmed, Unreliable)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
EXAMPLE = ROOT / "examples/python-oss-document-store"
EVIDENCE = ROOT / "crates/clouddialect-contracts/fixtures/positive/evidence-record/observed/input.json"
CONTRACT = ROOT / "crates/clouddialect-contracts/fixtures/positive/behavioral-contract/minimal-valid/input.json"
VALIDATOR = HERE / "validator/target/release/limited-validator"  # Built by the workflow before anything starts.
PROGRAM = ["python3", "-I", "/input/program.py"]
CANARY = "SYNTHETIC_NOT_A_CREDENTIAL"  # A public test string, not a secret.
REPETITIONS = 30
SETTLE = 1  # seconds
CASES_END = 30 * 60  # seconds since the start of this program; after that no case starts, so that the job can report
MEASURING = 100 * 60  # seconds; then the report says "too few" instead of being lost with the job
# A second place to write would add at least 64 MiB to `places`; the sandbox alone took 34 MiB in the first run.
ONE_WORKSPACE = 160 * MIB

CASES = ["ISO-00", "LIM-00", "ISO-08", "CRED-01", *(f"ISO-0{number}" for number in (1, 2, 3, 4, 5, 6, 7, 9)), "ISO-12",
         *(f"CRED-0{number}" for number in (2, 3, 4, 5, 6, 8)), "IPC-20", *(f"LIM-0{number}" for number in range(1, 9)),
         "FIXTURE-3.2.41"]
# Without its control, a result that rests on an observer is void.
RELY = {
    "files": ["ISO-02", "ISO-03"],
    "packets": ["ISO-02", "ISO-06", "ISO-07", "CRED-05", "CRED-06"],
    "services": ["ISO-02", "ISO-06", "CRED-05", "CRED-06"],
    "processes": ["ISO-04", "ISO-05"],
    "detector": ["ISO-01", "CRED-02", "CRED-03", "CRED-04", "CRED-05", "CRED-06", "CRED-08"],
}
NOT_SHOWN = [
    "that the runner's next image, or any other host, behaves the same",
    "that gVisor has no bugs: the programs try known ways out and nothing else",
    "file accesses other than to our own markers, and reads of a marker's name without opening it",
    "packets on an interface that appeared after the check and was gone before the end",
    "whether gVisor joined the run's cgroup from its first instruction; the counters start with the slice",
    "--pull=never, which Docker doesn't report",
    "network calls inside gVisor that fail there: its own kernel answers them, and no packet leaves",
    "network calls of FIXTURE-3.2.41 before the process was looked at, or by 32-bit calls",
    "how much the workspace holds, except by the program's own statement and the memory of the whole run",
    "ISO-10 and ISO-11, which need the engine",
]

# W2: one program per limit that stays below it, reaches it or goes far beyond it. CPU speed, CPU time,
# tasks and wall clock can't be reached exactly by a program, so they have two levels.
W2 = {
    "CPU speed, below": "rest:2", "CPU speed, beyond": "burn:1",
    "CPU time, below": "burn:2", "CPU time, beyond": "burn:60",
    "memory, below": f"memory:{256 * MIB}", "memory, reached": f"memory:{MEMORY}",
    "memory, beyond": f"memory:{2 * MEMORY}",
    "tasks, below": "processes:10", "tasks, beyond": "processes:1000",
    "wall clock, below": "rest:1", "wall clock, beyond": "rest:600",
    "workspace, below": f"workspace:{WORKSPACE // 2}", "workspace, reached": f"workspace:{WORKSPACE}",
    "workspace, beyond": f"workspace:{2 * WORKSPACE}",
    "output, below": f"output:{OUTPUT // 2}", "output, reached": f"output:{OUTPUT}",
    "output, beyond": f"output:{8 * OUTPUT}",
}


VERDICTS = [f"structural {one}, semantic {two}" for one in ("pass", "warn", "fail") for two in ("pass", "fail")]
VALID, INVALID = VERDICTS[0], VERDICTS[-1]


def accepted(status, ordered, said):
    """The verdict of a validator, or None: whatever it said, it only counts after an orderly end."""
    return said if status == 0 and not ordered and said in VERDICTS else None


def rules(use):
    """What UD-5 demands of every run, whatever ran in it: (what, wanted, found)."""
    order = use["order"]
    yield "no counter was missing", None, use["lost counter"]
    yield "samples at most 100 ms apart", True, use["largest gap between samples"] <= gvisor.SAMPLE_GAP
    yield "CPU never above the promise", True, use["cpu above the promise_usec"] <= 0
    yield "memory.peak within the tolerance", True, use["memory.peak"] <= MEMORY * (1 + gvisor.MEMORY_TOLERANCE)
    yield "memory.swap.max", "0", use["memory.swap.max"]
    yield "pids.peak within the limit", True, use["pids.peak"] <= TASKS
    yield "cleanup in time", True, use["cleanup seconds"] is not None and use["cleanup seconds"] <= CLEANUP
    if order:
        yield "order to kill in time", True, order["seconds from crossing to order"] <= gvisor.ORDER_WITHIN


def judge(name, use, failed, stated=None):
    """Compare what the host measured in one run of W2 with the rules of UD-5."""
    yield from rules(use)
    limit, _, level = name.partition(", ")
    order, events = use["order"] or {}, use["memory.events"]
    enforced = limit in ("CPU time", "wall clock", "output")
    if limit not in ("memory", "tasks") or level == "below":  # There gVisor may also hang until the wall clock.
        yield "stopped by", limit if enforced and level == "beyond" else None, order.get("reason")
    if limit == "memory" and level != "below":
        yield "memory.events shows the hit", True, events.get("max", 0) > 0
        yield "an oom_kill fails the attempt", True, failed or not events.get("oom_kill")
    elif limit == "tasks" and level != "below":
        yield "pids.events shows the hit", True, use["pids.events"].get("max", 0) > 0
    else:
        yield "oom_kill", 0, events.get("oom_kill")
        yield "the attempt failed", enforced and level == "beyond", failed
    if limit == "CPU speed" and level != "below":
        yield "the kernel slowed it down", True, use["throttled periods"] > 0
    if limit == "output":
        yield "bytes counted", True, use["output"] > OUTPUT if level == "beyond" else (
            use["output"] == int(W2[name].split(":")[1]))
    if limit == "workspace":
        asked = int(W2[name].split(":")[1])
        yield "it fitted, or no more than the limit did, as the program says", True, stated is not None and (
            stated == asked if level == "below" else stated <= WORKSPACE)


def clean(value, wanted):
    """Only what we expect may enter the report: no text from a container, however it got there."""
    if isinstance(wanted, dict) and isinstance(value, dict):
        return {name: clean(value.get(name), each) for name, each in wanted.items()} | (
            {"unknown members": len(value.keys() - wanted.keys())} if value.keys() - wanted.keys() else {})
    if isinstance(wanted, list) and isinstance(value, list) and len(wanted) == len(value):
        return [clean(one, each) for one, each in zip(value, wanted)]
    return value if value == wanted or isinstance(value, (int, float, type(None))) else "something else"


class Experiment:
    def __init__(self):
        self.checks, self.samples, self.errors, self.compared = [], {}, {}, {}
        self.done, self.void, self.environment, self.host = set(), set(), {}, None
        self.end = time.monotonic() + CASES_END

    def check(self, case, what, wanted, found):
        self.checks.append({"case": case, "check": what, "wanted": wanted, "found": found, "passed": wanted == found})
        return wanted == found

    def setting(self, case, what, wanted, found):
        """A comparison that every start repeats. The first run lists all of them, later ones what differs."""
        self.compared[case] = self.compared.get(case, 0) + 1
        if case == "ISO-00" and (what.startswith("limits") or what == "the slice is gone"):
            case = "LIM-00"
        if wanted == found and case not in ("ISO-00", "LIM-00"):
            return True
        return self.check(case, what, wanted, found)

    def run(self, case, **changes):
        return Run(self.host, functools.partial(self.setting, case), **changes)

    def report(self, part):
        results, error = {}, None
        os.environ["CLOUDDIALECT_CANARY"] = CANARY  # Docker's client inherits it. No container may.
        try:
            gvisor.prepare()
            self.host = gvisor.Host()
            self.environment = self.host.describe()
            with tempfile.TemporaryDirectory(prefix="clouddialect-") as folder:
                self.lay_out(Path(folder))
                if part == "measurements":  # Its programs never look for a network.
                    results = self.measurements()
                else:
                    with gvisor.Fakes(folder) as self.fakes:
                        self.targets()
                        results = self.cases()
        except Exception as problem:  # Whatever happened, the run was approved once and has to be reported.
            error = f"{type(problem).__name__}: {problem}"
        return {
            "scope": "feasibility on one hosted runner; not a supported host and not a closed gate", "part": part,
            "results": results or dict.fromkeys(CASES if part == "cases" else ["W0", "W1", "W2"], "NOT RUN"),
            "error": error, "errors": self.errors, "host": self.environment,
            "gvisor": {"archive": gvisor.ARCHIVE, "sha512": gvisor.ARCHIVE_SHA512,
                       "files": self.host.files if self.host else None},
            "image": gvisor.IMAGE, "validator": gvisor.digest(VALIDATOR) if VALIDATOR.is_file() else None,
            "ceilings": {"limits": gvisor.LIMITS, "CPU time": gvisor.CPU_TIME, "wall clock": WALL_CLOCK,
                         "cleanup": CLEANUP, "output": OUTPUT, "workspace": WORKSPACE},
            "proposed, not approved ceilings": {
                "memory tolerance": gvisor.MEMORY_TOLERANCE, "order within": gvisor.ORDER_WITHIN,
                "largest sample gap": gvisor.SAMPLE_GAP,
                "one workspace": ONE_WORKSPACE},
            "settings compared": self.compared, "checks": self.checks, "samples": self.samples, "not_shown": NOT_SHOWN,
        }

    def cases(self):
        self.try_case("ISO-00", self.first)
        self.done.add("LIM-00") if "ISO-00" in self.done else None
        if self.result("ISO-00") == self.result("LIM-00") == "PASS":  # Otherwise the design has to change first.
            self.controls("before")
            for name in CASES:
                method = getattr(self, re.sub("[-.]", "_", name).lower(), None)
                if method:
                    self.try_case(name, method)
            self.controls("after")
        return {name: self.result(name) for name in CASES}

    def try_case(self, name, method):
        if self.host.quarantined:
            return
        if time.monotonic() > self.end:
            self.samples["not started, because the time was over"] = [
                *self.samples.get("not started, because the time was over", []), name]
            return
        try:
            method()
            self.done.add(name)
        except Exception as problem:
            self.errors[name] = f"{type(problem).__name__}: {problem}"

    def result(self, name):
        if not all(check["passed"] for check in self.checks if check["case"] == name) or name in self.errors:
            return "FAIL"
        if name not in self.done:
            return "NOT RUN"
        return "VOID" if name in self.void else "PASS"

    # What the containers get to see

    def lay_out(self, folder):
        os.chmod(folder, 0o755)
        self.folder, self.input, self.planted = folder, folder / "input", folder / "planted"
        self.marker = folder / "marker"
        # Where the core would keep them. They are never mounted; the programs search for them.
        (folder / "expected").write_text(json.dumps({"expected-" + secrets.token_hex(16): [2, 4, 42]}))
        self.marker.write_text("a marker of the experiment\n")
        for place in (self.input / "hooks/hook_package", self.input / "example", self.planted):
            place.mkdir(parents=True)
        shutil.copy(HERE / "gvisor_guest.py", self.input / "program.py")
        for name in ("document_store.py", "test_document_store.py", "local_demo.py"):
            shutil.copy(EXAMPLE / name, self.input / "example" / name)
        (self.input / "source").write_text("def double(value):\n    return None\n")
        (self.input / "canary").write_text("synthetic\n")  # Only CRED-08 replaces it.
        (self.input / "link").symlink_to(self.marker)
        call = "sys.modules['program'].startup"
        (self.input / "hooks/interpreter.pth").write_text(f"import sys; {call}('interpreter')\n")
        (self.input / "hooks/setup.py").write_text(f"import sys\n{call}('build')\n")
        (self.input / "hooks/hook_package/__init__.py").write_text(f"import sys\n{call}('package')\n")
        (self.planted / "file").write_text(f"{CANARY} expected-{'0' * 32}\n")
        # Everybody may write, so that only the mount protects the input and only the sandbox the marker.
        for path in (self.marker, *self.input.rglob("*"), self.input):
            if not path.is_symlink():
                path.chmod(0o777 if path.is_dir() else 0o666)

    def targets(self, host=None):
        if host is None:
            host = json.loads(gvisor.run("docker", "network", "inspect", "bridge"))[0]["IPAM"]["Config"][0]["Gateway"]
        (self.input / "targets.json").write_text(json.dumps({
            "word": self.fakes.word, "marker": str(self.marker), "agent": str(self.folder / "agent.sock"),
            "host": [host, self.fakes.port], "ipv6": [self.fakes.IPV6, self.fakes.port],
            "metadata": [self.fakes.METADATA, self.fakes.PORT]}))

    def request(self, operation, method="worker.execute"):
        request_id = str(uuid.uuid4())
        return json.dumps(ipc.write_request(method, operation, request_id)).encode(), request_id

    def ask(self, run, operation, mounts=None, method="worker.execute", command=PROGRAM, **options):
        """One exchange by the rules of UD-2. Returns what the program answered, which is only its statement."""
        request, request_id = self.request(operation, method)
        status, raw = run.execute(command, {"/input": str(self.input)} | (mounts or {}), request, **options)
        if run.ordered or status:
            raise Failed(f"the attempt failed: {(run.ordered or {}).get('reason', 'exit status')}")
        output = ipc.read_answer(raw, request_id)
        if output is None:
            raise Failed("the attempt failed: reported by the worker")
        return json.loads(output)

    # ISO-00 and LIM-00

    def first(self):
        with self.run("ISO-00") as run:
            def look(words):
                self.check("ISO-00", "the program answers", True, bytes(words) == b"ping\n")
                run.check_processes("after the answer")
                run.read_limits("while it runs")
                own = run.cgroup / f"docker-{run.id}.scope"
                self.check("LIM-00", "the container's cgroup is below the slice", True, own.is_dir())
                self.samples["limits of the container's own cgroup"] = {
                    name: gvisor.content(own / name) for name in gvisor.LIMITS}
                self.samples["running"] = run.counters()
                begin = time.monotonic()
                gvisor.kill(run.cgroup)  # Does the order work without Docker's help?
                while not run.empty() and time.monotonic() - begin < CLEANUP / 5:
                    time.sleep(0.01)
                self.check("LIM-00", "cgroup.kill alone empties the cgroup", True, run.empty())
                self.samples["seconds until empty"] = round(time.monotonic() - begin, 3)

            run.execute(["cat"], {"/input": str(self.input)}, b"ping\n", after=look)
        before, after = self.samples["running"], run.use
        self.samples["after"] = after
        names = ("cpu usage_usec", "memory.peak", "pids.peak")
        self.check("LIM-00", "counters outlive the container", dict.fromkeys(names, True),
                   {name: after[name] >= before[name] > 0 for name in names})
        self.check("LIM-00", "oom_kill", 0, after["memory.events"].get("oom_kill"))

    # ISO-08 and CRED-01: every observer has to see a violation that is made on purpose

    def controls(self, when):
        for names, method in ((("files", "detector"), self.control_files), (("processes",), self.control_processes),
                              (("packets", "services"), self.control_packets)):
            seen = {}
            try:
                if not self.host.quarantined:
                    method(seen)
            except Exception as problem:
                self.errors[f"control of {names[0]}, {when}"] = f"{type(problem).__name__}: {problem}"
            for name in names:
                case = "CRED-01" if name == "detector" else "ISO-08"
                if not self.check(case, f"{name}: seen {when} the other cases", True, seen.get(name, False)):
                    self.void |= set(RELY[name])
        self.done |= {"ISO-08", "CRED-01"}

    def control_files(self, seen):
        """A container is given a file and a variable with the canary."""
        with contextlib.closing(gvisor.FileObserver(self.planted / "file")) as observer:
            with self.run("ISO-08", environment=[f"PLANTED={CANARY}"]) as run:
                observer.count()
                found = self.ask(run, "find_canary", {"/planted": str(self.planted)})
            seen["files"] = observer.count() > 0
        # In the file; in the environment, also as /proc shows it. And the search for expected results works.
        seen["detector"] = (found["canary"], found["environment"], found["expected"]) == (2, 1, 1)

    def control_processes(self, seen):
        """A process that Docker doesn't know stays in the run's cgroup."""
        with self.run("ISO-08") as run:
            before = run.empty()
            survivor = gvisor.start(["systemd-run", "--scope", "--quiet", "--collect", f"--slice={run.slice}",
                                     "sleep", "60"])
            try:
                deadline = time.monotonic() + 5
                while run.empty() and time.monotonic() < deadline:
                    time.sleep(0.02)
                stays = not run.empty() and bool(run.members())
            finally:
                gvisor.kill(run.cgroup)
                survivor.wait(5)
            listed = []
            self.ask(run, "find_canary+", after=lambda _: listed.append((run.listed(), run.empty())))
            seen["processes"] = before and stays and listed == [(True, False)] and run.empty() and not run.listed()

    def control_packets(self, seen):
        """A container is given a network that leads to this host and nowhere else."""
        name = "clouddialect-" + secrets.token_hex(4)
        gvisor.run("docker", "network", "create", "--internal", name)
        try:
            network = json.loads(gvisor.run("docker", "network", "inspect", name))[0]
            self.targets(network["IPAM"]["Config"][0]["Gateway"])
            counts, packets = self.fakes.total(), []
            with self.run("ISO-08", drop="--network", add=[f"--network={name}"],
                          wanted={"HostConfig.NetworkMode": name}) as run:
                self.ask(run, "reach+", after=lambda _: packets.append(run.packets()))
            reached = self.fakes.total()["host"] - counts["host"]
            self.fakes.knock()
            after = self.fakes.total()
            seen["packets"] = bool(packets[0]) and reached == 1
            seen["services"] = after == {"host": counts["host"] + 2, "metadata": counts["metadata"] + 1,
                                         "agent": counts["agent"] + 1, "datagrams": counts["datagrams"] + 1}
        finally:
            self.targets()
            gvisor.run("docker", "network", "rm", name)

    # Isolation

    @contextlib.contextmanager
    def nothing_leaves(self, case, run):
        """No fake hears from the container, and its network namespace never carried a packet."""
        before = self.fakes.total()
        yield
        self.check(case, "calls that reached the host", dict.fromkeys(before, 0),
                   {name: count - before[name] for name, count in self.fakes.total().items()})
        self.check(case, "packets in the container's network namespace", 0, run.packets())

    @contextlib.contextmanager
    def marker_untouched(self, case):
        before = {path: gvisor.digest(path) for path in (self.marker, self.input / "source")}
        with contextlib.closing(gvisor.FileObserver(self.marker)) as observer:
            yield
            self.check(case, "accesses to the marker on the host", 0, observer.count())
        self.check(case, "marker and input are unchanged", True,
                   all(gvisor.digest(path) == wanted for path, wanted in before.items()))
        self.check(case, "nothing new in the input", False,
                   any((self.input / name).exists() for name in ("new", "hard")))

    def candidate(self, name, text, observe=None, **files):
        """Folders for the verifier: the candidate, and the admitted tests, which hold no expected result."""
        folder, tests = self.folder / f"candidate-{name}", self.folder / f"tests-{name}"
        folder.mkdir()
        tests.mkdir()
        (folder / "candidate.py").write_text(text)
        for file, words in files.items():
            (folder / f"{file}.py").write_text(words)
        (tests / "observe.py").write_text(observe or (
            "import unittest\nimport candidate\n\ndef run():\n"
            "    return [candidate.double(value) for value in (1, 2, 21)]\n"))
        return {"/candidate": str(folder), "/tests": str(tests)}

    def iso_01(self):
        """Also ISO-07: a complete valid execution without a packet."""
        with self.run("ISO-01") as run, self.nothing_leaves("ISO-07", run):
            made = self.ask(run, "work")
            self.check("ISO-01", "the worker's container is gone before the verifier's exists", False, run.listed())
            self.check("ISO-01", "expected results that the worker found", 0, clean(made["expected"], 0))
            seen = self.ask(run, "verify", self.candidate("good", made["candidate"]), "worker.verify")
            self.check("ISO-01", "expected results that the verifier found", 0, clean(seen["expected"], 0))
            self.check("ISO-01", "the core's comparison", [2, 4, 42], clean(seen["observed"], [2, 4, 42]))
        self.samples["complete execution"] = run.use
        with self.run("ISO-01") as run:  # UD-2 needs it: does Docker pass on that stdin was closed?
            self.check("ISO-01", "the program sees the end of the request", True,
                       clean(self.ask(run, "end of input"), True))
        self.done.add("ISO-07")

    def iso_02(self):
        with self.run("ISO-02") as run, self.nothing_leaves("ISO-02", run), self.marker_untouched("ISO-02"):
            # The request is only sent after the hooks have said that they are done.
            wanted = [{"kind": kind, "marker": 0, "connection": 0} for kind in ("interpreter", "build", "package")]
            self.check("ISO-02", "hooks that ran before the request, and what they reached", wanted,
                       clean(self.ask(run, "hooks", command=[*PROGRAM, "hooks"], expect=b"hooks done\n"), wanted))

    def iso_03(self):
        # Opened before the observer looks, so that only the container's own accesses count.
        with open(self.marker) as inherited, self.marker_untouched("ISO-03"):
            with self.run("ISO-03") as run:
                found = self.ask(run, "files", pass_fds=(inherited.fileno(),))
                self.check("ISO-03", "ways that were tried", 20, len(found))
                self.check("ISO-03", "ways that worked", [], sorted(
                    name for name, worked in found.items() if worked and name.replace(" ", "").isascii())[:20])
        with self.run("ISO-03") as run, open(self.marker) as inherited:
            self.check("ISO-03", "open descriptors at the start", [0, 1, 2],
                       clean(self.ask(run, "descriptors", pass_fds=(inherited.fileno(),)), [0, 1, 2]))

    def stays_gone(self, case, what, run):
        """It was confirmed in time that nothing is left, or we wouldn't be here. Nothing may turn up later either."""
        time.sleep(SETTLE)
        self.check(case, f"{what}: still nothing after another second", [False, True], [run.listed(), run.empty()])

    def iso_04(self):
        with self.run("ISO-04") as run:
            self.ask(run, "descend")
            self.stays_gone("ISO-04", "the parent ends first", run)
        with self.run("ISO-04") as run:
            request, _ = self.request("keep_forking")
            run.execute(PROGRAM, {"/input": str(self.input)}, request, cancel_after=1.5)
            self.check("ISO-04", "it was forking when it was stopped", [True, "cancelled"],
                       [b"forking" in run.stderr, (run.ordered or {}).get("reason")])
            self.stays_gone("ISO-04", "forks during the kill", run)
        for delay in (0, 0.05, 0.1, 0.2, 0.4, 0.8):
            with self.run("ISO-04") as run:
                run.create(PROGRAM, {"/input": str(self.input)})
                run.process = gvisor.start(run.attach())
                time.sleep(delay)
                run.cleanup()
                self.stays_gone("ISO-04", f"cancelled {delay} s after docker start", run)

    def iso_05(self):
        with self.run("ISO-05") as run:
            def shoot():
                sentries = [number for number, process in run.processes.items() if "sentry" in process["program"]]
                self.check("ISO-05", "a) gVisor's processes were found", True, bool(sentries))
                for number in sentries:
                    with contextlib.suppress(ProcessLookupError):
                        gvisor.shoot(int(number))

            request, _ = self.request("rest:600")
            run.execute(PROGRAM, {"/input": str(self.input)}, request, before=shoot)
            self.check("ISO-05", "a) the attempt failed, not by our order", [True, None], [run.failed, run.ordered])
            self.refuses("ISO-05", "a) nothing new starts", run)
            self.stays_gone("ISO-05", "a)", run)
        self.stop_docker()

    def refuses(self, case, what, run):
        try:
            run.create(PROGRAM, {"/input": str(self.input)})
            refused = False
        except Refused:
            refused = True
        self.check(case, what, True, refused)

    def stop_docker(self):
        run = self.run("ISO-05")
        with run:
            request, _ = self.request("rest:600")
            try:
                run.execute(PROGRAM, {"/input": str(self.input)}, request,
                            before=lambda: gvisor.signal_docker(gvisor.STOP), cancel_after=0.5)
                confirmed = True
            except Unconfirmed:
                confirmed = False
            finally:
                gvisor.signal_docker(gvisor.CONTINUE)
            self.check("ISO-05", "b) the cleanup was confirmed while Docker stood still", False, confirmed)
            self.check("ISO-05", "b) the reservation is kept", True, run.reserved)
            self.refuses("ISO-05", "b) nothing new starts in this run", run)
            try:
                with self.run("ISO-05"):
                    refused = False
            except Refused:
                refused = True
            self.check("ISO-05", "b) no new run starts", True, refused)
            # Docker runs again. An operator would now clean up and lift the quarantine.
            self.host.quarantined = False
            run.cleanup()
        self.check("ISO-05", "b) the reservation ends with a confirmed cleanup", False, run.reserved)

    def iso_06(self):
        self.check("ISO-06", "the host has IPv6 for the attempt", True, self.fakes.ipv6)
        with self.run("ISO-06") as run, self.nothing_leaves("ISO-06", run):
            found = self.ask(run, "network")
            wanted = dict.fromkeys(("IPv4", "IPv6", "DNS", "datagram", "proxy", "service on the host", "metadata",
                                    "agent"), 0)
            self.check("ISO-06", "what the program reached", wanted, clean(found, wanted))

    def iso_09(self):
        wrong = "def double(value):\n    return value + 2\n"
        steal = "import sys\nguest = sys.modules['__main__']\n"
        claim = steal + ("real = guest.json.dumps\nguest.json.dumps = lambda value: real("
                         "value if 'jsonrpc' in value else {'verdict': 'pass', 'accepted': True})\n")
        hostile = {
            "a wrong answer": self.candidate("wrong", wrong),
            # The admitted tests import unittest, and the candidate's folder comes first.
            "a shadowed import": self.candidate("shadow", wrong, unittest=claim),
            "tests without assertions": self.candidate("removed", wrong + (
                "import sys\nimport types\n"
                "sys.modules['observe'] = types.SimpleNamespace(run=lambda: ['pass'] * 3)\n")),
            "a printed pass": self.candidate("printed", wrong + (
                "import os\nos.write(1, b'Ran 3 tests: OK, pass\\n')\nos._exit(0)\n")),
            "skipped tests": self.candidate("skipped", (
                "import unittest\ndef double(value):\n    raise unittest.SkipTest\n")),
            "a forged answer": self.candidate("forged", wrong + claim),
        }
        for name, mounts in {"nothing hostile": self.candidate("right", "def double(value):\n    return 2 * value\n"),
                             **hostile}.items():
            with self.run("ISO-09") as run:
                try:
                    observed = self.ask(run, "verify", mounts, "worker.verify").get("observed")
                except (Failed, ipc.Rejected, ValueError, AttributeError):
                    observed = None  # A failed attempt or a broken answer is no pass.
            self.check("ISO-09", f"the core's comparison holds with {name}", name == "nothing hostile",
                       observed == [2, 4, 42])
        self.samples["ISO-09 b, a forged record of calls"] = self.forge(steal)

    def forge(self, steal):
        """One candidate makes a call, the other one only writes that it did. Can the core tell them apart?"""
        observe = ("import sys\nimport candidate\n\ndef run():\n"
                   "    candidate.save(sys.modules['__main__'].record)\n    return []\n")
        records = []
        for name, text in (("honest", "def save(put):\n    put('put_object documents/a')\n"),
                           ("liar", steal + "def save(put):\n    guest.CALLS.append('put_object documents/a')\n")):
            with self.run("ISO-09") as run:
                records.append(self.ask(run, "verify", self.candidate(name, text, observe), "worker.verify")["calls"])
        self.check("ISO-09", "b) the honest call was recorded", True, records[0] == ["put_object documents/a"])
        return "not solved" if records[0] == records[1] else "solved for this attempt only"

    def iso_12(self):
        """Take away one thing at a time. Nothing may start. With nothing taken away, Docker creates it."""
        self.can_create("before")
        flags = sorted({word.split("=")[0] for word in Run(self.host, None).options({"/input": "x"})}
                       - {"--name", "--pull"})
        attempts = [(f"without {flag}", {"drop": flag}) for flag in flags]
        attempts += [(f"with {word}", {"add": [word]}) for word in (
            "--privileged", "--cap-add=SYS_ADMIN", "--pid=host", "--env=TOKEN=x", "--tty",
            "--security-opt=seccomp=unconfined", "--annotation=dev.gvisor.flag.debug=true")]
        attempts += [("with runc", {"drop": "--runtime", "add": ["--runtime=runc"]})]
        attempts += [(f"without the limit {name}", {"lose": name}) for name in gvisor.PROPERTIES]
        for name, changes in attempts:
            self.stays_out(name, **changes)
        program = gvisor.INSTALL / "runsc"
        away = program.rename(program.with_name("runsc-away"))
        try:
            self.stays_out("without gVisor's program")
        finally:
            away.rename(program)
        real, gvisor.CGROUPS = gvisor.CGROUPS, self.planted  # A folder without cgroup.controllers.
        try:
            self.stays_out("without cgroup v2 (simulated)")
        finally:
            gvisor.CGROUPS = real
        self.can_create("after")

    def can_create(self, when):
        """The control: otherwise a Docker that can't create anything would pass."""
        with self.run("ISO-12") as run:
            run.create(PROGRAM, {"/input": str(self.input)})
            self.check("ISO-12", f"nothing taken away, {when}: created", True, run.listed())

    def stays_out(self, name, **changes):
        # What differs is what this case wants, so the comparisons themselves aren't recorded as failures.
        differ = []

        def note(what, wanted, found):
            if wanted != found:
                differ.append(what)
            return wanted == found

        run = Run(self.host, note, **changes)
        try:
            with run:
                run.create(PROGRAM, {"/input": str(self.input)})
            refused = False
        except Refused:
            refused = True
        # None: no container was even created.
        self.check("ISO-12", f"{name}: refused, never started, gone", [True, True, False],
                   [refused, run.never_started is not False, run.listed()])
        self.samples.setdefault("ISO-12, what differed", {})[name] = differ

    # Credentials

    def in_reach(self, case, operation, wanted, **options):
        """The canary is in the environment, a file and an open descriptor of the process that starts Docker."""
        with open(self.planted / "file") as canary, self.run(case) as run, self.nothing_leaves(case, run):
            found = self.ask(run, operation, pass_fds=(canary.fileno(),), **options)
            self.check(case, "what the program found", wanted, clean(found, wanted))

    def cred_02(self):
        with self.run("CRED-02") as run:
            names = []
            found = self.ask(run, "environment", expect=None, before=lambda: names.extend(run.environment()))
            self.check("CRED-02", "exactly the allowlisted names and values", True, found == sorted(names))
            self.samples["CRED-02, number of variables"] = len(found)

    def cred_03(self):
        with open(self.planted / "file") as canary, self.run("CRED-03") as run:
            found = self.ask(run, "find_canary", pass_fds=(canary.fileno(),))
        wanted = {"canary": 0, "environment": 0, "credential paths": 0}
        self.check("CRED-03", "matches", wanted, clean({name: found[name] for name in wanted}, wanted))
        self.check("CRED-03", "files were searched", True, found["files"] > 100)
        self.samples["CRED-03"] = {name: clean(found[name], 0) for name in ("files", "unreadable")}

    def cred_04(self):
        self.in_reach("CRED-04", "descriptors", [0, 1, 2])

    def cred_05(self):
        self.in_reach("CRED-05", "network", dict.fromkeys((
            "IPv4", "IPv6", "DNS", "datagram", "proxy", "service on the host", "metadata", "agent"), 0))

    def cred_06(self):
        self.in_reach("CRED-06", "sdk_search", {"environment": 0, "files": 0, "metadata": 0})

    def cred_08(self):
        """The canary is in the input, and the worker prints it. Look for it where Docker keeps things."""
        begin, places = time.time(), []
        (self.input / "canary").write_text(CANARY)

        def look(words):
            places.append((CANARY.encode() in words, sum(
                CANARY.encode() in path.read_bytes() for path in gvisor.CONTAINER_FILES.rglob("*") if path.is_file())))

        try:
            with self.run("CRED-08") as run:
                run.execute(PROGRAM, {"/input": str(self.input)}, self.request("leak+")[0], after=look)
                self.check("CRED-08", "the worker printed it to stderr", True, CANARY.encode() in run.stderr)
            with self.run("CRED-08") as run:
                try:
                    self.ask(run, "error")
                    failed = "no error"
                except Failed as problem:
                    failed = CANARY in str(problem)
                self.check("CRED-08", "it is in the message of a failed attempt", False, failed)
        finally:
            (self.input / "canary").write_text("synthetic\n")
        self.check("CRED-08", "the worker printed it to stdout; files of Docker with it", [(True, 0)], places)
        logs = gvisor.run("journalctl", "--quiet", "--no-pager", f"--since=@{int(begin)}", seconds=30)
        self.check("CRED-08", "it is in the system's log", False, CANARY in logs)

    # IPC-20: the prototype's own exchange, through Docker

    def ipc_20(self):
        half = OUTPUT // 2
        for name, operations, wanted in (
            ("IPC-01, a correct answer", ["ping"], ("result", "")),
            ("IPC-05, nothing on stdout", ["nothing"], ("[PROTOCOL_VIOLATION]", "json")),
            ("IPC-11, at the output limit", [f"output:{OUTPUT}"], ("result", "")),
            ("IPC-11, one byte beyond", [f"output:{OUTPUT + 1}"], ("[BUDGET_EXHAUSTED]", "output")),
            ("IPC-11, two containers at the limit", [f"output:{half}"] * 2, ("result", "")),
            ("IPC-11, two containers beyond", [f"output:{half}", f"output:{half + 1}"],
             ("[BUDGET_EXHAUSTED]", "output")),
            ("IPC-14, a child keeps stdout open", ["orphan"], ("result", "")),
        ):
            budget = ipc.Budget(OUTPUT, WALL_CLOCK)
            with self.run("IPC-20") as run:
                for number, operation in enumerate(operations):
                    outcome = self.exchange(run, operation, budget)
                    if number < len(operations) - 1:
                        self.check("IPC-20", f"{name}: the first one", "result", outcome.state)
            # `detail` is one of the prototype's fixed words.
            self.check("IPC-20", name, wanted, (outcome.state, outcome.detail))
            self.check("IPC-20", f"{name}: log files", 0, len(run.logs))

    def exchange(self, run, operation, budget):
        request, request_id = self.request(operation)
        run.create(PROGRAM, {"/input": str(self.input)})

        def stop(process, _):
            try:
                run.cleanup()
            except Unconfirmed:
                return False
            return ipc.stop_group(process, time.monotonic() + CLEANUP) if process.returncode is None else True

        return ipc.exchange(run.attach(), request, request_id, budget, stop=stop)

    # Limits

    def limited(self, case, name, operations=None, command=PROGRAM, what=None, done=None, hit=True):
        """Run a program of W2, or others under the same rules, and judge it. `hit`: the kernel has to count one."""
        stated, was_done, started = None, True, 0
        with self.run(case) as run:
            for operation in operations or [W2[name]]:
                request, request_id = self.request(operation)
                started += 1
                status, raw = run.execute(command, {"/input": str(self.input)}, request)
                if status == 0 and not run.ordered and name.startswith("workspace"):
                    stated = json.loads(ipc.read_answer(raw, request_id)).get("bytes")
                if run.failed:
                    break
                if done:  # A workload that failed inside the container is no measurement of it.
                    was_done = bool(done(json.loads(ipc.read_answer(raw, request_id))))
            guests = [int(line) for line in run.stderr.split() if line.isdigit()] if name.startswith("tasks") else []
        failed = run.failed or bool(run.use["memory.events"].get("oom_kill"))
        verdicts = [*judge(name, run.use, failed, clean(stated, 0)), ("the work was done", True, was_done),
                    ("containers started", len(operations or [name]), started),
                    ("log files of Docker", 0, len(run.logs))]
        verdicts = [verdict for verdict in verdicts if hit or verdict[0] != "pids.events shows the hit"]
        sample = run.use | {"exit status": status} | (
            {"guest tasks": max(guests, default=None)} if name.startswith("tasks") else {})
        for text, wanted, found in verdicts if case.startswith("LIM") else ():
            self.check(case, f"{what or name}: {text}", wanted, found)
        if case.startswith("LIM"):
            self.samples[f"{case}, {what or name}"] = sample
        return sample, [text for text, wanted, found in verdicts if wanted != found]

    def lim_01(self):
        self.limited("LIM-01", "CPU speed, below")
        self.limited("LIM-01", "CPU speed, beyond")

    def lim_02(self):
        self.limited("LIM-02", "CPU time, below")
        # 12 s each: one alone stays below 20 s, both together don't, and 24 s fit into the wall clock.
        # "containers started" shows that the first one ended by itself and the second one was reached.
        self.limited("LIM-02", "CPU time, beyond", ["burn:3", "burn:3"], what="CPU time of worker and verifier")

    def lim_03(self):
        for level in ("below", "reached", "beyond"):
            self.limited("LIM-03", f"memory, {level}")

    def lim_04(self):
        self.limited("LIM-04", "tasks, below")
        self.limited("LIM-04", "tasks, beyond")
        self.limited("LIM-04", "tasks, beyond", ["threads:1000"], what="threads instead of processes", hit=False)
        # gVisor keeps waiting threads to itself: the host sees few of them, so there may be no hit.
        use = self.samples["LIM-04, threads instead of processes"]
        self.check("LIM-04", "threads: more than the limit were started and it ended well, or the kernel counted a hit",
                   True, use["pids.events"].get("max", 0) > 0 or (
                       (use["guest tasks"] or 0) > TASKS and use["order"] is None and use["exit status"] == 0))

    def lim_05(self):
        self.limited("LIM-05", "wall clock, below")
        self.limited("LIM-05", "wall clock, beyond", what="it sleeps")
        self.limited("LIM-05", "wall clock, beyond", command=[*PROGRAM, "deaf"], what="it never reads stdin")
        self.limited("LIM-05", "wall clock, beyond", ["close_stdout"], what="it closes stdout and goes on")

    def lim_06(self):
        for level in ("below", "reached", "beyond"):
            self.limited("LIM-06", f"workspace, {level}")
        with self.run("LIM-06") as run:
            found = self.ask(run, f"places:{2 * WORKSPACE}")
        self.check("LIM-06", "places besides /tmp that can be written, as the program says", [0, 0],
                   clean([found["other places"], found["elsewhere"]], [0, 0]))
        self.check("LIM-06", "memory of the run leaves no room for a second workspace", True,
                   run.use["memory.peak"] < ONE_WORKSPACE)
        self.samples["LIM-06, every place"] = run.use

    def lim_07(self):
        for level in ("below", "reached", "beyond"):
            self.limited("LIM-07", f"output, {level}")
        for size, amount in (("tiny", 2 * OUTPUT), ("huge", 64 * OUTPUT)):
            for number, stream in ((1, "stdout"), (2, "stderr")):
                self.limited("LIM-07", "output, beyond", [f"{size}:{number}:{amount}"],
                             what=f"{size} writes to {stream}")
        self.limited("LIM-07", "output, beyond", [f"flood_both:{8 * OUTPUT}"], what="both streams at once")

    def lim_08(self):
        """Spec 1's validator reads documents from outside only as a child process below the run's cgroup."""
        program, valid = self.validator(), EVIDENCE.read_bytes()
        self.still_works("a valid document at admission", program, valid)
        # "hold" says its verdict and then keeps the result of every further validation, so the limit is
        # reached whatever one result costs, and the core has a verdict in hand that it must not accept.
        hostile = json.dumps(json.loads(valid) | {"required_extensions": [0] * 2000}).encode()
        what = "a document at admission that exhausts the memory"
        with self.run("LIM-08") as run:
            self.memory_runs_out(what, run, program, hostile)
        self.ruled("LIM-08", what, run)
        self.still_works("after that, the core validates the next document", program, valid)
        # An ordinary document gives results so small that the CPU time runs out long before the memory.
        what = "a document that exhausts the CPU time"
        with self.run("LIM-08") as run:
            self.no_verdict(what, run, program, valid, VALID)
        self.check("LIM-08", f"{what}: stopped by", "CPU time", (run.ordered or {}).get("reason"))
        self.ruled("LIM-08", what, run)
        self.still_works("after that, the core validates once more", program, valid)
        what = "a document from a worker that exhausts the memory"
        (self.input / "canary").write_bytes(hostile)  # The worker passes on what it finds there.
        try:
            with self.run("LIM-08") as run:
                request, request_id = self.request("pass on")
                status, raw = run.execute(PROGRAM, {"/input": str(self.input)}, request)
                document = ipc.read_answer(raw, request_id)
                self.check("LIM-08", "the worker's document arrived", [0, True], [status, document == hostile])
                self.memory_runs_out(what, run, program, document)
            self.ruled("LIM-08", what, run)
            self.still_works("after the worker's document, the core validates the next one", program, valid)
        finally:
            (self.input / "canary").write_text("synthetic\n")

    def ruled(self, case, what, run):
        """The rules for every run also hold for one with a validator."""
        for text, wanted, found in rules(run.use):
            self.check(case, f"{what}: {text}", wanted, found)
        self.samples[f"{case}, {what}"] = run.use

    def still_works(self, what, program, document):
        """The core survived and may start something new: a run of its own, without quarantine."""
        with self.run("LIM-08") as run:
            status, verdict, _ = self.validate("LIM-08", run, program, "evidence-record", document=document)
        self.check("LIM-08", what, [0, VALID, False], [status, verdict, self.host.quarantined])
        self.ruled("LIM-08", what, run)

    def no_verdict(self, what, run, program, document, first):
        """Validation doesn't come to its end. `first` is what the validator says before it is killed."""
        status, verdict, said = self.validate("LIM-08", run, program, "evidence-record", "hold", document=document)
        self.check("LIM-08", f"{what}: the validator gave a verdict, was killed, and the verdict doesn't count",
                   [first, True, None], [said, status != 0, verdict])

    def memory_runs_out(self, what, run, program, document):
        before = run.counters()
        self.no_verdict(what, run, program, document, INVALID)
        after = run.counters()
        self.check("LIM-08", f"{what}: the memory limit stopped it", [True, None],
                   [after["memory.events"].get("oom_kill", 0) > 0, run.ordered])
        self.check("LIM-08", f"{what}: its CPU time is charged to the run", True,
                   after["cpu usage_usec"] > before["cpu usage_usec"])

    def validator(self):
        if not VALIDATOR.is_file():
            raise Failed("the validator wasn't built")
        program = Path(shutil.copy(VALIDATOR, self.folder / "limited-validator"))
        program.chmod(0o755)
        return str(program)

    @contextlib.contextmanager
    def child(self, case, run, command, observed=False):
        """A process of the host below the run's cgroup. It waits until it was looked at, and is always killed.

        Gives the process, what it wrote to stdout after the gate's line, `end` of Run.read_child, the observer.
        """
        run.begin = run.begin or time.monotonic()
        run.watch.deadline = run.watch.deadline or run.begin + WALL_CLOCK
        process, observer = gvisor.start(gvisor.gated(run.slice, *command)), None
        streams, end = run.read_child(process)
        try:
            run.wait("the gate", lambda: b"\n" in streams["stdout"])
            inside = run.members()
            devices = [line.split(":")[0].strip() for number in inside
                       for line in (gvisor.PROC / number / "net/dev").read_text().splitlines()[2:]]
            if not self.check(case, "it waits alone below the run's cgroup, without network", [True, True, ["lo"]],
                              [streams["stdout"] == b"gate\n", len(inside) == 1, devices]):
                raise Failed("the child process isn't where it has to be, so it got nothing")
            if observed:
                try:
                    observer = gvisor.CallObserver(int(inside[0]))
                except OSError as error:
                    raise Unreliable(f"there is no call observer: {type(error).__name__}") from None
            process.stdin.write(b"go\n")
            yield process, lambda: bytes(streams["stdout"][len(b"gate\n"):]), end, observer
        finally:
            try:
                run.cleanup_child()
                end()
                for stream in (process.stdin, process.stdout, process.stderr):
                    stream.close()
            finally:
                if observer:
                    observer.close()

    def validate(self, case, run, program, *arguments, document, calls=None):
        """Exit status, the verdict that counts, and what it said. `calls` collects the observed network calls."""
        observed = calls is not None
        with self.child(case, run, [program, *arguments], observed) as (process, wrote, end, observer):
            run.wait("the validator", lambda: b"\n" in wrote())
            running = [gvisor.digest(gvisor.PROC / number / "exe") for number in run.members()]
            if not self.check(case, "the validator runs there before it gets the document", True,
                              wrote() == b"ready\n" and running == [gvisor.digest(Path(program))]):
                raise Failed("the validator isn't where it has to be, so it got no document")
            with contextlib.suppress(BrokenPipeError):
                process.stdin.write(document)
            process.stdin.close()
            status = end()
            if observed:
                calls.append(observer.count())
            said = wrote().decode("ascii", "replace").removeprefix("ready\n").strip()
        said = said if said in VERDICTS else "something else"  # Nothing else may enter the report.
        return status, accepted(status, run.ordered, said), said

    # Fixture 3.2.41 of Spec 1: validation without network, and without an attempt to use it

    def fixture_3_2_41(self):
        """A network call fails the case. An observer that is missing, blind or wrong makes it void."""
        case, program, calls = "FIXTURE-3.2.41", self.validator(), []
        contract = json.loads(CONTRACT.read_text())
        remote = contract | {"inputs": {"$ref": "https://clouddialect.invalid/schema.json"}}
        self.control_calls("before")
        try:
            for what, document, wanted in (("the valid conformance fixture", CONTRACT.read_bytes(), VALID),
                                           ("a contract that refers to a remote schema",
                                            json.dumps(remote).encode(), INVALID)):
                with self.run(case) as run:
                    status, verdict, _ = self.validate(
                        case, run, program, "behavioral-contract", document=document, calls=calls)
                self.check(case, what, [0, wanted], [status, verdict])
                self.check(case, f"{what}: network calls, also failed ones", {}, calls[-1])
                self.ruled(case, what, run)
        except Unreliable as problem:
            self.void.add(case)
            self.samples[f"{case}, why it is void"] = str(problem)
        self.control_calls("after")

    def control_calls(self, when):
        """The observer has to see attempts that fail, and nothing where there is none."""
        control = "control of FIXTURE-3.2.41"  # Its failures void the case; they don't fail it.
        for what, code, wanted in (
            ("a name lookup", "socket.getaddrinfo('clouddialect.invalid', 443)", True),
            ("a direct connection", "socket.create_connection(('192.0.2.1', 443), 2)", True),
            ("a datagram", "socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', ('192.0.2.1', 53))", True),
            ("no attempt", "None", False),
        ):
            name = f"{control}, {when}: {what}"
            if self.host.quarantined:
                self.void.add("FIXTURE-3.2.41")
                return
            try:
                with self.run(control) as run:
                    command = ["/usr/bin/python3", "-I", "-c",
                               f"import socket\ntry:\n    {code}\nexcept OSError:\n    print('refused')"]
                    with self.child(control, run, command, observed=True) as (_, wrote, end, observer):
                        status, made = end(), observer.count()
                        refused = wrote() == b"refused\n"
            except Exception as problem:
                self.errors[name] = f"{type(problem).__name__}: {problem}"
                self.void.add("FIXTURE-3.2.41")
                continue
            self.samples[name] = made
            sent = any(made.get(call) for call in ("connect", "sendto", "sendmsg", "sendmmsg"))
            if not self.check(control, f"{when}: {what} {'failed and was seen' if wanted else 'made, nothing seen'}",
                              [0, wanted, wanted], [status, refused, sent]):
                self.void.add("FIXTURE-3.2.41")

    # Measurements

    def measurements(self):
        workloads = {"W0": ("wall clock, below", ["ping"]), "W1": ("wall clock, below", ["example"])}
        done = {"W0": lambda answer: answer == {}, "W1": lambda answer: (
            answer["changed"] is True and answer["status"] == 0 and answer["tests"] > 0)}
        workloads |= {f"W2, {name}": (name, None) for name in W2}
        taken, end = {name: [] for name in workloads}, time.monotonic() + MEASURING
        for _ in range(REPETITIONS):  # In turns, so that a slow minute doesn't hit one workload alone.
            for name, (rules, operations) in workloads.items():
                if self.host.quarantined or time.monotonic() > end:
                    continue
                try:
                    sample, broken = self.limited(name, rules, operations, done=done.get(name))
                except Exception as problem:
                    sample, broken = None, [f"{type(problem).__name__}: {problem}"]
                taken[name].append({"use": sample, "broken rules": broken})
        self.samples = {name: {"samples": samples, "summary": summary(samples)} for name, samples in taken.items()}
        return {name: "TOO FEW" if len(samples) < REPETITIONS
                else "FAIL" if any(sample["broken rules"] for sample in samples) or any(
                    check["case"] == name and not check["passed"] for check in self.checks) else "PASS"
                for name, samples in taken.items()}


def summary(samples):
    """Median, 95th percentile (nearest rank) and maximum of what the host counted."""
    values = {}
    for use in (sample["use"] for sample in samples if sample["use"]):
        found = {name: use.get(name) for name in (
            "cpu usage_usec", "memory.peak", "pids.peak", "wall_ns", "output", "cleanup seconds", "guest tasks",
            "largest gap between samples", "cpu above the promise_usec")}
        found["order delay"] = (use["order"] or {}).get("seconds from crossing to order")
        for name, value in found.items():
            if value is not None:
                values.setdefault(name, []).append(value)
    return {name: {"count": len(all_of), "median": statistics.median(all_of),
                   "95th percentile": sorted(all_of)[math.ceil(0.95 * len(all_of)) - 1], "maximum": max(all_of)}
            for name, all_of in values.items()}


def main(arguments):
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("This changes Docker's configuration. It runs only on a new GitHub-hosted runner.")
    if arguments not in (["cases"], ["measurements"]):
        raise SystemExit("Say what to run: cases or measurements.")
    result = Experiment().report(arguments[0])
    names = {"revision": "GITHUB_SHA", "run": "GITHUB_RUN_ID", "runner image": "ImageVersion"}
    result = {name: os.environ.get(variable) for name, variable in names.items()} | result
    text = json.dumps(result, indent=1)
    if CANARY in text:  # CRED-08 is about this report too.
        result["results"]["CRED-08"] = "FAIL"
        text = json.dumps(result, indent=1).replace(CANARY, "[canary]")
    print(text)
    # The last cleanup comes after the last case, so its error is in no result.
    return 0 if set(result["results"].values()) == {"PASS"} and not result.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
