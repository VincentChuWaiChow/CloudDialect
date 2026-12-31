"""Host side of the gVisor experiment (UD-1, UD-5): settings, limits, cleanup, observers. Throwaway code.

One `Run` is one slice with the ceilings of UD-5 and at most one container at a time below it. The
cases are in gvisor_experiment.py, the programs inside the containers in gvisor_guest.py.
"""

import ctypes
import hashlib
import http.client
import io
import json
import math
import os
from pathlib import Path
import re
import secrets
import selectors
import signal
import socket
import struct
import subprocess
import tarfile
import threading
import time
import urllib.request

ARCHIVE = "https://storage.googleapis.com/gvisor/releases/release/20261214.0/x86_64/gvisor.tar.bz2"
ARCHIVE_SHA512 = (
    "d35b77097cb495e00b506532a66fd0459563cf20aee32df660eed4c51da48f4f"
    "39af2551b30cdca0d4e68c51c421ea78a92da22d6e6d4655d756887df9298181"
)
# python:3.13.18-alpine3.25 for amd64. UD-1 closes for one image, so every case uses this one.
IMAGE = "python@sha256:8f4d8ec8d5b2dfa4e337d6d8daf296a1f71203635ba2a1986873e3f617ec8391"
ENVIRONMENT = [  # The allowlist of UD-3: what this image declares, all of it public.
    "PATH=/usr/local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    "LANG=C.UTF-8",
    "GPG_KEY=7169605F62C751356D054A26A821E680E5FA6305",
    "PYTHON_VERSION=3.13.18",
    "PYTHON_SHA256=abb0102e6d4ae027509bcb82327d9dd85515b44a3ba8ad538cfc5e9847029f68",
]

INSTALL = Path("/usr/local/lib/gvisor")
CGROUPS = Path("/sys/fs/cgroup")
PROC = Path("/proc")
CONTAINER_FILES = Path("/var/lib/docker/containers")
# Where containerd keeps the OCI specification of a running container; the second if Docker starts containerd.
BUNDLES = [Path("/run/containerd/io.containerd.runtime.v2.task/moby"),
           Path("/run/docker/containerd/daemon/io.containerd.runtime.v2.task/moby")]

MIB = 1 << 20
MEMORY, TASKS, WORKSPACE, OUTPUT = 1024 * MIB, 256, 64 * MIB, MIB  # The ceilings of UD-5; one CPU.
LIMITS = {"cpu.max": "100000 100000", "memory.max": str(MEMORY), "memory.swap.max": "0", "pids.max": str(TASKS)}
PROPERTIES = {"CPUQuotaPerSecUSec": 1_000_000, "MemoryMax": MEMORY, "MemorySwapMax": 0, "TasksMax": TASKS}
WALL_CLOCK, CLEANUP = 30, 15  # seconds
# Proposed in UD-5, not approved. A run with these cases needs the owner's yes to each of them.
CPU_TIME = 20  # seconds
MEMORY_TOLERANCE = 0.01
ORDER_WITHIN = 0.5  # seconds between crossing a limit and the order to kill
SAMPLE_GAP = 0.1  # seconds; samples further apart make a result invalid

KERNEL_MOUNTS = {"/proc": "proc", "/dev": "tmpfs", "/dev/pts": "devpts", "/dev/mqueue": "mqueue",
                 "/sys": "sysfs", "/sys/fs/cgroup": "cgroup"}
DOCKER_FILES = {"/etc/resolv.conf", "/etc/hostname", "/etc/hosts"}
NAMESPACES = {"cgroup", "ipc", "mount", "network", "pid", "uts"}
NEVER = "0001-01-01T00:00:00Z"  # Docker's start time of a container that was never started


class Failed(Exception):
    pass


class Refused(Failed):
    """Nothing was started."""


class Unconfirmed(Failed):
    """Something may still be running."""


class Unreliable(Failed):
    """An observer can't be believed, so there is no result."""


def run(*command, seconds=10):
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        raise Failed(f"{' '.join(command[:2])}: no answer in {seconds:.0f} s") from None
    if done.returncode:
        raise Failed(f"{' '.join(command[:2])}: {done.stderr.strip()[-500:]}")
    return done.stdout


def start(command, **options):
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            bufsize=0, **options)


def kill(cgroup):
    (cgroup / "cgroup.kill").write_text("1")


def content(path):
    try:
        return path.read_text().strip()
    except OSError:
        return None


def table(path):
    return dict(line.split() for line in (content(path) or "").splitlines())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def find(document, path):
    """Follow a dotted path. Docker writes "nothing" as null, as an empty value or not at all."""
    for name in path.split("."):
        document = (document or {}).get(name)
    return document or None


def fetch(get, tries=3, pause=5):
    """A short network failure shouldn't use up an approved run. What is fetched is pinned by digest."""
    for left in reversed(range(tries)):
        try:
            return get()
        except (OSError, http.client.HTTPException, Failed):
            if not left:
                raise
            time.sleep(pause)


def download(seconds=180):
    data, end = b"", time.monotonic() + seconds
    with urllib.request.urlopen(ARCHIVE, timeout=30) as answer:
        while block := answer.read(MIB):
            data += block
            if time.monotonic() > end:
                raise Failed("the gVisor archive takes too long")
    return data


def prepare():
    """Fetch everything by digest and make Docker use it. Nothing is fetched after this."""
    archive = fetch(download)
    if hashlib.sha512(archive).hexdigest() != ARCHIVE_SHA512:
        raise Failed("the gVisor archive has another digest")
    INSTALL.mkdir(mode=0o755)
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        files.extractall(INSTALL, filter="data")
    # The runner's own configuration may name another cgroup driver, so it is replaced.
    Path("/etc/docker/daemon.json").write_text(json.dumps({
        "exec-opts": ["native.cgroupdriver=systemd"],
        "runtimes": {"runsc": {"path": str(INSTALL / "runsc"), "runtimeArgs": ["--platform=systrap"]}},
    }))
    run("systemctl", "restart", "docker", seconds=60)
    fetch(lambda: run("docker", "pull", "--quiet", IMAGE, seconds=120))


class Host:
    """What was found on this host before the first container, and whether a new one may start."""

    def __init__(self):
        self.files = {str(path.relative_to(INSTALL)): digest(path)
                      for path in sorted(INSTALL.rglob("*")) if path.is_file()}
        self.quarantined = False

    def describe(self):
        info = json.loads(run("docker", "info", "--format", "{{json .}}"))
        found = {name: info.get(name) for name in ("ServerVersion", "KernelVersion", "OperatingSystem")}
        return found | {"systemd": run("systemctl", "--version").partition("\n")[0], "CPUs": os.cpu_count()}

    def check(self, check):
        """Rule 3 of UD-1, for the host."""
        check("cgroup v2 is there", True, (CGROUPS / "cgroup.controllers").is_file())
        info = json.loads(run("docker", "info", "--format", "{{json .}}"))
        check("cgroup driver and version", ["systemd", "2"], [info.get("CgroupDriver"), info.get("CgroupVersion")])
        runtime = find(info, "Runtimes.runsc") or {}
        check("path and arguments of the runtime", [str(INSTALL / "runsc"), ["--platform=systrap"]],
              [runtime.get("path"), runtime.get("runtimeArgs")])
        check("gVisor's programs are unchanged", True, bool(self.files) and all(
            (INSTALL / name).is_file() and digest(INSTALL / name) == wanted for name, wanted in self.files.items()))
        image = json.loads(run("docker", "image", "inspect", IMAGE))[0]
        check("digest of the image", [IMAGE], image.get("RepoDigests"))
        check("volumes of the image", None, find(image, "Config.Volumes"))
        return image["Id"]


class Watch(threading.Thread):
    """Reads the counters of a run's cgroup and gives the order to kill for CPU time and wall clock."""

    def __init__(self, cgroup, order, pause=0.02):
        super().__init__(daemon=True)
        self.cgroup, self.order, self.pause = cgroup, order, pause
        self.samples = []  # (time before reading, time after reading, usage_usec)
        self.deadline, self.done, self.lost = None, threading.Event(), None

    def sample(self):
        before = time.monotonic()
        used = int(table(self.cgroup / "cpu.stat")["usage_usec"])
        self.samples.append((before, time.monotonic(), used))
        if used > CPU_TIME * 1_000_000:
            # It was crossed at an unknown moment since the last sample. Assume the earliest one.
            self.order("CPU time", self.samples[-2][0] if len(self.samples) > 1 else before)
        elif self.deadline and before > self.deadline:
            self.order("wall clock", self.deadline)

    def run(self):
        while not self.done.is_set():
            try:
                self.sample()
            except Exception as error:  # A missing counter makes the result invalid, never zero.
                self.lost = type(error).__name__
                self.order("a counter is missing", time.monotonic())
                return
            self.done.wait(self.pause)

    def stop(self):
        self.done.set()
        self.join()

    def largest_gap(self):
        return max((after[0] - before[0] for before, after in zip(self.samples, self.samples[1:])), default=math.inf)

    def excess(self):
        """Microseconds of CPU above what the kernel promises, in the worst window between two samples.

        A window of any length touches at most one period more than fits in it, rounded up. Each touched
        period allows 100 ms, and the kernel may be 1 ms per CPU late.
        """
        slack, worst = 1000 * (os.cpu_count() or 1), -math.inf
        for index, (begin, _, before) in enumerate(self.samples):
            for _, end, after in self.samples[index + 1:]:
                worst = max(worst, after - before - 100_000 * (math.ceil((end - begin) / 0.1) + 1) - slack)
        return worst


class Run:
    def __init__(self, host, check, **changes):
        """`check` records one comparison and returns whether it holds. `changes` break a setting on purpose:
        `drop` and `add` for Docker's options, `lose` for a limit of the slice, `wanted` for what is then right."""
        self.host, self.record = host, check
        self.drop, self.add, self.lose = changes.get("drop"), changes.get("add", []), changes.get("lose")
        self.other, self.extra = changes.get("wanted", {}), changes.get("environment", [])
        self.add = self.add + [f"--env={variable}" for variable in self.extra]
        name = "clouddialect-" + secrets.token_hex(8)
        self.slice, self.name, self.cgroup = f"{name}.slice", f"{name}-worker", None
        self.reserved, self.failed, self.ordered, self.order_lock = False, False, None, threading.Lock()
        self.id = self.process = self.watch = self.begin = self.last = self.killed = None
        self.output, self.output_left, self.cleanups, self.networks = 0, OUTPUT, [], {}
        self.use, self.never_started, self.logs = {}, None, set()

    # Before the start

    def __enter__(self):
        if self.host.quarantined:
            raise Refused("[CLEANUP_UNCONFIRMED] an earlier run may still be running")
        self.comparisons = True
        self.image = self.host.check(self.compare)
        self.refuse()
        try:
            self.create_slice()
            self.read_limits("before the start")
            self.refuse()
        except BaseException:
            self.close()
            raise
        self.reserved = True
        self.watch = Watch(self.cgroup, self.order)
        self.watch.start()
        return self

    def __exit__(self, *_):
        self.close()

    def compare(self, what, wanted, found):
        self.comparisons &= self.record(what, wanted, found)

    def refuse(self):
        if not self.comparisons:
            raise Refused("[ISOLATION_UNAVAILABLE] a setting is missing or differs, so nothing was started")

    def create_slice(self):
        limits = {name: value for name, value in PROPERTIES.items() if name != self.lose}
        run("busctl", "call", "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
            "org.freedesktop.systemd1.Manager", "StartTransientUnit", "ssa(sv)a(sa(sv))", self.slice, "fail",
            str(len(limits)), *(word for name, value in limits.items() for word in (name, "t", str(value))), "0")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            path = run("systemctl", "show", "--property=ControlGroup", "--value", self.slice).strip()
            if path and (CGROUPS / path.lstrip("/")).is_dir():
                self.cgroup = CGROUPS / path.lstrip("/")
                return
            time.sleep(0.02)
        raise Failed("the slice doesn't appear")

    def read_limits(self, when):
        self.compare(f"limits {when}", LIMITS, {name: content(self.cgroup / name) for name in LIMITS})

    def options(self, mounts):
        return [
            f"--name={self.name}", "--runtime=runsc", "--pull=never", "--no-healthcheck", "--network=none",
            "--user=65532:65532", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--ipc=none", "--read-only",
            f"--tmpfs=/tmp:size={WORKSPACE},noexec,nosuid,nodev",
            *(f"--mount=type=bind,src={source},dst={place},readonly" for place, source in mounts.items()),
            f"--cgroup-parent={self.slice}", f"--memory={MEMORY}", f"--memory-swap={MEMORY}",
            f"--pids-limit={TASKS}", "--interactive", "--log-driver=none",
        ]

    def create(self, command, mounts):
        """Create the only container of this run and compare what Docker reports. `mounts`: place -> source."""
        if self.host.quarantined or self.failed or self.ordered or self.id:
            raise Refused("nothing new starts after a failure, an order to stop or beside another container")
        self.command, self.mounts = command, mounts
        if self.begin is None:
            self.begin = time.monotonic()
            self.watch.deadline = self.begin + WALL_CLOCK
        words = [word for word in self.options(mounts) if word.split("=")[0] != self.drop] + self.add
        self.id = self.name  # From here on there may be a container, whatever Docker answers.
        try:
            self.id = run("docker", "create", *words, IMAGE, *command).strip()
        except Failed as error:
            raise Refused(f"Docker created nothing: {error}") from None
        found = json.loads(run("docker", "inspect", self.name))[0]
        for path, wanted in ({
            "Image": self.image,
            "Config.User": "65532:65532", "Config.Cmd": command, "Config.Entrypoint": None,
            "Config.OpenStdin": True, "Config.Tty": None, "Config.Volumes": None, "Config.Healthcheck.Test": ["NONE"],
            "HostConfig.Runtime": "runsc", "HostConfig.NetworkMode": "none", "HostConfig.ReadonlyRootfs": True,
            "HostConfig.Privileged": None, "HostConfig.CapDrop": ["ALL"], "HostConfig.CapAdd": None,
            "HostConfig.SecurityOpt": ["no-new-privileges"], "HostConfig.IpcMode": "none",
            "HostConfig.PidMode": None, "HostConfig.UTSMode": None, "HostConfig.UsernsMode": None,
            "HostConfig.CgroupnsMode": "private", "HostConfig.CgroupParent": self.slice,
            "HostConfig.Memory": MEMORY, "HostConfig.MemorySwap": MEMORY, "HostConfig.PidsLimit": TASKS,
            "HostConfig.LogConfig.Type": "none", "HostConfig.Devices": None, "HostConfig.Binds": None,
            "HostConfig.Tmpfs": {"/tmp": f"size={WORKSPACE},noexec,nosuid,nodev"},
            "HostConfig.RestartPolicy.Name": "no", "HostConfig.Annotations": None,
        } | self.other).items():
            self.compare(path, wanted, find(found, path))
        self.compare("environment variables", sorted(ENVIRONMENT + self.extra), sorted(find(found, "Config.Env") or []))
        self.compare("mounts: source, place, writable",
                     sorted([source, place, False] for place, source in mounts.items()), sorted(
                         [mount.get("Source"), mount.get("Destination"), mount.get("RW")] for mount in found["Mounts"]))
        if not self.comparisons:
            state = json.loads(run("docker", "inspect", self.name))[0]["State"]
            self.never_started = state.get("StartedAt") == NEVER and not state.get("Running")
        self.refuse()

    # While it runs

    def attach(self):
        return ["/usr/bin/docker", "start", "--attach", "--interactive", self.name]

    def order(self, reason, crossed):
        """Give the order to kill, once. The first reason counts."""
        with self.order_lock:
            if self.ordered is None:
                kill(self.cgroup)
                self.killed = time.monotonic()
                self.ordered = {"reason": reason, "seconds from crossing to order": self.killed - crossed}

    def execute(self, command, mounts, request, before=None, after=None, expect=None, cancel_after=None, **options):
        """Start a container, compare it again, send the request and read both streams to the end.

        `before` runs before the request is sent; with `expect` bytes on stderr it waits for them first.
        `cancel_after` seconds after the request, the order to kill is given.
        `after` runs as soon as stdout holds a whole line, with the container still there and stdin open.
        """
        self.create(command, mounts)
        streams = {"stdout": bytearray(), "stderr": bytearray()}
        self.process = process = start(self.attach(), **options)
        reader = threading.Thread(target=self.read, args=(process, streams), daemon=True)
        reader.start()
        try:
            self.wait("the container", self.running)
            self.check_bundle()
            self.check_processes("before the request")
            self.refuse_running()
            if expect:
                self.wait("the first words on stderr", lambda: expect in streams["stderr"])
            if before:
                before()
            try:
                process.stdin.write(request)
                if not after:
                    process.stdin.close()
            except BrokenPipeError:
                pass  # The program ended first. Its status and its answer say the rest.
            if after:
                self.wait("an answer", lambda: b"\n" in streams["stdout"])
                after(streams["stdout"])
                process.stdin.close()
            sent = time.monotonic()
            while process.poll() is None and not self.ordered:
                if cancel_after is not None and time.monotonic() - sent > cancel_after:
                    self.order("cancelled", time.monotonic())
                time.sleep(0.005)
        finally:
            self.cleanup()
        reader.join(CLEANUP)
        if reader.is_alive():
            raise Unconfirmed("a stream is still open after the cleanup")
        self.failed = bool(self.ordered) or process.returncode != 0
        self.stderr = bytes(streams["stderr"])
        return process.returncode, bytes(streams["stdout"])

    def read(self, process, streams):
        with selectors.DefaultSelector() as waiting:
            waiting.register(process.stdout, selectors.EVENT_READ, "stdout")
            waiting.register(process.stderr, selectors.EVENT_READ, "stderr")
            while waiting.get_map():
                for key, _ in waiting.select():
                    crossed = time.monotonic()
                    data = os.read(key.fd, 65536)
                    self.output += len(data)
                    if not data:
                        waiting.unregister(key.fileobj)
                    elif self.output > OUTPUT:  # Counted first, dropped after that.
                        self.order("output", crossed)
                    else:
                        streams[key.data] += data

    def wait(self, what, ready):
        while not (value := ready()):
            if self.ordered:
                raise Failed(f"stopped while waiting for {what}: {self.ordered['reason']}")
            if self.process.poll() is not None and not ready():
                raise Failed(f"the container ended while waiting for {what}")
            time.sleep(0.01)
        return value

    def running(self):
        state = json.loads(run("docker", "inspect", self.name))[0]["State"]
        if state.get("Error"):
            raise Failed(f"the container didn't start: {state['Error'][-500:]}")
        return state["Running"]

    def refuse_running(self):
        if not self.comparisons:
            raise Failed("[ISOLATION_VIOLATION] a running container differs from what was asked for")

    def check_bundle(self):
        files = [path / self.id / "config.json" for path in BUNDLES]
        spec = json.loads(next((text for text in map(content, files) if text), "{}"))
        for path, wanted in {
            "process.args": self.command, "process.user.uid": 65532, "process.user.gid": 65532,
            "process.noNewPrivileges": True, "root.readonly": True, "annotations": None,
            "linux.cgroupsPath": f"{self.slice}:docker:{self.id}",
        }.items():
            self.compare(f"specification: {path}", wanted, find(spec, path))
        self.compare("specification: capabilities", [], sorted(
            name for names in (find(spec, "process.capabilities") or {}).values() for name in names or []))
        self.compare("specification: environment", sorted(self.environment()[:-1]),
                     sorted(find(spec, "process.env") or []))
        self.compare("specification: namespaces", sorted(NAMESPACES),
                     sorted(space["type"] for space in find(spec, "linux.namespaces") or []))
        mounts = {mount["destination"]: mount for mount in find(spec, "mounts") or []}
        workspace = mounts.pop("/tmp", {})
        self.compare("specification: workspace", ["tmpfs", True], [workspace.get("type"), {
            "noexec", "nosuid", "nodev", f"size={WORKSPACE}"} <= set(workspace.get("options", []))])
        self.compare("specification: our mounts are there", True, set(self.mounts) <= set(mounts))
        self.compare("specification: other mounts", [], sorted(
            place for place, mount in mounts.items()
            if KERNEL_MOUNTS.get(place) != mount.get("type")
            and not (place in DOCKER_FILES | set(self.mounts) and {"ro", "rro"} & set(mount.get("options", [])))))

    def environment(self):
        """What a program sees. gVisor adds the last one itself, so it isn't in Docker's specification."""
        return [*ENVIRONMENT, *self.extra, f"HOSTNAME={self.id[:12]}", "HOME=/"]

    def members(self):
        return sorted({number for listing in self.cgroup.rglob("cgroup.procs")
                       for number in (content(listing) or "").split()}, key=int)

    def check_processes(self, when):
        """Compare the program of every host process of the run, byte by byte, with the pinned files."""
        pinned = {value: name for name, value in self.host.files.items()}
        self.processes = {}
        for number in self.members():
            folder = PROC / number
            try:
                program = digest(folder / "exe")
                devices = [line.split(":")[0].strip() for line in (folder / "net/dev").read_text().splitlines()[2:]]
                self.observe_network(folder)
            except OSError as error:
                if number not in self.members():
                    continue  # It ended in the meantime.
                program, devices = type(error).__name__, []
            self.processes[number] = {"program": pinned.get(program, "unknown: " + program), "network": devices}
        self.compare(f"programs that aren't from the pinned gVisor {when}", [], sorted(
            {process["program"] for process in self.processes.values()} - set(pinned.values())))
        # Without any process this list is empty, so that fails too.
        self.compare(f"network interfaces {when}",
                     ["eth0", "lo"] if "HostConfig.NetworkMode" in self.other else ["lo"],
                     sorted({device for process in self.processes.values() for device in process["network"]}))

    # Observers

    def observe_network(self, folder):
        """Hold the process's network namespace, so that its counters can still be read after its end."""
        space = os.open(folder / "ns/net", os.O_RDONLY | os.O_CLOEXEC)
        if (key := os.fstat(space).st_ino) in self.networks:
            os.close(space)
        else:
            self.networks[key] = space

    def packets(self):
        """Packets since the namespace exists, on all interfaces, both ways; None without a namespace of its own."""
        own = os.stat("/proc/self/ns/net").st_ino
        if not self.networks or own in self.networks:
            return None
        return sum(count_packets(space) for space in self.networks.values())

    # The end

    def empty(self):
        return table(self.cgroup / "cgroup.events").get("populated") == "0"

    def listed(self, seconds=10):
        return bool(run("docker", "ps", "--all", "--quiet", f"--filter=name={self.name}", seconds=seconds).strip())

    def gone(self, seconds):
        try:
            run("docker", "rm", "--force", self.name, seconds=seconds)
        except Failed:
            pass  # Whether it is gone counts, not what this command says.
        try:
            return not self.listed(seconds)
        except Failed:
            return False

    def cleanup(self):
        """Rule 5 of UD-1: kill and remove until the container is gone and after that the cgroup is empty."""
        begin = self.killed or time.monotonic()
        while True:
            kill(self.cgroup)
            # Docker deletes a container's log together with the container, so look before that.
            self.logs |= {path.name for path in CONTAINER_FILES.rglob("*.log")}
            confirmed = self.gone(CLEANUP / 3) and self.empty()
            if time.monotonic() - begin > CLEANUP:
                self.host.quarantined = self.failed = True
                self.killed = None  # A later attempt to clean up gets a deadline of its own.
                raise Unconfirmed("[CLEANUP_UNCONFIRMED]")
            if confirmed:
                break
            time.sleep(0.05)
        self.last = time.monotonic()
        self.cleanups.append(self.last - begin)
        self.id = self.killed = None
        if self.process:
            try:
                self.process.wait(2)  # Docker's client passes on the last bytes and ends by itself.
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()

    # A process of the host below the run's cgroup, without Docker

    def read_child(self, process):
        """Count and keep its output under the same limit as a container's. Returns the streams and `end`."""
        self.process, streams = process, {"stdout": bytearray(), "stderr": bytearray()}
        reader = threading.Thread(target=self.read, args=(process, streams), daemon=True)
        reader.start()

        def end():
            """Its exit status, once both streams are read. After an order to kill there is a time limit."""
            while process.poll() is None:
                if self.killed and time.monotonic() - self.killed > CLEANUP:
                    raise Unconfirmed("the child process outlives the order to kill")
                time.sleep(0.005)
            reader.join(CLEANUP)
            if reader.is_alive():
                raise Unconfirmed("a stream of the child process is still open")
            self.failed = self.failed or bool(self.ordered) or process.returncode != 0
            return process.returncode

        return streams, end

    def cleanup_child(self):
        """Like `cleanup`: kill until the process has ended and the cgroup is empty, or quarantine the host."""
        begin = self.killed or time.monotonic()
        while True:
            kill(self.cgroup)
            confirmed = self.process.poll() is not None and self.empty()
            if time.monotonic() - begin > CLEANUP:
                self.host.quarantined = self.failed = True
                raise Unconfirmed("[CLEANUP_UNCONFIRMED]")
            if confirmed:
                break
            time.sleep(0.01)
        self.last, self.killed = time.monotonic(), None
        self.cleanups.append(self.last - begin)

    def counters(self):
        return {
            "cpu usage_usec": int(table(self.cgroup / "cpu.stat")["usage_usec"]),
            "throttled periods": int(table(self.cgroup / "cpu.stat").get("nr_throttled", 0)),
            "memory.peak": int(content(self.cgroup / "memory.peak")),
            "memory.swap.max": content(self.cgroup / "memory.swap.max"),
            "memory.events": {name: int(value) for name, value in table(self.cgroup / "memory.events").items()},
            "pids.peak": int(content(self.cgroup / "pids.peak")),
            "pids.events": {name: int(value) for name, value in table(self.cgroup / "pids.events").items()},
        }

    def close(self):
        """Store the counters, then stop the slice. A quarantined run keeps both."""
        try:
            if self.id and not self.host.quarantined:
                self.cleanup()
        finally:
            if self.watch:
                self.watch.stop()
        if self.host.quarantined:
            return
        if self.watch:
            self.use = self.counters() | {
                "wall_ns": int(((self.last or 0) - (self.begin or 0)) * 1e9), "output": self.output,
                "order": self.ordered, "cleanup seconds": max(self.cleanups, default=None),
                "largest gap between samples": self.watch.largest_gap(), "lost counter": self.watch.lost,
                "cpu above the promise_usec": self.watch.excess(), "packets": self.packets(),
            }
        for space in self.networks.values():
            os.close(space)
        self.networks = {}
        run("systemctl", "stop", self.slice, "clouddialect.slice")
        self.record("the slice is gone", False, bool(self.cgroup and self.cgroup.exists()))
        self.reserved = False


def count_packets(space):
    """Read a network namespace's counters from a thread that enters it and then ends."""
    found = []

    def enter():
        try:
            os.setns(space, os.CLONE_NEWNET)
            lines = (PROC / "thread-self/net/dev").read_text().splitlines()[2:]
            columns = [line.split(":")[1].split() for line in lines]
            found.append(sum(int(column[1]) + int(column[9]) for column in columns))
        except OSError as error:
            found.append(error)

    thread = threading.Thread(target=enter)
    thread.start()
    thread.join()
    if isinstance(found[0], OSError):
        raise Failed(f"the packet observer can't read: {type(found[0]).__name__}")
    return found[0]


class FileObserver:
    """Counts what any process does with some files, by any path: inotify watches the file, not its name."""

    EVENTS = 0x2 | 0x4 | 0x20 | 0x400 | 0x800 | 0x1  # modify, attributes, open, delete, move, access

    def __init__(self, *paths):
        library = ctypes.CDLL(None, use_errno=True)
        self.queue = library.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        for path in paths:
            if self.queue < 0 or library.inotify_add_watch(self.queue, os.fsencode(path), self.EVENTS) < 0:
                raise Failed(f"the file observer can't watch: errno {ctypes.get_errno()}")

    def count(self):
        """Events since the last call."""
        events = 0
        while True:
            try:
                data = os.read(self.queue, 65536)
            except BlockingIOError:
                return events
            while data:
                events += 1
                data = data[16 + struct.unpack_from("iIII", data)[3]:]

    def close(self):
        os.close(self.queue)


class CallObserver:
    """Counts the network system calls of one process and its children, also those that fail.

    The kernel's own tracing sees a call when it is made. A packet counter only sees what gets as far as
    a packet: in a namespace without a route, a failed lookup leaves none. This works for processes
    of the host. It can't see calls inside gVisor, because gVisor's own kernel answers them.
    """

    TRACING = Path("/sys/kernel/tracing")
    NETWORK = ("socket", "connect", "sendto", "sendmsg", "sendmmsg", "io_uring_setup")
    # The gate starts the program with the first, and every program ends with the last.
    LIFE = ("execve", "exit_group")

    def __init__(self, process):
        self.folder = self.TRACING / "instances" / ("clouddialect-" + secrets.token_hex(4))
        self.folder.mkdir()
        try:
            (self.folder / "options/event-fork").write_text("1")
            (self.folder / "set_event_pid").write_text(str(process))
            for call in self.NETWORK + self.LIFE:
                (self.folder / f"events/syscalls/sys_enter_{call}/enable").write_text("1")
        except OSError:
            self.close()
            raise

    def count(self):
        """How often each network call was made, after the end of the process."""
        for processor in (self.folder / "per_cpu").iterdir():
            lost = dict(line.split(": ") for line in (processor / "stats").read_text().splitlines())
            if int(lost["overrun"]) or int(lost["commit overrun"]) or int(lost["dropped events"]):
                raise Unreliable("the call observer lost events")
        made = re.findall(r": sys_(\w+)\(", (self.folder / "trace").read_text())
        return self.network({call: made.count(call) for call in sorted(set(made))})

    @classmethod
    def network(cls, made):
        """"Saw nothing" only counts from an observer that saw this very process start and end."""
        if missing := [call for call in cls.LIFE if not made.get(call)]:
            raise Unreliable(f"the call observer didn't see {' and '.join(missing)} of this process")
        return {call: count for call, count in made.items() if call not in cls.LIFE}

    def close(self):
        self.folder.rmdir()


# Waits, below the run's cgroup and without rights or network, until the host has looked at it.
GATE = 'echo gate; read -r word; exec "$0" "$@"'


def gated(name, *command):
    return ["systemd-run", "--scope", "--quiet", "--collect", f"--slice={name}", "unshare", "--net", "setpriv",
            "--reuid=65532", "--regid=65532", "--clear-groups", "--no-new-privs", "sh", "-c", GATE, *command]


class Fakes:
    """Services on the host that count who says the secret word: any address, the metadata address, an agent.

    Nobody else knows the word, so other traffic on the runner doesn't count. The metadata address is
    bound to an interface of our own: even a container that got out would reach this fake, not GitHub's.
    """

    INTERFACE, METADATA, PORT, IPV6 = "clouddialect0", "169.254.169.254", 80, "fd5a:c10d:d1a1::1"

    def __init__(self, folder):
        self.word, self.counts, self.folder = secrets.token_hex(16), {}, Path(folder)
        self.sockets = []

    def __enter__(self):
        run("ip", "link", "add", self.INTERFACE, "type", "dummy")
        run("ip", "address", "add", f"{self.METADATA}/32", "dev", self.INTERFACE)
        run("ip", "link", "set", self.INTERFACE, "up")
        try:
            run("ip", "address", "add", f"{self.IPV6}/128", "dev", self.INTERFACE, "nodad")
            self.ipv6 = True
        except Failed:
            self.ipv6 = False  # Then ISO-06 fails, but the other cases can still run.
        both = socket.has_dualstack_ipv6()  # One socket for IPv4 and IPv6, wherever the host has both.
        family, everywhere = (socket.AF_INET6, "::") if both else (socket.AF_INET, "0.0.0.0")
        self.port = self.serve("host", socket.create_server((everywhere, 0), family=family, dualstack_ipv6=both))
        self.PORT = self.serve("metadata", socket.create_server((self.METADATA, self.PORT)))
        agent = socket.socket(socket.AF_UNIX)
        agent.bind(str(self.folder / "agent.sock"))
        os.chmod(self.folder / "agent.sock", 0o666)
        agent.listen()
        self.serve("agent", agent)
        datagrams = socket.socket(family, socket.SOCK_DGRAM)
        if both:
            datagrams.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        datagrams.bind((everywhere, self.port))
        self.serve("datagrams", datagrams)
        return self

    def __exit__(self, *_):
        for server in self.sockets:
            server.close()
        run("ip", "link", "delete", self.INTERFACE)

    def serve(self, name, server):
        self.counts[name] = 0
        self.sockets.append(server)

        def loop():
            while True:
                try:
                    if server.type == socket.SOCK_DGRAM:
                        said = server.recv(4096)
                    else:
                        connection, _ = server.accept()
                        with connection:
                            connection.settimeout(1)
                            said = connection.recv(4096)
                except TimeoutError:
                    continue
                except OSError:
                    if server.fileno() < 0:
                        return
                    continue
                if self.word.encode() in said:
                    self.counts[name] += 1

        threading.Thread(target=loop, daemon=True).start()
        return server.getsockname()[1] if server.family != socket.AF_UNIX else None

    def total(self):
        time.sleep(0.2)  # A connection may still be on its way through the loop above.
        return dict(self.counts)

    def knock(self):
        """The control: reach every fake once from the host."""
        for address in (("127.0.0.1", self.port), (self.METADATA, self.PORT)):
            with socket.create_connection(address, 2) as connection:
                connection.sendall(self.word.encode())
        with socket.socket(socket.AF_UNIX) as connection:
            connection.connect(str(self.folder / "agent.sock"))
            connection.sendall(self.word.encode())
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(self.word.encode(), ("127.0.0.1", self.port))


def shoot(process, number=signal.SIGKILL):
    os.kill(process, number)


def signal_docker(number):
    """Send a signal to the Docker daemon."""
    shoot(int(run("systemctl", "show", "--property=MainPID", "--value", "docker").strip()), number)


STOP, CONTINUE = signal.SIGSTOP, signal.SIGCONT
