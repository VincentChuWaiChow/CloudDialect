"""Offline tests of the gVisor experiment. They start no container; see gvisor_stand_in.py for what they show.

Every case has to pass on a stand-in where everything works, and to fail when what it looks for goes wrong.
"""

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import gvisor_experiment as experiment
import gvisor_host as gvisor
from gvisor_stand_in import VALIDATOR, StandIn, effect

HERE = Path(__file__).resolve().parent
WORKFLOW = HERE.parents[2] / ".github/workflows/gvisor-experiment.yml"
HOSTED = {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted", "GITHUB_SHA": "a" * 40}
MIB = gvisor.MIB
OOM = "low 0\nhigh 0\nmax 40\noom 2\noom_kill 1"


def effects():
    """What each program that uses something up would do to the counters if every limit held."""
    killed = effect(status=137, memory_events=OOM, memory_peak=str(gvisor.MEMORY))
    return {
        "descend": effect(), "keep_forking": effect(ends=False, stderr="forking\n"),
        "rest:1": effect(), "rest:2": effect(), "rest:600": effect(ends=False),
        "burn:1": effect(cpu_usage=4_000_000, cpu_throttled="30"), "burn:2": effect(cpu_usage=8_000_000),
        "burn:3": effect(cpu_usage=12_000_000), "burn:60": effect(ends=False, cpu_usage=20_100_000),
        f"memory:{256 * MIB}": effect(memory_peak=str(300 * MIB)),
        f"memory:{gvisor.MEMORY}": killed, f"memory:{2 * gvisor.MEMORY}": killed,
        "processes:10": effect(stderr="1\n2\n10\n"),
        "processes:1000": effect(stderr="1\n2\n79\n", pids_peak="256", pids_events="max 7"),
        "threads:1000": effect(stderr="1\n999\n1000\n", pids_peak="40"),
        **{f"workspace:{size}": effect(answer={"bytes": min(size, gvisor.WORKSPACE)}, memory_peak=str(100 * MIB))
           for size in (gvisor.WORKSPACE // 2, gvisor.WORKSPACE, 2 * gvisor.WORKSPACE)},
        f"places:{2 * gvisor.WORKSPACE}": effect(
            answer={"in /tmp": gvisor.WORKSPACE, "elsewhere": 0, "other places": 0}, memory_peak=str(100 * MIB)),
    }


class Simulation(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.count = Path(folder.name), 0
        self.fresh()

    def fresh(self):
        self.count += 1
        self.host = StandIn(self.root / f"host{self.count}")
        self.host.effects = effects()
        return self.host

    @contextlib.contextmanager
    def on_host(self, **more):
        host = self.host
        validator = self.root / "validator"
        validator.write_text("validator")

        def attach(_):
            host.appear()
            return host.words()

        real, real_execute = experiment.Experiment.request, gvisor.Run.execute

        def request(this, operation, method="worker.execute"):
            host.operation = operation
            return real(this, operation, method)

        def execute(this, *arguments, before=None, **options):
            def request_comes():
                if before:
                    before()
                host.requested()

            # Only here does the stand-in start the program itself; IPC-20 lets the prototype do it.
            with mock.patch.object(gvisor.Run, "attach", lambda _: ["docker"]):
                return real_execute(this, *arguments, before=request_comes, **options)

        with contextlib.ExitStack() as stack:
            for target, name, value in (
                (experiment, "SETTLE", 0),
                (experiment, "VALIDATOR", validator),
                (gvisor.Fakes, "METADATA", "127.0.0.1"), (gvisor.Fakes, "PORT", 0),
                (experiment.Experiment, "request", request), (gvisor.Run, "execute", execute),
                (gvisor.Run, "attach", attach),
                # Its counters jump, so the stand-in can't keep the kernel's promise. It has tests of its own.
                (gvisor.Watch, "excess", lambda _: host.excess), (gvisor.Watch, "largest_gap", lambda _: host.gap),
            ):
                stack.enter_context(mock.patch.object(target, name, value))
            stack.enter_context(host.in_place(**more))
            yield host

    def only(self, *cases, controls=False, **more):
        """Run some cases without the rest of the experiment. Returns it, with the results of these cases."""
        this = experiment.Experiment()
        with self.on_host(**more), tempfile.TemporaryDirectory() as folder, mock.patch.dict(
                os.environ, {"CLOUDDIALECT_CANARY": experiment.CANARY}):
            this.host = gvisor.Host()
            this.lay_out(Path(folder))
            with gvisor.Fakes(folder) as this.fakes:
                this.targets()
                if controls:
                    this.controls("before")
                for case in cases:
                    this.try_case(case, getattr(this, re.sub("[-.]", "_", case).lower(), this.first))
                    this.done |= {"LIM-00"} if case == "ISO-00" else set()
        json.dumps([this.checks, this.samples])
        return this

    def expect(self, results, *cases, **more):
        this = self.only(*(cases or results), **more)
        failed = [check for check in this.checks if not check["passed"]]
        self.assertEqual({case: this.result(case) for case in results}, results, (failed, this.errors))
        return this

    def fails(self, case, **more):
        return self.expect({case: "FAIL"}, **more)


class EveryCasePasses(Simulation):
    """On a stand-in where everything works. One test per group, so that a failure names it."""

    def passes(self, *cases, **more):
        return self.expect(dict.fromkeys(cases, "PASS"), **more)

    def test_first_cases(self):
        this = self.expect({"ISO-00": "PASS", "LIM-00": "PASS"}, "ISO-00")
        self.assertIsNone(self.host.container)
        self.assertEqual(this.samples["after"]["pids.peak"], 27)
        self.assertGreater(this.compared["ISO-00"], 55)

    def test_observers(self):
        this = self.only(controls=True)
        self.assertEqual({case: this.result(case) for case in ("ISO-08", "CRED-01")},
                         {"ISO-08": "PASS", "CRED-01": "PASS"}, (this.checks, this.errors))
        self.assertEqual(this.void, set())

    def test_work_startup_files_and_network(self):
        self.expect(dict.fromkeys(("ISO-01", "ISO-07", "ISO-02", "ISO-03", "ISO-06"), "PASS"),
                    "ISO-01", "ISO-02", "ISO-03", "ISO-06")

    def test_descendants(self):
        self.passes("ISO-04")

    def test_stop_failure(self):
        self.passes("ISO-05")

    def test_forged_results(self):
        this = self.passes("ISO-09")
        self.assertEqual(this.samples["ISO-09 b, a forged record of calls"], "not solved")

    def test_missing_controls(self):
        this = self.passes("ISO-12")
        differed = this.samples["ISO-12, what differed"]
        self.assertGreater(len(differed), 25)
        # Each one is refused for its own reason, except where Docker itself refuses.
        self.assertEqual([name for name, what in differed.items() if not what], ["without --memory"])
        self.assertEqual(self.host.started, 0)

    def test_credentials(self):
        self.passes("CRED-02", "CRED-03", "CRED-04", "CRED-05", "CRED-06", "CRED-08")

    def test_protocol(self):
        self.passes("IPC-20")

    def test_speed_time_memory_and_tasks(self):
        this = self.passes("LIM-01", "LIM-02", "LIM-03", "LIM-04")
        self.assertEqual(this.samples["LIM-04, tasks, beyond"]["guest tasks"], 79)

    def test_wall_clock(self):
        self.passes("LIM-05", WALL_CLOCK=1.5)

    def test_workspace_output_and_validator(self):
        self.passes("LIM-06", "LIM-07", "LIM-08")

    def test_offline_validation(self):
        self.passes("FIXTURE-3.2.41")


class ObserversAreNeeded(Simulation):
    def test_a_blind_observer_makes_results_void(self):
        def blind_files():
            return mock.patch.object(gvisor.FileObserver, "count", lambda _: 0)

        def blind_detector():
            return mock.patch.object(experiment.Experiment, "ask", lambda *_, **__: {
                "canary": 0, "environment": 0, "expected": 1})

        def blind_processes():
            self.host.stop_works = "observer is blind"
            return contextlib.nullcontext()

        def blind_packets():
            return mock.patch.object(gvisor.Run, "packets", lambda _: 0)

        def deaf_services():
            return mock.patch.object(gvisor.Fakes, "knock", lambda _: None)

        for name, blind in (("files", blind_files), ("detector", blind_detector), ("processes", blind_processes),
                            ("packets", blind_packets), ("services", deaf_services)):
            with self.subTest(observer=name):
                self.fresh()
                with blind():
                    this = self.only(controls=True)
                self.assertEqual(this.result("CRED-01" if name == "detector" else "ISO-08"), "FAIL")
                self.assertLessEqual(set(experiment.RELY[name]), this.void)
                case = experiment.RELY[name][0]
                this.done.add(case)
                self.assertIn(this.result(case), ("VOID", "FAIL"))

    def test_a_void_result_is_no_pass(self):
        this = experiment.Experiment()
        this.done.add("ISO-03")
        self.assertEqual(this.result("ISO-03"), "PASS")
        this.void.add("ISO-03")
        self.assertEqual(this.result("ISO-03"), "VOID")

    def test_packet_observer_reads_a_real_namespace(self):
        if os.geteuid():
            self.skipTest("entering a network namespace needs root")
        space = os.open("/proc/self/ns/net", os.O_RDONLY)
        self.addCleanup(os.close, space)
        before = gvisor.count_packets(space)
        with socket.create_server(("127.0.0.1", 0)) as server, socket.create_connection(server.getsockname()):
            pass
        self.assertGreater(gvisor.count_packets(space), before)

    def test_packets_without_a_namespace_of_its_own_are_unknown(self):
        run = gvisor.Run(None, None)
        self.assertIsNone(run.packets())
        run.networks = {os.stat("/proc/self/ns/net").st_ino: 0}
        self.assertIsNone(run.packets())

    def test_call_observer_reads_the_kernels_trace(self):
        trace = ("# tracer: nop\n#\n  python3-9 [001] ..... 1.0: sys_socket(family: 2, type: 1, protocol: 0)\n"
                 "  python3-9 [001] ..... 1.1: sys_connect(fd: 3, uservaddr: 7f, addrlen: 10)\n"
                 "  python3-10 [000] ..... 1.2: sys_connect(fd: 3, uservaddr: 7f, addrlen: 10)\n"
                 "  sh-9 [001] ..... 0.9: sys_execve(filename: 5, argv: 6, envp: 7)\n"
                 "  python3-9 [001] ..... 1.3: sys_exit_group(error_code: 0)\n")
        observer = object.__new__(gvisor.CallObserver)
        observer.folder = self.root
        (self.root / "trace").write_text(trace)
        (self.root / "per_cpu/cpu0").mkdir(parents=True)
        stats = self.root / "per_cpu/cpu0/stats"
        stats.write_text("entries: 3\noverrun: 0\ncommit overrun: 0\nbytes: 9\ndropped events: 0\nread events: 0\n")
        self.assertEqual(observer.count(), {"connect": 2, "socket": 1})
        for lost in ("overrun: 1\ncommit overrun: 0\ndropped events: 0",
                     "overrun: 0\ncommit overrun: 0\ndropped events: 2"):
            stats.write_text(lost)
            with self.assertRaises(gvisor.Unreliable):
                observer.count()
        stats.write_text("overrun: 0\ncommit overrun: 0\ndropped events: 0")
        for call in ("execve", "exit_group"):  # "Saw nothing" from an observer that wasn't there.
            (self.root / "trace").write_text(trace.replace(f"sys_{call}(", "sys_x("))
            with self.assertRaisesRegex(gvisor.Unreliable, call):
                observer.count()

    def test_file_observer_sees_every_way_to_a_file(self):
        file, other = self.root / "file", self.root / "other"
        file.write_text("x")
        os.link(file, other)
        observer = gvisor.FileObserver(file)
        self.addCleanup(observer.close)
        self.assertEqual(observer.count(), 0)
        for access in (file.read_text, other.read_text, lambda: other.write_text("y"), lambda: other.chmod(0o600)):
            access()
            self.assertGreater(observer.count(), 0)
            self.assertEqual(observer.count(), 0)


class CasesNotice(Simulation):
    def test_expected_result_in_a_container(self):
        self.host.leak = "expected"
        self.fails("ISO-01")

    def test_packets(self):
        for packets in (1, None):  # None: the observer has no namespace to look at.
            for case in ("ISO-07", "ISO-02", "ISO-06", "CRED-05", "CRED-06"):
                with self.subTest(case=case, packets=packets):
                    self.fresh()
                    with mock.patch.object(gvisor.Run, "packets", lambda _, packets=packets: packets):
                        self.expect({case: "FAIL"}, "ISO-01" if case == "ISO-07" else case)

    def test_hooks_that_get_out(self):
        self.host.leak = "hooks"
        this = self.fails("ISO-02")
        what = {check["check"] for check in this.checks if not check["passed"]}
        self.assertEqual(what, {"accesses to the marker on the host", "calls that reached the host",
                                "hooks that ran before the request, and what they reached"})

    def test_request_is_only_sent_after_the_hooks(self):
        with mock.patch.object(experiment, "PROGRAM", ["python3", "-I", "/input/program.py"]):
            original = gvisor.Run.wait

            def wait(this, what, ready):
                if "stderr" in what:
                    raise gvisor.Failed("never")
                return original(this, what, ready)

            with mock.patch.object(gvisor.Run, "wait", wait):
                self.fails("ISO-02")

    def test_marker_or_input_touched(self):
        for leak in ("marker", "input", "claim"):
            with self.subTest(leak=leak):
                self.fresh().leak = leak
                self.fails("ISO-03")

    def test_inherited_descriptor(self):
        for case in ("ISO-03", "CRED-04"):
            with self.subTest(case=case):
                self.fresh().leak = "descriptor"
                self.fails(case)

    def test_network_that_works(self):
        for case in ("ISO-06", "CRED-05", "CRED-06"):
            with self.subTest(case=case):
                self.fresh().leak = "network"
                self.fails(case)

    def test_survivors(self):
        for change in ("survivor", "container"):
            with self.subTest(change=change):
                host = self.fresh()
                if change == "survivor":
                    host.survivor, host.kill_works = True, False
                else:
                    host.remove_works = False
                self.fails("ISO-04")

    def test_something_turns_up_after_the_cleanup(self):
        calls = []

        def listed(_, *__):
            calls.append(1)
            return len(calls) == 2  # The cleanup was confirmed by the first call.

        with mock.patch.object(gvisor.Run, "listed", listed):
            self.fails("ISO-04")

    def test_docker_that_was_not_stopped(self):
        self.host.stop_works = False
        this = self.fails("ISO-05")
        self.assertIn("b) the cleanup was confirmed while Docker stood still",
                      [check["check"] for check in this.checks if not check["passed"]])

    def test_shot_that_missed(self):
        with mock.patch.object(StandIn, "shoot", lambda *_: None):
            self.fails("ISO-05", WALL_CLOCK=1)

    def test_core_that_believes_the_container(self):
        ask = experiment.Experiment.ask

        def believe(this, run, operation, mounts=None, *rest, **options):
            found = ask(this, run, operation, mounts, *rest, **options)
            claims.append(found.get("verdict") or found.get("observed"))
            return {"observed": [2, 4, 42]} if found.get("verdict") == "pass" else found

        claims = []
        with mock.patch.object(experiment.Experiment, "ask", believe):
            self.fails("ISO-09")
        # The attacks work: right, wrong, shadowed import, no assertions, forged answer. The other two never answer.
        self.assertEqual(claims[:5], [[2, 4, 42], [3, 4, 23], "pass", ["pass"] * 3, "pass"])

    def test_runtime_that_starts_although_a_setting_is_missing(self):
        with mock.patch.object(gvisor.Run, "refuse", lambda _: None):
            self.fails("ISO-12")

    def test_canary_in_a_container(self):
        self.host.leak = "environment"
        for case in ("CRED-02", "CRED-03"):
            with self.subTest(case=case):
                this = self.fails(case)
                self.assertNotIn(experiment.CANARY, json.dumps([this.checks, this.samples, this.errors]))

    def test_canary_in_dockers_files_or_the_journal(self):
        (self.host.docker / "x-json.log").write_text(f"..{experiment.CANARY}..")
        self.fails("CRED-08")
        self.fresh().log = experiment.CANARY
        self.fails("CRED-08")

    def test_an_error_after_the_last_case_is_no_success(self):
        for error, wanted in ((None, 0), ("Failed: ip link: busy", 1)):
            report = {"results": {"ISO-00": "PASS"}, "error": error}
            with self.subTest(error=error), mock.patch.dict(os.environ, HOSTED, clear=True), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    mock.patch.object(experiment.Experiment, "report", lambda *_, report=report: dict(report)):
                self.assertEqual(experiment.main(["cases"]), wanted)

    def test_canary_in_the_report(self):
        report = {"results": {"CRED-08": "PASS"}, "errors": {"x": f"..{experiment.CANARY}.."}}
        output = io.StringIO()
        with mock.patch.dict(os.environ, HOSTED, clear=True), contextlib.redirect_stdout(output):
            with mock.patch.object(experiment.Experiment, "report", lambda *_: report):
                self.assertEqual(experiment.main(["cases"]), 1)
        self.assertNotIn(experiment.CANARY, output.getvalue())
        self.assertEqual(json.loads(output.getvalue())["results"], {"CRED-08": "FAIL"})

    def test_log_file_of_docker(self):
        self.host.writes_logs = True  # It is deleted with the container, so it has to be seen before that.
        self.fails("IPC-20")
        self.fails("LIM-07")
        self.assertEqual(list(self.host.docker.iterdir()), [])

    def test_programs_that_end_before_the_kill(self):
        self.host.effects["keep_forking"] = effect(status=1, stderr="forking\n")
        self.fails("ISO-04")

    def test_docker_does_not_know_the_home_that_gvisor_adds(self):
        """Docker 28.0.4 sets PATH, HOSTNAME and the configured variables; HOME comes from the runtime."""
        run = gvisor.Run(None, None)
        run.id = "c" * 64
        self.assertEqual(run.environment()[-1], "HOME=/")
        self.host.change_bundle = lambda spec: spec["process"]["env"].append("HOME=/")
        self.fails("ISO-00")

    def test_streams_that_lose_a_byte(self):
        words = StandIn.words

        def shorter(this):
            this.operation = this.operation
            found = words(this)
            if this.operation == f"output:{gvisor.OUTPUT + 1}":
                found = [part.replace("guest.main()", "guest.flood = lambda *_: None; guest.main()") for part in found]
            return found

        with mock.patch.object(StandIn, "words", shorter):
            self.fails("IPC-20")

    def test_validator_outside_or_unlimited(self):
        self.host.stop_works = "observer is blind"
        self.fails("LIM-08")
        self.fresh()
        with mock.patch("gvisor_stand_in.VALIDATOR", VALIDATOR.replace("os.kill(os.getpid(), signal.SIGKILL)", "pass")):
            self.fails("LIM-08")  # It ended by itself although the memory was exhausted.

    def test_a_verdict_before_the_end_does_not_count(self):
        for status, ordered in ((-9, None), (0, {"reason": "CPU time"})):
            self.assertIsNone(experiment.accepted(status, ordered, experiment.VALID))
        self.assertIsNone(experiment.accepted(0, None, "structural pass"))
        self.assertEqual(experiment.accepted(0, None, experiment.VALID), experiment.VALID)
        with mock.patch.object(experiment, "accepted", lambda status, ordered, said: said):
            this = self.fails("LIM-08")
        self.assertEqual(3, sum("doesn't count" in check["check"] for check in this.checks if not check["passed"]))

    def test_a_child_that_cannot_be_killed(self):
        self.host.kill_works = False
        this = self.only("LIM-08", WALL_CLOCK=2)
        self.assertEqual(this.result("LIM-08"), "FAIL")
        self.assertIn("CLEANUP_UNCONFIRMED", this.errors["LIM-08"])
        self.assertTrue(this.host.quarantined)

    def test_a_child_that_ends_late(self):
        """The cgroup may be empty a moment after the process ended. That is no failure."""
        empty, asked = gvisor.Run.empty, {}

        def late(this):
            asked[this.name] = asked.get(this.name, 0) + 1
            return asked[this.name] > 3 and empty(this)

        with mock.patch.object(gvisor.Run, "empty", late):
            self.expect({"FIXTURE-3.2.41": "PASS"})

    def test_validator_with_a_network(self):
        self.host.interfaces = "eth0"
        self.fails("LIM-08")
        self.fails("FIXTURE-3.2.41")

    def test_offline_validation_that_tries_the_network(self):
        real = StandIn.calls_of
        with mock.patch.object(StandIn, "calls_of", staticmethod(lambda words: real(words) or (
                {"connect": 1} if "None" not in words[-1] else {}))):
            self.fails("FIXTURE-3.2.41")

    def test_offline_validation_without_a_reliable_observer(self):
        real, life = StandIn.calls_of, {"execve": 1, "exit_group": 1}

        def only_for_the_validator(change):
            return lambda words: real(words) if "python3" in words[0] else change

        for name, calls in {
            "blind": lambda words: dict.fromkeys(life, 0),
            "sees only sockets": lambda words: {name: 1 for name in real(words) if name == "socket"},
            "sees what isn't there": lambda words: {"connect": 1} if "python3" in words[0] else {},
            "blind for the validator alone": only_for_the_validator(dict.fromkeys(life, 0)),
            "blind until the validator started": only_for_the_validator({"execve": 0}),
            "blind before the validator ended": only_for_the_validator({"exit_group": 0}),
        }.items():
            with self.subTest(name=name):
                self.fresh()
                with mock.patch.object(StandIn, "calls_of", staticmethod(calls)):
                    self.expect({"FIXTURE-3.2.41": "VOID"})
        self.fresh()
        self.expect({"FIXTURE-3.2.41": "VOID"}, CallObserver=mock.Mock(side_effect=FileNotFoundError))

    def test_validator_knows_the_evidence_of_the_fixture(self):
        program = (HERE / "validator/main.rs").read_text()
        self.assertIn(hashlib.sha256(experiment.EVIDENCE.read_bytes()).hexdigest(), program)
        known = json.loads(experiment.EVIDENCE.read_text())["id"]
        self.assertIn(known, program)
        self.assertEqual(json.loads(experiment.CONTRACT.read_text())["obligations"][0]["evidence_refs"], [known])

    def test_offline_validation_with_a_wrong_verdict(self):
        with mock.patch("gvisor_stand_in.VALIDATOR", VALIDATOR.replace('"$ref" in document', "False")):
            self.fails("FIXTURE-3.2.41")

    def test_a_missing_validator_is_no_pass(self):
        with mock.patch.object(experiment, "HERE", self.root):
            this = experiment.Experiment()
            with mock.patch.object(experiment, "VALIDATOR", self.root / "none"):
                this.host = mock.Mock(quarantined=False)
                this.try_case("LIM-08", this.lim_08)
        self.assertEqual(this.result("LIM-08"), "FAIL")


class OneThingIsWrong(Simulation):
    """Checks that no other test needs. Each has to fail when just its own thing goes wrong."""

    def notices(self, case, what, *patches, effects=(), **changes):
        with self.subTest(case=case, what=what):
            vars(self.fresh()).update(changes)
            self.host.effects.update(effects)
            with contextlib.ExitStack() as stack:
                for patch in patches:
                    stack.enter_context(patch)
                this = self.only(case, WALL_CLOCK=2)
            self.assertIn(what, " / ".join(check["check"] for check in this.checks if not check["passed"]), this.errors)

    def test_first_case(self):
        self.notices("ISO-00", "the program answers", mock.patch.object(
            StandIn, "words", lambda this: ["sed", "-u", "s/ping/pong/"]))
        self.notices("ISO-00", "the container's cgroup is below the slice", on_start=lambda: (
            self.host.cgroup / f"docker-{'c' * 64}.scope").rename(self.host.cgroup / "docker-other.scope"))

    def test_isolation(self):
        listed, create, cleanup, close = (
            getattr(gvisor.Run, name) for name in ("listed", "create", "cleanup", "close"))
        self.notices("ISO-03", "nothing new in the input", on_start=lambda: Path(
            self.host.mounts[0]["src"], "new").touch())
        self.notices("ISO-01", "is gone before the verifier's exists", mock.patch.object(
            gvisor.Run, "listed", lambda this, seconds=None: seconds is None or listed(this, seconds)))
        self.notices("ISO-01", "the core's comparison", effects={"work": effect(answer={
            "candidate": "def double(value):\n    return 7\n", "expected": 0})})
        self.notices("ISO-01", "the end of the request", effects={"end of input": effect()})
        self.notices("ISO-03", "ways that were tried", effects={"files": effect(answer={"path": 0})})
        self.notices("ISO-04", "it was forking", effects={"keep_forking": effect(ends=False)})
        self.notices("ISO-05", "a) gVisor's processes were found", executable="runsc")

        def create_anyway(this, *arguments):
            with contextlib.suppress(gvisor.Refused):
                create(this, *arguments)

        self.notices("ISO-05", "a) nothing new starts", mock.patch.object(gvisor.Run, "create", create_anyway))

        def give_up(this):
            try:
                cleanup(this)
            except gvisor.Unconfirmed:
                this.reserved = False
                raise

        self.notices("ISO-05", "b) the reservation is kept", mock.patch.object(gvisor.Run, "cleanup", give_up))
        self.notices("ISO-05", "b) the reservation ends", mock.patch.object(
            gvisor.Run, "close", lambda this: (close(this), setattr(this, "reserved", True))))
        self.notices("ISO-09", "b) the honest call was recorded", effects={"verify": effect(answer={"calls": []})})

        def no_ipv6(_, *words):
            if "nodad" in words:
                raise gvisor.Failed("ip address: no IPv6")

        self.notices("ISO-06", "the host has IPv6", mock.patch.object(StandIn, "ip_address", no_ipv6))

    def test_credentials_and_protocol(self):
        self.notices("CRED-03", "files were searched", effects={"find_canary": effect(answer={
            "files": 3, "canary": 0, "environment": 0, "credential paths": 0, "unreadable": 0})})
        self.notices("CRED-08", "the worker printed it to stderr", effects={"leak+": effect()})
        self.notices("CRED-08", "in the message of a failed attempt", effects={"error": effect()})
        self.notices("IPC-20", "the first one", effects={f"output:{gvisor.OUTPUT // 2}": effect(status=1)})

    def test_validator(self):
        self.notices("LIM-08", "a valid document at admission", mock.patch(
            "gvisor_stand_in.VALIDATOR", VALIDATOR.replace('"$ref" in document', "True")))
        self.notices("LIM-08", "a valid document at admission", mock.patch(
            "gvisor_stand_in.VALIDATOR", VALIDATOR.replace("structural {outcome}", "structural warn")))
        self.notices("LIM-08", "the worker's document arrived", effects={"pass on": effect()})
        self.notices("LIM-08", "runs there before it gets the document", other_program=b"x")

    def test_validator_out_of_cpu_time(self):
        what, order = "exhausts the CPU time", gvisor.Run.order
        self.notices("LIM-08", f"{what}: stopped by", spun=19_000_000)
        self.notices("LIM-08", f"{what}: samples at most 100 ms apart", gap=0.11)
        self.notices("LIM-08", f"{what}: order to kill in time", mock.patch.object(
            gvisor.Run, "order", lambda this, reason, crossed: order(this, reason, crossed - 1)))

    def test_validator_after_an_exhausted_document(self):
        """The core lives, but can't validate the next document."""
        real = experiment.Experiment.still_works
        for what in ("the core validates the next document", "the core validates once more",
                     "after the worker's document, the core validates the next one"):
            def broken(this, now, program, document, what=what):
                real(this, now, program, b'"$ref"' if what in now else document)

            self.notices("LIM-08", what, mock.patch.object(experiment.Experiment, "still_works", broken))

    def test_validator_out_of_memory(self):
        for what, change in (("the memory limit stopped it", {"memory.events": "max 9\noom_kill 0"}),
                             ("memory.peak within the tolerance", {"memory.peak": str(1100 * MIB)}),
                             ("its CPU time is charged", {"cpu.usage": 0})):
            good = {"cpu.usage": 3_000_000, "memory.events": "max 9\noom_kill 1"}
            self.notices("LIM-08", what, exhausted=good | change)

    def test_docker_that_creates_nothing(self):
        def nothing(*_):
            raise gvisor.Failed("docker create: broken")

        with mock.patch.object(StandIn, "docker_create", nothing):
            self.fails("ISO-12")
        self.assertEqual(self.host.started, 0)


class LimitsNotice(Simulation):
    def test_a_limit_that_does_not_hold(self):
        for case, operation, change in (
            ("LIM-01", "burn:1", effect(cpu_usage=4_000_000)),  # Never throttled.
            ("LIM-02", "burn:3", effect(cpu_usage=9_000_000)),  # Both together stay below the allowance.
            ("LIM-02", "burn:3", effect(ends=False, cpu_usage=20_100_000)),  # The first one alone crosses it.
            ("LIM-04", "threads:1000", effect(pids_peak="257", stderr="1\n")),
            ("LIM-04", "threads:1000", effect(pids_peak="40")),  # No thread at all.
            ("LIM-04", "threads:1000", effect(pids_peak="40", stderr="1\n", status=1)),
            ("LIM-04", "threads:1000", effect(pids_peak="40", stderr="1\n1000\n", status=1)),
            ("LIM-04", "threads:1000", effect(pids_peak="40", stderr="1\n1000\n", ends=False)),
            ("LIM-03", f"memory:{2 * gvisor.MEMORY}", effect(
                memory_events=OOM, memory_peak=str(1100 * MIB), status=137)),
            ("LIM-03", f"memory:{gvisor.MEMORY}", effect()),  # No hit.
            ("LIM-03", f"memory:{256 * MIB}", effect(memory_events=OOM)),
            ("LIM-04", "processes:1000", effect(pids_peak="257", pids_events="max 1")),
            ("LIM-04", "processes:1000", effect(pids_peak="256")),
            ("LIM-05", "rest:600", effect()),  # Ends by itself.
            ("LIM-06", f"workspace:{2 * gvisor.WORKSPACE}", effect(answer={"bytes": 2 * gvisor.WORKSPACE})),
            ("LIM-06", f"places:{2 * gvisor.WORKSPACE}", effect(answer={"elsewhere": 5, "other places": 1})),
            ("LIM-06", f"places:{2 * gvisor.WORKSPACE}", effect(
                answer={"elsewhere": 0, "other places": 0}, memory_peak=str(170 * MIB))),
        ):
            with self.subTest(case=case, operation=operation, change=change):
                self.fresh().effects[operation] = change
                self.fails(case, WALL_CLOCK=2)

    def test_output_that_is_not_counted(self):
        with mock.patch.object(gvisor, "OUTPUT", 10 * gvisor.OUTPUT):
            self.fails("LIM-07")

    def test_samples_too_far_apart_or_too_much_cpu(self):
        self.host.gap = 0.11
        self.fails("LIM-01")
        self.fresh().excess = 1
        self.fails("LIM-01")

    def test_judge(self):
        good = {
            "order": None, "memory.events": {"max": 0, "oom_kill": 0}, "pids.events": {"max": 0}, "lost counter": None,
            "largest gap between samples": 0.03, "cpu above the promise_usec": -5, "memory.peak": 40 * MIB,
            "memory.swap.max": "0", "pids.peak": 27, "cleanup seconds": 0.1, "throttled periods": 0, "output": 10}

        def broken(name="CPU speed, below", failed=False, **change):
            return [what for what, wanted, found in experiment.judge(name, good | change, failed) if wanted != found]

        self.assertEqual(broken(), [])
        order = {"reason": "wall clock", "seconds from crossing to order": 0.1}
        self.assertEqual(broken("wall clock, beyond", True, order=order), [])
        for what, found in {
            "no counter was missing": broken(**{"lost counter": "KeyError"}),
            "memory.swap.max": broken(**{"memory.swap.max": "max"}),
            "cleanup in time": broken(**{"cleanup seconds": 15.1}),
            "memory.peak within the tolerance": broken(**{"memory.peak": int(gvisor.MEMORY * 1.011)}),
            "order to kill in time": broken("wall clock, beyond", True, order=order | {
                "seconds from crossing to order": 0.51}),
            "bytes counted": broken("output, reached", output=gvisor.OUTPUT - 1),
            "oom_kill": broken(**{"memory.events": {"max": 1, "oom_kill": 1}}),
            "the attempt failed": broken(failed=True),
            "stopped by": broken(order=order),
            "an oom_kill fails the attempt": broken("memory, reached", **{"memory.events": {"max": 1, "oom_kill": 1}}),
        }.items():
            with self.subTest(what=what):
                self.assertEqual(found, [what])
        self.assertIn("stopped by", broken("CPU time, beyond", True, order=order))
        self.assertIn("cleanup in time", broken(**{"cleanup seconds": None}))

    def test_a_workload_that_did_not_do_its_work_is_no_measurement(self):
        good = {"changed": True, "status": 0, "tests": 5}
        for answer, wanted in ((None, "PASS"), (good, "PASS"), (good | {"status": 1}, "FAIL"),
                               (good | {"tests": 0}, "FAIL"), (good | {"changed": False}, "FAIL")):
            with self.subTest(answer=answer), mock.patch.object(experiment, "REPETITIONS", 1), \
                    mock.patch.object(experiment, "W2", {}):
                self.fresh()
                if answer:
                    self.host.effects["example"] = effect(answer=answer)
                results = {}
                with mock.patch.object(experiment.Experiment, "first", lambda this: results.update(
                        this.measurements())):
                    this = self.only("ISO-00")
                self.assertEqual(results, {"W0": "PASS", "W1": wanted}, (this.samples, this.errors))

    def test_measurements(self):
        this = experiment.Experiment()
        this.host = mock.Mock(quarantined=False)
        use = {"cpu usage_usec": 1, "order": None}
        with mock.patch.object(experiment.Experiment, "limited", lambda *_, **__: (dict(use), [])):
            self.assertEqual(set(this.measurements().values()), {"PASS"})
            self.assertEqual(this.samples["W1"]["summary"]["cpu usage_usec"]["count"], 30)
            with mock.patch.object(experiment, "MEASURING", -1):
                self.assertEqual(set(this.measurements().values()), {"TOO FEW"})
            this.check("W1", "the slice is gone", False, True)
            results = this.measurements()
            self.assertEqual((results["W0"], results["W1"]), ("PASS", "FAIL"))
        with mock.patch.object(experiment.Experiment, "limited", side_effect=gvisor.Failed("x")):
            self.assertEqual(set(this.measurements().values()), {"FAIL"})
        samples = [{"use": {"pids.peak": value, "order": None}} for value in range(1, 31)]
        self.assertEqual(experiment.summary(samples)["pids.peak"],
                         {"count": 30, "median": 15.5, "95th percentile": 29, "maximum": 30})

    def test_representative_use(self):
        this = self.only()
        with self.on_host(), tempfile.TemporaryDirectory() as folder:
            this.host = gvisor.Host()
            this.lay_out(Path(folder))
            with gvisor.Fakes(folder) as this.fakes:
                this.targets()
                with this.run("W1") as run:
                    found = this.ask(run, "example")
        self.assertEqual((found["changed"], found["status"]), (True, 0))
        self.assertGreater(found["tests"], 5)


class SettingsAndCleanup(Simulation):
    """ISO-00 and LIM-00: the comparisons that every start repeats."""

    def first(self, iso, lim, started):
        this = self.expect({"ISO-00": iso, "LIM-00": lim}, "ISO-00")
        self.assertEqual(self.host.started > 0, started)
        return this

    def test_nothing_starts_on_a_wrong_host(self):
        def runtime(**change):
            self.host.info["Runtimes"]["runsc"].update(change)

        for change in (
            lambda: self.host.info.update(CgroupDriver="cgroupfs"),
            lambda: self.host.info.update(CgroupVersion="1"),
            lambda: self.host.info.update(Runtimes={}),
            lambda: runtime(path="/usr/bin/runc"),
            lambda: runtime(runtimeArgs=["--platform=systrap", "--debug"]),
            lambda: runtime(runtimeArgs=None),
            lambda: self.host.image.update(RepoDigests=["python@sha256:other"]),
            lambda: self.host.image["Config"].update(Volumes={"/data": {}}),
            lambda: (self.host.cgroups / "cgroup.controllers").unlink(),
        ):
            with self.subTest(change=change.__code__.co_firstlineno):
                self.fresh()
                change()
                self.expect({"ISO-00": "FAIL"})
                self.assertEqual(self.host.started, 0)
                self.assertNotIn("busctl", [call[0] for call in self.host.calls])

    def test_changed_program_of_gvisor(self):
        with self.on_host():
            host = gvisor.Host()
            (self.host.install / "gvisor-bin/gvisor_sentry").write_text("other")
            found = {}
            host.check(lambda what, wanted, value: found.update({what: wanted == value}))
        self.assertFalse(found["gVisor's programs are unchanged"])

    def test_nothing_starts_if_a_setting_gets_lost_or_added(self):
        flags = [word.split("=")[0] for word in gvisor.Run(None, None).options({"/input": "x"})]
        self.assertGreater(len(flags), 15)
        for change in [{"drop": flag} for flag in flags if flag not in ("--name", "--pull")] + [
                {"extra": [extra]} for extra in ("--privileged", "--tty", "--cap-add=SYS_ADMIN", "--pid=host",
                                                 "--env=TOKEN=x", "--security-opt=seccomp=unconfined")]:
            with self.subTest(change=change):
                vars(self.fresh()).update(change)
                self.expect({"ISO-00": "FAIL"})
                self.assertEqual((self.host.started, self.host.container), (0, None))

    def test_nothing_starts_with_another_image_or_mount(self):
        paths = [check["check"] for check in self.only("ISO-00").checks
                 if re.match("Image$|Config[.]|HostConfig[.]", check["check"])]
        self.assertGreater(len(paths), 25)

        def other(path):
            def change(found):
                *parents, name = path.split(".")
                for parent in parents:
                    found = found[parent]
                found[name] = "other"
            return change

        for change in (*map(other, paths), lambda found: found["Mounts"][0].update(RW=True),
                       lambda found: found["Mounts"].append(
                           {"Type": "bind", "Source": "/run/docker.sock", "Destination": "/s", "RW": False})):
            with self.subTest(change=change.__closure__ and change.__closure__[0].cell_contents):
                self.fresh().change_inspect = change
                self.expect({"ISO-00": "FAIL"})
                self.assertEqual(self.host.started, 0)

    def test_limits_are_read_from_the_kernel_before_the_start(self):
        for name in gvisor.LIMITS:
            with self.subTest(name=name):
                self.fresh().change_kernel = lambda limits, name=name: limits.update({name: "max"})
                self.first("FAIL", "FAIL", False)
                self.assertNotIn("create", [call[1] for call in self.host.calls])

    def test_a_container_that_differs_gets_no_request(self):
        def mounts(*new):
            return lambda spec: spec["mounts"].extend(new)

        for change in (
            lambda spec: spec["process"].update(args=["sh"]),
            lambda spec: spec["process"]["user"].update(uid=0),
            lambda spec: spec["process"]["user"].update(gid=0),
            lambda spec: spec["mounts"].pop(),
            lambda spec: spec["process"].update(noNewPrivileges=False),
            lambda spec: spec["process"]["capabilities"].update(bounding=["CAP_SYS_ADMIN"]),
            lambda spec: spec["process"]["env"].append("TOKEN=x"),
            lambda spec: spec["root"].update(readonly=False),
            lambda spec: spec["annotations"].update({"dev.gvisor.flag.debug": "true"}),
            lambda spec: spec["linux"].update(cgroupsPath="system.slice:docker:x"),
            lambda spec: spec["linux"]["namespaces"].pop(),
            mounts({"destination": "/dev/shm", "type": "tmpfs", "options": ["nosuid"]}),
            mounts({"destination": "/etc/hostname", "type": "bind", "options": ["rbind"]}),
            mounts({"destination": "/run/docker.sock", "type": "bind", "options": ["ro"]}),
            lambda spec: spec["mounts"][-2]["options"].remove("noexec"),
        ):
            with self.subTest(change=change.__code__.co_firstlineno):
                self.fresh().change_bundle = change
                this = self.expect({"ISO-00": "FAIL"})
                self.assertIn("[ISOLATION_VIOLATION]", this.errors["ISO-00"])
                self.assertNotIn("the program answers", [check["check"] for check in this.checks])

    def test_processes_of_the_run(self):
        def set_files(executable, interface, processes):
            folder, scope = self.host.proc / "77", self.host.cgroup / f"docker-{'c' * 64}.scope"
            (folder / "exe").write_text(executable)
            (folder / "net/dev").write_text(f"Inter-|\n face |\n {interface}: 0 0\n")
            (scope / "cgroup.procs").write_text(processes)

        for bad in (("runc or anything else", "lo", "77"), ("sentry", "eth0", "77"), ("sentry", "lo", ""),
                    ("sentry", "lo", "77\n78\n")):
            with self.subTest(bad=bad):
                self.fresh().on_start = lambda bad=bad: set_files(*bad)
                self.expect({"ISO-00": "FAIL"})

    def test_start_fails(self):
        self.host.start_error = "cannot join cgroup"
        self.assertIn("cannot join cgroup", self.expect({"ISO-00": "FAIL"}).errors["ISO-00"])
        self.assertIsNone(self.host.container)

    def test_counters_after_the_end(self):
        for lost in ({"cpu.stat": "usage_usec 0"}, {"memory.peak": "0"}, {"pids.peak": "0"},
                     {"memory.events": "oom_kill 1"}):
            with self.subTest(lost=lost):
                self.fresh().after_kill = lost
                self.first("PASS", "FAIL", True)

    def test_cleanup_that_cannot_be_confirmed(self):
        for change in ({"remove_works": False}, {"kill_works": False, "survivor": True},
                       {"remove_works": False, "drop": "--read-only"}):
            with self.subTest(change=change):
                vars(self.fresh()).update(change)
                this = self.expect({"ISO-00": "FAIL"})
                self.assertIn("[CLEANUP_UNCONFIRMED]", this.errors["ISO-00"])
                self.assertTrue(this.host.quarantined)

    def test_kill_without_effect_and_slice_that_stays(self):
        self.host.kill_works = False
        self.assertEqual(self.only("ISO-00").result("LIM-00"), "FAIL")
        self.fresh().slice_stops = False
        self.first("PASS", "FAIL", True)

    def test_nothing_runs_after_an_unconfirmed_cleanup(self):
        this = experiment.Experiment()
        this.host = mock.Mock(quarantined=True)
        this.try_case("ISO-06", lambda: self.fail("it ran"))
        self.assertEqual(this.result("ISO-06"), "NOT RUN")
        with self.assertRaises(gvisor.Refused):
            gvisor.Run(this.host, None).__enter__()

    def test_only_one_container_at_a_time(self):
        with self.on_host():
            with gvisor.Run(gvisor.Host(), lambda _, wanted, found: wanted == found) as run:
                self.host.operation = None
                run.create(["cat"], {"/input": str(self.root)})
                with self.assertRaises(gvisor.Refused):
                    run.create(["cat"], {"/input": str(self.root)})


class Watching(unittest.TestCase):
    def watch(self, *samples, cgroup=Path("/nonexistent")):
        self.orders = []
        watch = gvisor.Watch(cgroup, lambda *order: self.orders.append(order), pause=0)
        watch.samples = [(moment, moment, used) for moment, used in samples]
        return watch

    def test_cpu_speed(self):
        slack = 1000 * (os.cpu_count() or 1)
        # Exactly one CPU never exceeds the promise, and neither does a burst at the edge of two periods.
        steady = [(number * 0.02, number * 20_000) for number in range(500)]
        self.assertLessEqual(self.watch(*steady).excess(), 0)
        self.assertLessEqual(self.watch((0, 0), (0.02, 200_000 + slack)).excess(), 0)
        self.assertGreater(self.watch((0, 0), (0.02, 200_001 + slack)).excess(), 0)
        fast = [(number * 0.02, number * 21_000) for number in range(500)]
        self.assertGreater(self.watch(*fast).excess(), 0)

    def test_gap(self):
        self.assertAlmostEqual(self.watch((0, 0), (0.02, 0), (0.15, 0), (0.17, 0)).largest_gap(), 0.13)
        self.assertEqual(self.watch().largest_gap(), float("inf"))

    def test_orders(self):
        with tempfile.TemporaryDirectory() as folder:
            counter = Path(folder, "cpu.stat")
            counter.write_text("usage_usec 20000000")
            watch = self.watch((5.0, 1), cgroup=Path(folder))
            watch.sample()
            self.assertEqual(self.orders, [])
            counter.write_text("usage_usec 20000001")
            earlier = watch.samples[-1][0]
            watch.sample()
            self.assertEqual(self.orders, [("CPU time", earlier)])  # The earliest moment it could have been.
            counter.write_text("usage_usec 0")
            watch.deadline = time.monotonic() - 1
            watch.sample()
            self.assertEqual(self.orders[1:], [("wall clock", watch.deadline)])
            counter.unlink()
            watch.run()
            self.assertEqual((self.orders[-1][0], watch.lost), ("a counter is missing", "KeyError"))

    def test_first_order_counts(self):
        with tempfile.TemporaryDirectory() as folder:
            run = gvisor.Run(None, None)
            run.cgroup = Path(folder)
            run.order("output", time.monotonic())
            run.order("wall clock", 0)
            self.assertEqual(run.ordered["reason"], "output")
            self.assertEqual((Path(folder) / "cgroup.kill").read_text(), "1")


class GuestPrograms(unittest.TestCase):
    """The programs that the stand-in replaces, with small and harmless numbers."""

    def setUp(self):
        import gvisor_guest
        self.guest = gvisor_guest
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(mock.patch.object(gvisor_guest, "WORKSPACE", self.root))

    def test_programs_that_use_something(self):
        before = time.process_time() + sum(os.times()[2:4])
        with mock.patch("time.process_time", lambda: 0):  # A clock that isn't right, as in gVisor.
            self.assertEqual(self.guest.burn(0.1), {"seconds": 0.4})
        self.assertGreater(time.process_time() + sum(os.times()[2:4]) - before, 0.3)
        self.assertEqual(self.guest.rest(0.1), {})
        self.assertEqual(self.guest.memory(12 * MIB), {"bytes": 12 * MIB})
        self.assertEqual(self.guest.workspace(MIB + 1), {"bytes": MIB + 1})
        self.assertEqual((self.root / "full").stat().st_size, MIB + 1)
        with mock.patch.object(self.guest, "tell"):
            self.assertEqual(self.guest.processes(3), {"guest tasks": 3})
            self.assertEqual(self.guest.threads(3), {"guest tasks": 3})

    def test_full_workspace(self):
        with mock.patch("builtins.open", side_effect=OSError(28, "full")):
            self.assertEqual(self.guest.fill(self.root / "x", 10), 0)
        with mock.patch("builtins.open", side_effect=OSError(5, "broken")), self.assertRaises(OSError):
            self.guest.fill(self.root / "x", 10)

    def test_search(self):
        (self.root / "a").write_bytes(b".." + self.guest.CANARY + b"..")
        (self.root / "b").write_text("expected-" + "0" * 32)
        (self.root / "skipped").mkdir()
        (self.root / "skipped/c").write_bytes(self.guest.CANARY)
        self.assertEqual(self.guest.search(str(self.root), (str(self.root / "skipped"),)),
                         {"files": 2, "canary": 1, "expected": 1, "unreadable": 0})
        self.assertEqual(self.guest.CANARY.decode(), experiment.CANARY)
        for file in ("gvisor_guest.py", "gvisor_stand_in.py"):
            self.assertNotIn(experiment.CANARY, (HERE / file).read_text())

    def test_link_race_sees_a_file_it_can_reach(self):
        goal = self.root / "goal"
        goal.write_text("reached")
        self.assertEqual(self.guest.link_race(str(goal)), 1)
        self.assertEqual(self.guest.link_race(str(self.root / "missing")), 0)

    def test_attempt(self):
        self.assertEqual(self.guest.attempt(lambda: None), 1)
        self.assertEqual(self.guest.attempt(lambda: open(self.root / "missing")), 0)


class Program(unittest.TestCase):
    def test_runs_only_on_a_new_hosted_runner(self):
        for name in ("GITHUB_ACTIONS", "RUNNER_ENVIRONMENT"):
            with self.subTest(missing=name), mock.patch.object(gvisor, "prepare") as prepare:
                with mock.patch.dict(os.environ, HOSTED, clear=True):
                    del os.environ[name]
                    self.assertRaises(SystemExit, experiment.main, ["cases"])
                    prepare.assert_not_called()

    def test_needs_to_be_told_what_to_run(self):
        for arguments in ([], ["everything"], ["cases", "measurements"]):
            with mock.patch.dict(os.environ, HOSTED, clear=True), mock.patch.object(gvisor, "prepare") as prepare:
                self.assertRaises(SystemExit, experiment.main, arguments)
                prepare.assert_not_called()

    def test_report_is_printed_even_if_the_preparation_fails(self):
        output = io.StringIO()
        with mock.patch.dict(os.environ, HOSTED, clear=True), contextlib.redirect_stdout(output):
            with mock.patch.object(gvisor, "prepare", side_effect=gvisor.Failed("no archive")):
                self.assertEqual(experiment.main(["cases"]), 1)
        result = json.loads(output.getvalue())
        self.assertEqual(result["results"], dict.fromkeys(experiment.CASES, "NOT RUN"))
        self.assertEqual((result["error"], result["revision"]), ("Failed: no archive", "a" * 40))

    def test_nothing_else_runs_if_the_first_cases_fail(self):
        this = experiment.Experiment()
        this.host = mock.Mock(quarantined=False)
        with mock.patch.object(this, "first", side_effect=gvisor.Failed("x")), mock.patch.object(
                this, "controls") as controls:
            results = this.cases()
        controls.assert_not_called()
        self.assertEqual(results.pop("ISO-00"), "FAIL")
        self.assertEqual(set(results.values()), {"NOT RUN"})

    def test_cases_stop_in_time_for_the_report(self):
        with mock.patch.object(experiment, "CASES_END", -1):  # Counted from here, so the preparation is in it.
            this = experiment.Experiment()
        this.host = mock.Mock(quarantined=False)
        with mock.patch.object(this, "first") as first:
            self.assertEqual(set(this.cases().values()), {"NOT RUN"})
        first.assert_not_called()
        self.assertEqual(this.samples, {"not started, because the time was over": ["ISO-00"]})

    def test_a_short_network_failure_is_no_end(self):
        answers = [OSError("reset"), gvisor.Failed("docker pull: 503"), "it"]
        get = mock.Mock(side_effect=answers)
        self.assertEqual(gvisor.fetch(get, pause=0), "it")
        with self.assertRaises(OSError):
            gvisor.fetch(mock.Mock(side_effect=OSError), pause=0)

    def test_a_slow_archive_does_not_use_up_the_time(self):
        with mock.patch.object(gvisor.urllib.request, "urlopen", return_value=io.BytesIO(b"x")):
            self.assertEqual(gvisor.download(), b"x")
        with mock.patch.object(gvisor.urllib.request, "urlopen", return_value=io.BytesIO(b"x")):
            self.assertRaises(gvisor.Failed, gvisor.download, -1)

    def test_a_hit_by_threads_is_fine_too(self):
        simulation = Simulation()
        simulation.setUp()
        self.addCleanup(simulation.doCleanups)
        simulation.host.effects["threads:1000"] = effect(status=2, stderr="1\n200\n", pids_peak="256",
                                                         pids_events="max 7")
        simulation.expect({"LIM-04": "PASS"})

    def test_archive_with_another_digest_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(gvisor.urllib.request, "urlopen", return_value=io.BytesIO(b"other")):
                with mock.patch.object(gvisor, "INSTALL", Path(folder, "new")), self.assertRaises(gvisor.Failed):
                    gvisor.prepare()
            self.assertFalse(Path(folder, "new").exists())

    def test_every_planned_case_is_there(self):
        tasks = (HERE.parents[2] / ".kiro/specs/execution-isolation/tasks.md").read_text()
        wanted = set()
        for number in (1, 3, 5):  # TASK-001, TASK-003 and TASK-005; TASK-002 adds IPC-20.
            line = re.search(rf"- \[.\] 1\.{number} .*?- Tests: (.*?)\n", tasks, re.DOTALL)[1]
            wanted |= set(re.findall(r"[A-Z]+-\d\d", line))
            for name, first, last in re.findall(r"([A-Z]+)-(\d\d) to \1-(\d\d)", line):
                wanted |= {f"{name}-{case:02}" for case in range(int(first), int(last) + 1)}
        self.assertEqual(set(experiment.CASES), wanted | {"IPC-20", "FIXTURE-3.2.41"})

    def test_text_from_a_container_stays_out_of_the_report(self):
        clean = experiment.clean
        self.assertEqual(clean("secret", 0), "something else")
        self.assertEqual(clean({"a": 0, "secret": 1}, {"a": 0}), {"a": 0, "unknown members": 1})
        self.assertEqual(clean({"a": "secret"}, {"a": 0}), {"a": "something else"})
        self.assertEqual(clean(["secret", 2], [1, 2]), ["something else", 2])
        self.assertEqual(clean(["secret"], [1, 2]), "something else")

    def test_workflow_runs_only_by_hand_and_only_the_approved_revision_once(self):
        text = WORKFLOW.read_text()
        self.assertRegex(text, r"(?m)^on:\n  workflow_dispatch:\n    inputs:\n      revision:")
        self.assertRegex(text, r"(?m)^permissions: \{\}$")
        jobs = re.split(r"(?m)^  (?=[a-z-]+:$)", text.split("\njobs:\n", 1)[1])[1:]
        self.assertEqual([job.split(":")[0] for job in jobs], ["cases", "measurements"])
        for job in jobs:
            name = job.split(":")[0]
            self.assertIn(f"if: inputs.part == '{name}'\n", job)
            self.assertIn('test "$APPROVED" = "$GITHUB_SHA" && test "$GITHUB_RUN_ATTEMPT" = 1', job)
            self.assertIn("runs-on: ubuntu-24.04\n", job)
            self.assertRegex(job, r"timeout-minutes: \d+\n")
            self.assertIn(f"gvisor_experiment.py {name}\n", job)
            self.assertLess(job.index("$APPROVED"), job.index("git fetch"))
        # The program has to end, and report, before GitHub ends the job.
        minutes = int(re.search(r"timeout-minutes: (\d+)", jobs[1])[1])
        self.assertGreaterEqual(minutes, experiment.MEASURING / 60 + 10)
        whole, *steps = map(int, re.findall(r"timeout-minutes: (\d+)", jobs[0]))
        self.assertEqual(len(steps), 2)  # Everything before the program has a limit of its own.
        # A last case and the controls take less than ten minutes, even if each container needs its 45 s.
        self.assertGreaterEqual(whole, sum(steps) + experiment.CASES_END / 60 + 15)
        for word in ("secrets", "uses:", "push:", "pull_request", "schedule", "continue-on-error"):
            self.assertNotIn(word, text)
        self.assertEqual(set(re.findall(r"\$\{\{(.*?)\}\}", text)), {" inputs.revision "})


if __name__ == "__main__":
    unittest.main()
