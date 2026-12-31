"""A stand-in for Docker, systemd and the kernel's files, for the offline tests of the gVisor experiment.

It starts no container. The harmless programs of gvisor_guest.py run as ordinary processes, with every
attempt to get out replaced by a refusal; the programs that use up something only leave the counters
that they would cause. So the tests show that the experiment notices a deviation. They don't show that
gVisor works, or that Docker and the kernel behave like this.
"""

import argparse
import contextlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

import gvisor_host as gvisor

HERE = Path(__file__).resolve().parent
KERNEL_MOUNTS = [
    {"destination": place, "type": kind, "options": []} for place, kind in gvisor.KERNEL_MOUNTS.items()
]
# argv: a JSON object with the places, what is leaky, and the arguments of the program.
GUEST = """
import json, os, sys, time
given = json.loads(sys.argv[1])
sys.path.insert(0, given["code"])
import gvisor_guest as guest
from pathlib import Path
Path(given["group"]).write_text(str(os.getpid()))  # This process leads a group, and that is "the container".
guest.INPUT, guest.WORKSPACE = Path(given["mounts"]["/input"]), Path(given["workspace"])
sys.modules["__main__"] = guest
sys.argv = ["program.py", *given["arguments"]]
search = guest.search
def limited_search():
    found = {"files": 1000, "canary": 0, "expected": 0, "unreadable": 0}
    for place in given["mounts"].values():
        for name, count in search(place, ()).items():
            found[name] += count
    if given["leak"] == "expected":
        found["expected"] += 1
    return found
guest.search = limited_search
if given["leak"] not in ("network", "hooks"):
    guest.attempt = lambda action: 0
    guest.link_race = lambda goal: 0
    guest.os.path.exists = lambda path: False
if given["leak"] == "claim":  # A program that says it got out, although no observer saw anything.
    guest.attempt = lambda action: 1
if given["leak"] == "marker":
    Path(guest.targets()["marker"]).read_bytes()
if given["reach"]:
    guest.connect = lambda address, word, real=guest.connect: real(["127.0.0.1", address[1]], word)
    guest.attempt = lambda action: action() is None and 1
guest.CREDENTIAL_PATHS = ()
if given["leak"] == "input":
    (guest.INPUT / "source").write_text("changed")
verify = guest.verify
def verify_here(size):
    sys.path[:0] = [given["mounts"]["/candidate"], given["mounts"]["/tests"]]
    return verify(size)
guest.verify = guest.PLAIN["verify"] = verify_here
effect = given["effect"]
if effect is not None:  # Nothing is used up here. The stand-in writes the counters.
    request = guest.read_request()
    os.write(2, effect["stderr"].encode())
    if effect["ends"]:
        time.sleep(0.05)
        if effect["status"] == 0:
            guest.answer(request, effect["answer"])
        os._exit(effect["status"])
    time.sleep(600)
sys.dont_write_bytecode = True
guest.main()
"""
GATE = """
import sys
print("gate", flush=True)
sys.stdin.buffer.raw.read(3)
"""
VALIDATOR = GATE + """
import os, signal
print("ready", flush=True)
document = sys.stdin.read()
outcome = "fail" if "$ref" in document or len(document) > 1000 else "pass"
print(f"structural {outcome}, semantic {outcome}", flush=True)
if "hold" in sys.argv and len(document) < 1000:  # Its results are small, so it only uses CPU time.
    open(os.environ["SPINNING"], "w").close()
    signal.pause()
if "hold" in sys.argv:
    os.kill(os.getpid(), signal.SIGKILL)
"""
CONTROL = GATE + """
if "None" not in sys.argv[-1]:
    print("refused")
"""


def effect(ends=True, status=0, stderr="", answer=None, **counters):
    return {"ends": ends, "status": status, "stderr": stderr, "answer": answer or {}, "counters": counters}


network_calls = gvisor.CallObserver.network  # The class itself is replaced below.


class Traced:
    def __init__(self, host):
        self.count, self.close = lambda: network_calls(host.traced), lambda: None


class StandIn:
    """Answers like Docker 28.0.4 and systemd 255 in the first run (2026-12-31), where everything worked."""

    def __init__(self, root):
        self.root, self.calls, self.container, self.started, self.process = Path(root), [], None, 0, None
        self.cgroups, self.proc, self.bundles, self.install, self.docker, self.workspace = (
            self.root / name for name in ("cgroup", "proc", "bundles", "gvisor", "docker", "workspace"))
        for folder in (self.cgroups, self.proc / "77/ns", self.proc / "77/net", self.bundles,
                       self.install / "gvisor-bin", self.docker, self.workspace):
            folder.mkdir(parents=True)
        (self.cgroups / "cgroup.controllers").write_text("cpu memory pids")
        (self.install / "runsc").write_text("runsc")
        (self.install / "gvisor-bin/gvisor_sentry").write_text("sentry")
        (self.proc / "77/ns/net").write_text("")
        self.info = {
            "CgroupDriver": "systemd", "CgroupVersion": "2", "ServerVersion": "28.0.4",
            "Runtimes": {"runsc": {"path": str(self.install / "runsc"), "runtimeArgs": ["--platform=systrap"]}},
        }
        self.image = {"Id": "sha256:image", "RepoDigests": [gvisor.IMAGE], "Config": {}}
        self.drop, self.extra = None, []  # A setting that gets lost on the way to Docker, or is added there.
        self.change_inspect = self.change_bundle = self.change_kernel = lambda value: None
        self.executable, self.interfaces, self.start_error = "sentry", "lo", ""
        self.kill_works = self.remove_works = self.slice_stops = self.stop_works = True
        self.writes_logs = False  # Docker keeps a log although it was asked not to.
        self.survivor = self.frozen = self.accepts_all = False
        self.packets, self.log, self.leak, self.after_kill, self.on_start = 0, "", None, {}, lambda: None
        self.effects, self.usage, self.network, self.scopes = {}, 0, None, []
        self.cgroup = self.slice = None
        self.exhausted = {"cpu.usage": 3_000_000, "memory.events": "max 9\noom_kill 1"}
        self.spun, self.used = 20_100_000, threading.Event()
        self.used.set()
        self.traced, self.life, self.other_program = {}, {"execve": 1, "exit_group": 1}, b""
        self.excess, self.gap = 0, 0.02  # What the watch says about CPU speed and its samples.

    @contextlib.contextmanager
    def in_place(self, **more):
        values = {
            "prepare": lambda: None, "run": self.run, "start": self.start, "kill": self.kill, "shoot": self.shoot,
            "signal_docker": self.signal_docker, "CGROUPS": self.cgroups, "PROC": self.proc,
            "BUNDLES": [self.bundles], "INSTALL": self.install, "CONTAINER_FILES": self.docker,
            "CLEANUP": 1, "WALL_CLOCK": 5,
            "CallObserver": lambda _: Traced(self),
            "count_packets": lambda _: 5 if self.network and self.given.network == self.network else self.packets,
        } | more
        before = {name: getattr(gvisor, name) for name in values}
        for name, value in values.items():
            setattr(gvisor, name, value)
        try:
            yield self
        finally:
            for name, value in before.items():
                setattr(gvisor, name, value)
            self.end()
            self.close_streams()

    @staticmethod
    def calls_of(words):
        """What the kernel would have seen."""
        return {"connect": 1, "socket": 1} if "python3" in words[0] and "None" not in words[-1] else {}

    def close_streams(self):
        for process in (self.process, *self.scopes):
            if process:
                process.wait()
                for stream in (process.stdin, process.stdout, process.stderr):
                    stream.close()
        self.process, self.scopes = None, []

    def run(self, *command, **_):
        self.calls.append(command)
        if self.frozen and command[0] == "docker":
            time.sleep(0.05)
            raise gvisor.Failed("docker: no answer")
        name = "_".join(command[:2]).replace("-", "_")
        return getattr(self, name)(*command[2:]) or ""

    # systemd, ip, the journal

    def busctl_call(self, *words):
        self.slice = next(word for word in words if word.endswith(".slice"))
        self.cgroup = self.cgroups / "clouddialect.slice" / self.slice
        self.cgroup.mkdir(parents=True)
        given = dict(zip(words, words[2:]))  # name, type, value
        quota = given.get("CPUQuotaPerSecUSec")
        self.limits = {
            "cpu.max": f"{int(quota) // 10} 100000" if quota else "max 100000",
            "memory.max": given.get("MemoryMax", "max"), "memory.swap.max": given.get("MemorySwapMax", "max"),
            "pids.max": given.get("TasksMax", "max"),
        }
        self.change_kernel(self.limits)
        self.usage = 0
        self.write(self.cgroup, self.limits | {
            "cgroup.events": "populated 0\nfrozen 0", "cgroup.procs": "", "cpu.stat": "usage_usec 0\nnr_throttled 0",
            "memory.peak": "0", "memory.events": "low 0\nhigh 0\nmax 0\noom 0\noom_kill 0\noom_group_kill 0",
            "pids.peak": "0", "pids.events": "max 0"})

    @staticmethod
    def write(folder, files):
        for name, value in files.items():
            # Replaced in one step, as nobody ever sees half of a kernel file.
            (folder / "next").write_text(value + "\n")
            (folder / "next").rename(folder / name)

    def systemctl___version(self):
        return "systemd 255 (255.4)\n+PAM"

    def systemctl_show(self, *_):
        return f"/clouddialect.slice/{self.slice}"

    def systemctl_stop(self, *_):
        if self.slice_stops:
            subprocess.run(["rm", "-rf", self.cgroups / "clouddialect.slice"], check=True)

    def ip_link(self, *_):
        return ""

    ip_address = ip_link

    def journalctl___quiet(self, *_):
        return self.log

    # Docker

    def docker_info(self, *_):
        return json.dumps(self.info)

    def docker_image(self, *_):
        return json.dumps([self.image])

    def docker_network(self, action, *words):
        if action == "create":
            self.network = words[-1]
        elif action == "rm":
            self.network = None
        return json.dumps([{"IPAM": {"Config": [{"Gateway": "127.0.0.1"}]}}])

    def docker_create(self, *words):
        words = self.extra + [word for word in words if word.split("=")[0] != self.drop]
        parser = argparse.ArgumentParser(exit_on_error=False)
        for flag in ("name", "runtime", "pull", "network", "user", "ipc", "tmpfs", "cgroup-parent", "log-driver",
                     "pid"):
            parser.add_argument(f"--{flag}", default="")
        for flag in ("memory", "memory-swap", "pids-limit"):
            parser.add_argument(f"--{flag}", type=int, default=0)
        for flag in ("no-healthcheck", "read-only", "interactive", "tty", "privileged"):
            parser.add_argument(f"--{flag}", action="store_true")
        for flag in ("cap-drop", "cap-add", "security-opt", "env", "mount", "annotation"):
            parser.add_argument(f"--{flag}", action="append")
        parser.add_argument("image")
        parser.add_argument("command", nargs=argparse.REMAINDER)
        given = self.given = parser.parse_args(words)
        if given.memory_swap and not given.memory:
            raise gvisor.Failed("docker create: You should always set the Memory limit when using Memoryswap limit")
        self.mounts = [dict(part.partition("=")[::2] for part in mount.split(",")) for mount in given.mount or []]
        self.container = {
            "Id": "c" * 64, "Image": self.image["Id"],
            "State": {"Running": False, "Error": "", "StartedAt": gvisor.NEVER},
            "Config": {
                "User": given.user, "Env": (given.env or []) + gvisor.ENVIRONMENT, "Cmd": given.command,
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
                "Annotations": dict(word.split("=") for word in given.annotation or []),
            },
            "Mounts": [{"Type": "bind", "Source": mount["src"], "Destination": mount["dst"],
                        "RW": "readonly" not in mount} for mount in self.mounts],
        }
        self.change_inspect(self.container)
        if self.accepts_all:  # A Docker that reports what was asked for, whatever it did.
            self.container = self.accepts_all(self.container)
        return "c" * 64

    def docker_inspect(self, *_):
        return json.dumps([self.container])

    def docker_rm(self, *_):
        if self.remove_works:
            self.container = None
            subprocess.run(["rm", "-rf", self.docker / ("c" * 64)], check=True)
            self.end()
            if self.cgroup and self.cgroup.exists() and not self.survivor:
                self.write(self.cgroup, {"cgroup.events": "populated 0\nfrozen 0"})
                subprocess.run(["rm", "-rf", self.cgroup / f"docker-{'c' * 64}.scope"], check=True)

    def docker_ps(self, *_):
        return "c" * 64 if self.container else ""

    # Processes

    def start(self, command, **options):
        return self.scope(command) if command[0] == "systemd-run" else self.attach(command, **options)

    def popen(self, words, **options):
        return subprocess.Popen(words, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                bufsize=0, **options)

    def scope(self, command):
        """systemd-run --scope: a process below the slice that Docker doesn't know."""
        if self.stop_works != "observer is blind":
            folder = self.cgroup / "run.scope"
            folder.mkdir(exist_ok=True)
            self.write(folder, {"cgroup.procs": "88"})
            self.write(self.cgroup, {"cgroup.events": "populated 1\nfrozen 0"})
        if command[-2] == "sleep":
            process = self.popen(command[-2:])
        else:
            words = command[command.index(gvisor.GATE) + 1:]
            (self.proc / "88/net").mkdir(parents=True, exist_ok=True)
            (self.proc / "88/exe").write_bytes(Path(words[0]).read_bytes() + self.other_program)
            (self.proc / "88/net/dev").write_text(f"Inter-|\n face |\n {self.interfaces}: 0 0\n")
            self.traced = self.life | self.calls_of(words)
            spinning = self.root / "spinning"
            spinning.unlink(missing_ok=True)
            process = self.popen([sys.executable, "-c", CONTROL if "python3" in words[0] else VALIDATOR, *words[1:]],
                                 env=os.environ | {"SPINNING": str(spinning)})
            if "hold" in words:
                self.used = threading.Event()
                threading.Thread(target=self.use_up, args=(process, spinning), daemon=True).start()
        self.scopes.append(process)
        return process

    def end(self):
        """Kill every process of the container, and of a scope beside it."""
        group = gvisor.content(self.root / "group")
        if group:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(int(group), signal.SIGKILL)
            (self.root / "group").unlink()
        for process in (self.process, *self.scopes):
            if process:
                process.kill()

    def use_up(self, process, spinning):
        """The counters of a validator that holds on to its results, from when it has its document."""
        while process.poll() is None and not spinning.exists():
            time.sleep(0.005)
        self.use({"cpu.usage": self.spun} if spinning.exists() else dict(self.exhausted))
        self.used.set()

    def words(self):
        """What takes the place of `docker start --attach`."""
        given = self.given
        if given.command == ["cat"]:
            return ["cat"]
        return [sys.executable, "-c", GUEST, json.dumps({
            "code": str(HERE), "mounts": {mount["dst"]: mount["src"] for mount in self.mounts},
            "workspace": str(self.workspace), "group": str(self.root / "group"), "leak": self.leak,
            "arguments": given.command[3:],
            "reach": bool(self.network and given.network == self.network), "effect": self.effect})]

    def attach(self, _=None, pass_fds=(), **__):
        self.appear()
        # Docker doesn't pass on descriptors or its client's environment, and neither does this.
        variables = [*(self.given.env or []), *gvisor.ENVIRONMENT, f"HOSTNAME={'c' * 12}", "HOME=/"]
        if self.leak == "environment":
            variables.append(f"CLOUDDIALECT_CANARY={os.environ.get('CLOUDDIALECT_CANARY')}")
        self.close_streams()
        self.process = self.popen(self.words(), start_new_session=True,
                                  env=dict(word.split("=", 1) for word in variables),
                                  pass_fds=pass_fds if self.leak == "descriptor" else ())
        return self.process

    def appear(self):
        self.started += 1
        for path in self.workspace.iterdir():
            subprocess.run(["rm", "-rf", path], check=True)
        if self.start_error:
            self.container["State"]["Error"] = self.start_error
            return
        self.container["State"].update(Running=True, StartedAt="2026-12-31T03:33:18Z")
        scope = self.cgroup / f"docker-{'c' * 64}.scope"
        scope.mkdir(exist_ok=True)
        self.write(scope, self.limits | {"cpu.max": "max 100000", "cgroup.procs": "77"})
        self.use({"memory.peak": str(35 * gvisor.MIB), "pids.peak": "27"})
        self.write(self.cgroup, {"cgroup.events": "populated 1\nfrozen 0"})
        (self.proc / "77/exe").write_text(self.executable)
        extra = " eth0: 0 0\n" if self.network and self.given.network == self.network else ""
        (self.proc / "77/net/dev").write_text(f"Inter-| Receive\n face |bytes\n {self.interfaces}: 0 0\n{extra}")
        self.bundle()
        if self.writes_logs:
            (self.docker / ("c" * 64)).mkdir()
            (self.docker / ("c" * 64) / f"{'c' * 64}-json.log").write_text("anything")
        self.on_start()

    def requested(self):
        """The program only starts to use something up when it gets its request."""
        self.use({name.replace("_", ".", 1): value for name, value in (self.effect or effect())["counters"].items()})

    def use(self, counters):
        self.usage += int(counters.pop("cpu.usage", 40_000))
        throttled = counters.pop("cpu.throttled", "0")
        self.write(self.cgroup, counters | {"cpu.stat": f"usage_usec {self.usage}\nnr_throttled {throttled}"})

    @property
    def effect(self):
        return self.effects.get(self.operation)

    operation = None  # Set by the tests' request(), because the real one only travels through stdin.

    def bundle(self):
        given, folder = self.given, self.bundles / ("c" * 64)
        folder.mkdir(exist_ok=True)
        spec = {
            "process": {"args": given.command, "user": {"uid": 65532, "gid": 65532}, "noNewPrivileges": True,
                        "env": [*(given.env or []), *gvisor.ENVIRONMENT, f"HOSTNAME={'c' * 12}"],
                        "capabilities": {"bounding": []}},
            "root": {"readonly": True}, "annotations": {},
            "mounts": KERNEL_MOUNTS + [
                {"destination": "/etc/hosts", "type": "bind", "source": "/x", "options": ["rbind", "ro"]},
                {"destination": "/tmp", "type": "tmpfs", "options": ["noexec", "nosuid", "nodev", "size=67108864"]}] + [
                {"destination": mount["dst"], "type": "bind", "source": mount["src"], "options": ["rbind", "ro"]}
                for mount in self.mounts],
            "linux": {"cgroupsPath": f"{self.slice}:docker:{'c' * 64}",
                      "namespaces": [{"type": kind} for kind in sorted(gvisor.NAMESPACES)]},
        }
        self.change_bundle(spec)
        (folder / "config.json").write_text(json.dumps(spec))

    def kill(self, cgroup):
        self.used.wait(1)  # The counters of a validator that has just ended are there by now.
        if self.kill_works:
            for file in cgroup.rglob("cgroup.procs"):
                file.write_text("")
            self.write(cgroup, {"cgroup.events": "populated 0\nfrozen 0"} | self.after_kill)
            self.end()

    def shoot(self, number, _=signal.SIGKILL):
        assert number == 77, "never a real process"
        self.end()

    def signal_docker(self, number):
        self.frozen = number == gvisor.STOP and self.stop_works is True
