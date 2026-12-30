"""Tests for gvisor_experiment.py with a stand-in for Docker, systemd and the kernel's files.

They start no container. They show that the experiment notices a deviation, not that gVisor works or
that Docker words its answers like the stand-in.
"""

import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import gvisor_experiment as experiment

WORKFLOW = Path(__file__).resolve().parents[3] / ".github/workflows/gvisor-experiment.yml"
HOSTED = {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted", "GITHUB_SHA": "a" * 40}
KERNEL_MOUNTS = [
    {"destination": place, "type": kind, "options": []} for place, kind in experiment.KERNEL_MOUNTS.items()
]


class Host:
    """Answers like Docker 29 and systemd 255 on a host where everything works."""

    def __init__(self, root):
        self.root, self.calls, self.container, self.started, self.process = Path(root), [], None, False, None
        self.cgroups, self.proc, self.bundles, self.install = (
            self.root / name for name in ("cgroup", "proc", "bundles", "gvisor"))
        for folder in (self.cgroups, self.proc / "1/net", self.bundles, self.install / "gvisor-bin"):
            folder.mkdir(parents=True)
        (self.install / "runsc").write_text("runsc")
        (self.install / "gvisor-bin/gvisor_sentry").write_text("sentry")
        self.info = {
            "CgroupDriver": "systemd", "CgroupVersion": "2", "ServerVersion": "29",
            "Runtimes": {"runsc": {"path": str(self.install / "runsc"), "runtimeArgs": ["--platform=systrap"]}},
        }
        self.image = {"Id": "sha256:image", "RepoDigests": [experiment.IMAGE], "Config": {}}
        self.drop, self.extra = None, []  # A setting that gets lost on the way to Docker, or is added there.
        self.change_inspect = self.change_bundle = self.change_kernel = lambda value: None
        self.executable, self.interfaces, self.start_error = "sentry", "lo", ""
        self.kill_works = self.remove_works = self.slice_stops = True
        self.survivor, self.slow_remove = False, 0
        self.program, self.after_answer, self.after_kill = ["cat"], lambda: None, {}

    def run(self, *command, **_):
        self.calls.append(command)
        name = "_".join(command[:2]).replace("-", "_")
        return getattr(self, name)(*command[2:]) or ""

    def docker_info(self, *_):
        return json.dumps(self.info)

    def docker_image(self, *_):
        return json.dumps([self.image])

    def busctl_call(self, *words):
        self.slice = next(word for word in words if word.endswith(".slice"))
        self.cgroup = self.cgroups / "clouddialect.slice" / self.slice
        self.cgroup.mkdir(parents=True)
        given = dict(zip(words, words[2:]))  # name, type, value
        quota = int(given["CPUQuotaPerSecUSec"]) // 10
        self.limits = {
            "cpu.max": f"{quota} 100000", "memory.max": given["MemoryMax"],
            "memory.swap.max": given["MemorySwapMax"], "pids.max": given["TasksMax"],
        }
        self.change_kernel(self.limits)
        self.write(self.cgroup, self.limits | {
            "cgroup.events": "populated 0\nfrozen 0", "cgroup.procs": "", "cpu.stat": "usage_usec 0\nuser_usec 0",
            "memory.peak": "0", "memory.events": "oom 0\noom_kill 0", "pids.peak": "0", "pids.events": "max 0"})

    @staticmethod
    def write(folder, files):
        for name, value in files.items():
            (folder / name).write_text(value + "\n")

    def systemctl___version(self):
        return "systemd 255 (255.4)\n+PAM"

    def systemctl_show(self, *_):
        return f"/clouddialect.slice/{self.slice}"

    def systemctl_stop(self, *_):
        if self.slice_stops:
            subprocess.run(["rm", "-r", self.cgroups / "clouddialect.slice"], check=True)

    def docker_create(self, *words):
        words = self.extra + [word for word in words if word.split("=")[0] != self.drop]
        parser = argparse.ArgumentParser()
        for flag in ("name", "runtime", "pull", "network", "user", "ipc", "tmpfs", "cgroup-parent", "log-driver",
                     "mount", "pid"):
            parser.add_argument(f"--{flag}", default="")
        for flag in ("memory", "memory-swap", "pids-limit"):
            parser.add_argument(f"--{flag}", type=int, default=0)
        for flag in ("no-healthcheck", "read-only", "interactive", "tty", "privileged"):
            parser.add_argument(f"--{flag}", action="store_true")
        for flag in ("cap-drop", "cap-add", "security-opt", "env"):
            parser.add_argument(f"--{flag}", action="append")
        parser.add_argument("image")
        parser.add_argument("command", nargs="*")
        given = self.given = parser.parse_args(words)
        mount = dict(part.partition("=")[::2] for part in given.mount.split(",")) if given.mount else None
        self.container = {
            "Id": "c" * 64, "Image": self.image["Id"], "State": {"Running": False, "Error": ""},
            "Config": {
                "User": given.user, "Env": [experiment.PATH] + (given.env or []), "Cmd": given.command,
                "Entrypoint": None, "OpenStdin": given.interactive, "Tty": given.tty, "Volumes": None,
                "Healthcheck": {"Test": ["NONE"]} if given.no_healthcheck else None,
            },
            "HostConfig": {
                "Runtime": given.runtime or "runc", "NetworkMode": given.network or "bridge",
                "ReadonlyRootfs": given.read_only, "Privileged": given.privileged, "CapDrop": given.cap_drop,
                "CapAdd": given.cap_add, "SecurityOpt": given.security_opt, "IpcMode": given.ipc or "private",
                "PidMode": given.pid, "UTSMode": "", "UsernsMode": "", "CgroupnsMode": "private",
                "CgroupParent": given.cgroup_parent, "Memory": given.memory, "MemorySwap": given.memory_swap,
                "PidsLimit": given.pids_limit or None, "LogConfig": {"Type": given.log_driver or "json-file"},
                "Tmpfs": dict([given.tmpfs.split(":")]) if given.tmpfs else None, "Devices": [], "Binds": None,
                "RestartPolicy": {"Name": "no"},
            },
            "Mounts": [{"Type": "bind", "Source": mount["src"], "Destination": mount["dst"],
                        "RW": "readonly" not in mount}] if mount else [],
        }
        self.change_inspect(self.container)
        return "c" * 64

    def docker_inspect(self, *_):
        return json.dumps([self.container])

    def start(self, _name):
        self.started = True
        self.process = subprocess.Popen(self.program, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        if self.start_error:
            self.container["State"]["Error"] = self.start_error
            return self.process
        self.container["State"]["Running"] = True
        scope = self.cgroup / f"docker-{'c' * 64}.scope"
        scope.mkdir()
        self.write(scope, self.limits | {"cpu.max": "max 100000", "cgroup.procs": "77"})
        self.write(self.cgroup, {
            "cgroup.events": "populated 1\nfrozen 0", "cpu.stat": "usage_usec 500\nuser_usec 1",
            "memory.peak": "4096", "pids.peak": "9"})
        (self.proc / "77/net").mkdir(parents=True)
        self.write(self.proc / "77", {"cmdline": "gvisor_sentry\0boot"})
        (self.proc / "77/exe").write_text(self.executable)
        (self.proc / "77/net/dev").write_text(f"Inter-| Receive\n face |bytes\n {self.interfaces}: 0 0\n")
        bundle = self.bundles / ("c" * 64)
        bundle.mkdir()
        source = self.container["Mounts"][0]["Source"]
        spec = {
            "process": {"args": ["cat"], "user": {"uid": 65532, "gid": 65532}, "noNewPrivileges": True,
                        "env": [experiment.PATH, "HOSTNAME=x", "HOME=/"], "capabilities": {"bounding": []}},
            "root": {"readonly": True}, "annotations": {},
            "mounts": KERNEL_MOUNTS + [
                {"destination": "/tmp", "type": "tmpfs", "options": ["noexec", "nosuid", "nodev", "size=67108864"]},
                {"destination": "/input", "type": "bind", "source": source, "options": ["rbind", "ro"]},
                {"destination": "/etc/hosts", "type": "bind", "source": "/x", "options": ["rbind", "ro"]}],
            "linux": {"cgroupsPath": f"{self.slice}:docker:{'c' * 64}",
                      "namespaces": [{"type": kind} for kind in sorted(experiment.NAMESPACES)]},
        }
        self.change_bundle(spec)
        (bundle / "config.json").write_text(json.dumps(spec))
        return self.process

    def kill(self, cgroup):
        if self.kill_works:
            for file in cgroup.rglob("cgroup.procs"):
                file.write_text("")
            self.write(cgroup, {"cgroup.events": "populated 0\nfrozen 0"} | self.after_kill)
            if self.process:
                self.process.kill()

    def docker_rm(self, *_):
        time.sleep(self.slow_remove)
        if self.remove_works:
            self.container = None
            if self.started and not self.survivor:
                self.write(self.cgroup, {"cgroup.events": "populated 0\nfrozen 0"})

    def docker_ps(self, *_):
        return "c" * 64 if self.container else ""


class Cases(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.count = 0
        self.fresh()

    def fresh(self):
        self.count += 1
        self.host = Host(self.root / str(self.count))
        return self.host

    def report(self):
        host = self.host
        with contextlib.ExitStack() as stack:
            for name, value in {
                "prepare": lambda: None, "run": host.run, "start": host.start, "kill": host.kill,
                "CGROUPS": host.cgroups, "PROC": host.proc, "BUNDLES": [host.bundles], "INSTALL": host.install,
                "CLEANUP": 0.3, "WALL_CLOCK": 2,
            }.items():
                stack.enter_context(mock.patch.object(experiment, name, value))
            answer = experiment.Experiment.answer
            stack.enter_context(mock.patch.object(
                experiment.Experiment, "answer", lambda this: (answer(this), host.after_answer())[0]))
            result = experiment.Experiment().report()
        if host.process:
            host.process.kill()
            host.process.wait()
            host.process.stdin.close()
            host.process.stdout.close()
        json.dumps(result)
        return result

    def expect(self, iso, lim, started):
        result = self.report()
        failed = [check for check in result["checks"] if not check["passed"]]
        self.assertEqual(result["results"], {"ISO-00": iso, "LIM-00": lim}, (failed, result["error"]))
        self.assertEqual(self.host.started, started)
        return result

    def test_everything_as_wanted(self):
        result = self.expect("PASS", "PASS", True)
        self.assertIsNone(result["error"])
        self.assertIsNone(self.host.container)
        self.assertFalse((self.host.cgroups / "clouddialect.slice").exists())
        self.assertEqual(result["samples"]["after"]["pids.peak"], 9)
        self.assertEqual(result["gvisor"]["files"]["runsc"], hashlib.sha256(b"runsc").hexdigest())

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
            lambda: self.host.image.update(RepoDigests=["busybox@sha256:other"]),
            lambda: self.host.image["Config"].update(Volumes={"/data": {}}),
        ):
            with self.subTest(change=change.__code__.co_firstlineno):
                self.fresh()
                change()
                self.expect("FAIL", "NOT RUN", False)
                self.assertNotIn("busctl", [call[0] for call in self.host.calls])

    def test_nothing_starts_if_a_setting_gets_lost_or_added(self):
        self.report()
        words = next(call for call in self.host.calls if call[:2] == ("docker", "create"))
        flags = [word.split("=")[0] for word in words if word.startswith("--")]
        self.assertGreater(len(flags), 15)
        for flag in flags:
            if flag in ("--name", "--pull"):  # Neither is a property of the container.
                continue
            with self.subTest(lost=flag):
                self.fresh().drop = flag
                self.expect("FAIL", "NOT RUN", False)
                self.assertIsNone(self.host.container)
        for extra in ("--privileged", "--tty", "--cap-add=SYS_ADMIN", "--pid=host", "--env=TOKEN=x",
                      "--security-opt=seccomp=unconfined"):
            with self.subTest(added=extra):
                self.fresh().extra = [extra]
                self.expect("FAIL", "NOT RUN", False)

    def test_nothing_starts_with_another_image_or_mount(self):
        paths = [check["check"] for check in self.report()["checks"]
                 if re.match("Image$|Config[.]|HostConfig[.]", check["check"])]
        self.assertGreater(len(paths), 25)
        for path in paths:
            with self.subTest(path=path):
                def change(found, path=path):
                    *parents, name = path.split(".")
                    for parent in parents:
                        found = found[parent]
                    found[name] = "other"

                self.fresh().change_inspect = change
                self.expect("FAIL", "NOT RUN", False)
        for change in (
            lambda found: found["Mounts"][0].update(RW=True),
            lambda found: found["Mounts"].append(
                {"Type": "bind", "Source": "/run/docker.sock", "Destination": "/s", "RW": False}),
        ):
            with self.subTest(change=change.__code__.co_firstlineno):
                self.fresh().change_inspect = change
                self.expect("FAIL", "NOT RUN", False)

    def test_limits_are_read_from_the_kernel_before_the_start(self):
        for name in experiment.LIMITS:
            with self.subTest(name=name):
                self.fresh().change_kernel = lambda limits, name=name: limits.update({name: "max"})
                self.expect("NOT RUN", "FAIL", False)
                self.assertNotIn("create", [call[1] for call in self.host.calls])

    def test_the_bundle_is_compared(self):
        def mounts(*new):
            return lambda spec: spec["mounts"].extend(new)

        for change in (
            lambda spec: spec["process"].update(args=["sh"]),
            lambda spec: spec["process"]["user"].update(uid=0),
            lambda spec: spec["process"]["user"].update(gid=0),
            lambda spec: spec["mounts"].pop(-2),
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
            lambda spec: spec["mounts"][-3]["options"].remove("noexec"),
        ):
            with self.subTest(change=change.__code__.co_firstlineno):
                self.fresh().change_bundle = change
                self.expect("FAIL", "PASS", True)

    def test_processes_before_the_request_and_after_the_answer(self):
        def set_files(executable, interface, processes):
            folder, scope = self.host.proc / "77", self.host.cgroup / f"docker-{'c' * 64}.scope"
            (folder / "exe").write_text(executable)
            (folder / "net/dev").write_text(f"Inter-|\n face |\n {interface}: 0 0\n")
            (scope / "cgroup.procs").write_text(processes)

        good = ("sentry", "lo", "77")
        for bad in (("runc or anything else", "lo", "77"), ("sentry", "eth0", "77"), ("sentry", "lo", "")):
            for first, second in ((bad, good), (good, bad)):
                with self.subTest(first=first, second=second):
                    self.fresh().change_bundle = lambda _, first=first: set_files(*first)
                    self.host.after_answer = lambda second=second: set_files(*second)
                    self.expect("FAIL", "PASS", True)

    def test_program_that_cannot_be_read(self):
        self.host.change_bundle = lambda _: (
            self.host.cgroup / f"docker-{'c' * 64}.scope/cgroup.procs").write_text("77\n78\n")
        self.expect("FAIL", "PASS", True)

    def test_no_answer(self):
        self.host.program = ["sh", "-c", "read request"]
        self.expect("FAIL", "PASS", True)

    def test_start_fails(self):
        self.host.start_error = "cannot join cgroup"
        result = self.expect("FAIL", "FAIL", True)
        self.assertIn("cannot join cgroup", result["error"])
        self.assertIsNone(self.host.container)

    def test_limits_and_counters_of_a_running_container(self):
        def kernel(**files):
            return lambda: self.host.write(self.host.cgroup, {
                name.replace("_", ".", 1): value for name, value in files.items()})

        self.host.after_answer = kernel(memory_max="max")
        self.expect("PASS", "FAIL", True)
        for lost in ({"cpu.stat": "usage_usec 0"}, {"memory.peak": "0"}, {"pids.peak": "0"},
                     {"memory.events": "oom_kill 1"}):
            with self.subTest(lost=lost):
                self.fresh().after_kill = lost
                self.expect("PASS", "FAIL", True)

    def test_kill_without_effect(self):
        self.host.kill_works = False
        self.expect("PASS", "FAIL", True)

    def test_cleanup_that_cannot_be_confirmed(self):
        self.host.remove_works = False
        self.assertIn("[CLEANUP_UNCONFIRMED]", self.expect("FAIL", "FAIL", True)["error"])
        self.fresh().kill_works, self.host.survivor = False, True
        self.assertIn("[CLEANUP_UNCONFIRMED]", self.expect("FAIL", "FAIL", True)["error"])
        self.fresh().slow_remove = 0.4  # It succeeds, but too late.
        self.assertIn("[CLEANUP_UNCONFIRMED]", str(self.expect("FAIL", "FAIL", True)["error"]))
        self.fresh().remove_works, self.host.drop = False, "--read-only"
        self.assertIn("[CLEANUP_UNCONFIRMED]", self.expect("FAIL", "FAIL", False)["error"])

    def test_slice_that_stays(self):
        self.host.slice_stops = False
        self.expect("PASS", "FAIL", True)

    def test_slice_that_never_appears(self):
        self.host.systemctl_show = lambda *_: ""
        self.expect("NOT RUN", "NOT RUN", False)
        self.assertIn("stop", [call[1] for call in self.host.calls])

    def test_container_outside_the_slice(self):
        self.host.change_bundle = lambda spec: (self.host.cgroup / f"docker-{'c' * 64}.scope").rename(
            self.host.cgroups / "elsewhere")
        self.expect("FAIL", "FAIL", True)

    def test_runs_only_on_a_new_hosted_runner(self):
        for name in ("GITHUB_ACTIONS", "RUNNER_ENVIRONMENT"):
            with self.subTest(missing=name), mock.patch.object(experiment, "prepare") as prepare:
                with mock.patch.dict(os.environ, HOSTED, clear=True):
                    del os.environ[name]
                    self.assertRaises(SystemExit, experiment.main)
                    prepare.assert_not_called()

    def test_report_is_printed_even_if_the_preparation_fails(self):
        output = io.StringIO()
        with mock.patch.dict(os.environ, HOSTED, clear=True), contextlib.redirect_stdout(output):
            with mock.patch.object(experiment, "prepare", side_effect=experiment.Failed("no archive")):
                self.assertEqual(experiment.main(), 1)
        result = json.loads(output.getvalue())
        self.assertEqual(result["results"], {"ISO-00": "NOT RUN", "LIM-00": "NOT RUN"})
        self.assertEqual((result["error"], result["revision"]), ("Failed: no archive", "a" * 40))

    def test_archive_with_another_digest_is_refused(self):
        with mock.patch.object(experiment.urllib.request, "urlopen", return_value=io.BytesIO(b"other")):
            with mock.patch.object(experiment, "INSTALL", self.root / "new"):
                with self.assertRaises(experiment.Failed):
                    experiment.prepare()
        self.assertFalse((self.root / "new").exists())

    def test_workflow_runs_only_by_hand_and_only_the_approved_revision_once(self):
        text = WORKFLOW.read_text()
        self.assertRegex(text, r"(?m)^on:\n  workflow_dispatch:\n    inputs:\n      revision:")
        self.assertRegex(text, r"(?m)^permissions: \{\}$")
        self.assertIn('test "$APPROVED" = "$GITHUB_SHA" && test "$GITHUB_RUN_ATTEMPT" = 1', text)
        self.assertIn("runs-on: ubuntu-24.04\n    timeout-minutes: 10\n", text)
        for word in ("secrets", "uses:", "push:", "pull_request", "schedule", "continue-on-error"):
            self.assertNotIn(word, text)
        self.assertEqual(re.findall(r"\$\{\{(.*?)\}\}", text), [" inputs.revision "])


if __name__ == "__main__":
    unittest.main()
