"""First cases of the gVisor experiment (UD-1): ISO-00 and LIM-00. Throwaway code, never the engine.

It changes Docker's configuration and needs root, so it refuses to run anywhere but on a new GitHub
runner. Every run needs the owner's approval for the exact revision. It prints one JSON report.
"""

import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import select
import subprocess
import tarfile
import tempfile
import time
import urllib.request

ARCHIVE = "https://storage.googleapis.com/gvisor/releases/release/20261214.0/x86_64/gvisor.tar.bz2"
ARCHIVE_SHA512 = (
    "d35b77097cb495e00b506532a66fd0459563cf20aee32df660eed4c51da48f4f"
    "39af2551b30cdca0d4e68c51c421ea78a92da22d6e6d4655d756887df9298181"
)
IMAGE = "busybox@sha256:47e8a8e752c64dd4f9135800f970f5a666ad53e2d3fea8e2fba8eea4ebe6fb1a"  # 1.37.0-musl, amd64
PATH = "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

INSTALL = Path("/usr/local/lib/gvisor")
CGROUPS = Path("/sys/fs/cgroup")
PROC = Path("/proc")
# Where containerd keeps the OCI specification of a running container; the second if Docker starts containerd.
BUNDLES = [Path("/run/containerd/io.containerd.runtime.v2.task/moby"),
           Path("/run/docker/containerd/daemon/io.containerd.runtime.v2.task/moby")]

MEMORY, TASKS, WORKSPACE = 1 << 30, 256, 64 << 20  # The ceilings of UD-5; one CPU.
LIMITS = {"cpu.max": "100000 100000", "memory.max": str(MEMORY), "memory.swap.max": "0", "pids.max": str(TASKS)}
WALL_CLOCK, CLEANUP = 30, 15  # seconds

KERNEL_MOUNTS = {"/proc": "proc", "/dev": "tmpfs", "/dev/pts": "devpts", "/dev/mqueue": "mqueue",
                 "/sys": "sysfs", "/sys/fs/cgroup": "cgroup"}
DOCKER_FILES = {"/etc/resolv.conf", "/etc/hostname", "/etc/hosts"}
NAMESPACES = {"cgroup", "ipc", "mount", "network", "pid", "uts"}
NOT_SHOWN = [
    "that the runner's next image, or any other host, behaves the same",
    "that a limit holds under load, or that code can't escape: those are later cases",
    "whether gVisor joined the run's cgroup from its first instruction",
]


class Failed(Exception):
    pass


def run(*command, seconds=10):
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        raise Failed(f"{' '.join(command[:2])}: no answer in {seconds:.0f} s") from None
    if done.returncode:
        raise Failed(f"{' '.join(command[:2])}: {done.stderr.strip()[-500:]}")
    return done.stdout


def start(name):
    return subprocess.Popen(["docker", "start", "--attach", "--interactive", name], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def kill(cgroup):
    (cgroup / "cgroup.kill").write_text("1")


def content(path):
    try:
        return path.read_text().strip()
    except OSError:
        return None


def table(path):
    return dict(line.split() for line in (content(path) or "").splitlines())


def find(document, path):
    """Follow a dotted path. Docker writes "nothing" as null, as an empty value or not at all."""
    for name in path.split("."):
        document = (document or {}).get(name)
    return document or None


def prepare():
    """Fetch everything by digest and make Docker use it. Nothing is fetched after this."""
    with urllib.request.urlopen(ARCHIVE, timeout=60) as answer:
        archive = answer.read()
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
    run("docker", "pull", "--quiet", IMAGE, seconds=120)


class Experiment:
    def __init__(self):
        self.checks, self.samples, self.gvisor, self.host = [], {}, {}, {}
        self.started = self.finished = False
        self.error = self.process = None
        name = "clouddialect-" + secrets.token_hex(8)
        self.slice, self.name, self.cgroup = f"{name}.slice", f"{name}-worker", None

    def check(self, case, what, wanted, found):
        self.checks.append({"case": case, "check": what, "wanted": wanted, "found": found, "passed": wanted == found})

    def refuse(self):
        if not all(check["passed"] for check in self.checks):
            raise Failed("[ISOLATION_UNAVAILABLE] a setting is missing or differs, so nothing was started")

    def wait(self, what, ready):
        while not (value := ready()):
            if time.monotonic() > self.deadline:
                raise Failed(f"wall clock exceeded while waiting for {what}")
            time.sleep(0.02)
        return value

    def report(self):
        try:
            prepare()
            with tempfile.TemporaryDirectory(prefix="clouddialect-") as folder:
                os.chmod(folder, 0o755)
                (Path(folder) / "input").write_text("synthetic\n")
                self.cases(folder)
            self.finished = True
        except Exception as error:  # Whatever happened, the run was approved once and has to be reported.
            self.error = self.error or f"{type(error).__name__}: {error}"
        return {
            "scope": "feasibility on one hosted runner; not a supported host and not a closed gate",
            "results": {case: self.result(case) for case in ("ISO-00", "LIM-00")}, "error": self.error,
            "host": self.host, "gvisor": self.gvisor, "image": IMAGE, "checks": self.checks,
            "samples": self.samples, "not_shown": NOT_SHOWN,
        }

    def result(self, case):
        if not all(check["passed"] for check in self.checks if check["case"] == case):
            return "FAIL"
        return "PASS" if self.finished else "FAIL" if self.started else "NOT RUN"

    def cases(self, folder):
        self.deadline = time.monotonic() + WALL_CLOCK
        self.check_host()
        self.refuse()
        try:
            self.create_slice()
            self.read_limits("before the start")
            self.refuse()
            self.create(folder)
            self.refuse()
            self.execute()
        except Exception as error:
            self.error = f"{type(error).__name__}: {error}"  # The cleanup may fail too; this one came first.
            raise
        finally:
            self.stop()

    def check_host(self):
        info = json.loads(run("docker", "info", "--format", "{{json .}}"))
        self.host |= {name: info.get(name) for name in ("ServerVersion", "KernelVersion", "OperatingSystem")}
        self.host["systemd"] = run("systemctl", "--version").partition("\n")[0]
        self.gvisor |= {"archive": ARCHIVE, "sha512": ARCHIVE_SHA512, "files": {
            str(path.relative_to(INSTALL)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(INSTALL.rglob("*")) if path.is_file()}}
        self.check("ISO-00", "cgroup driver and version", ["systemd", "2"],
                   [info.get("CgroupDriver"), info.get("CgroupVersion")])
        runtime = find(info, "Runtimes.runsc") or {}
        self.check("ISO-00", "path and arguments of the runtime", [str(INSTALL / "runsc"), ["--platform=systrap"]],
                   [runtime.get("path"), runtime.get("runtimeArgs")])
        self.image = json.loads(run("docker", "image", "inspect", IMAGE))[0]
        self.check("ISO-00", "digest of the image", [IMAGE], self.image.get("RepoDigests"))
        self.check("ISO-00", "volumes of the image", None, find(self.image, "Config.Volumes"))

    def create_slice(self):
        limits = {"CPUQuotaPerSecUSec": 1_000_000, "MemoryMax": MEMORY, "MemorySwapMax": 0, "TasksMax": TASKS}
        run("busctl", "call", "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
            "org.freedesktop.systemd1.Manager", "StartTransientUnit", "ssa(sv)a(sa(sv))", self.slice, "fail",
            str(len(limits)), *(word for name, value in limits.items() for word in (name, "t", str(value))), "0")

        def cgroup():
            path = run("systemctl", "show", "--property=ControlGroup", "--value", self.slice).strip()
            return path and (CGROUPS / path.lstrip("/")).is_dir() and CGROUPS / path.lstrip("/")

        self.cgroup = self.wait("the slice", cgroup)

    def read_limits(self, when):
        self.check("LIM-00", f"limits {when}", LIMITS, {name: content(self.cgroup / name) for name in LIMITS})

    def create(self, folder):
        self.id = run(
            "docker", "create", f"--name={self.name}", "--runtime=runsc", "--pull=never", "--no-healthcheck",
            "--network=none", "--user=65532:65532", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--ipc=none", "--read-only", f"--tmpfs=/tmp:size={WORKSPACE},noexec,nosuid,nodev",
            f"--mount=type=bind,src={folder},dst=/input,readonly", f"--cgroup-parent={self.slice}",
            f"--memory={MEMORY}", f"--memory-swap={MEMORY}", f"--pids-limit={TASKS}", "--interactive",
            "--log-driver=none", IMAGE, "cat",
        ).strip()
        found = json.loads(run("docker", "inspect", self.name))[0]
        for path, wanted in {
            "Image": self.image["Id"],
            "Config.User": "65532:65532", "Config.Env": [PATH], "Config.Cmd": ["cat"], "Config.Entrypoint": None,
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
        }.items():
            self.check("ISO-00", path, wanted, find(found, path))
        self.check("ISO-00", "mounts: source, place, writable", [[folder, "/input", False]],
                   [[mount.get("Source"), mount.get("Destination"), mount.get("RW")] for mount in found["Mounts"]])

    def execute(self):
        self.started = True
        self.process = start(self.name)

        def running():
            state = json.loads(run("docker", "inspect", self.name))[0]["State"]
            if state.get("Error"):
                raise Failed(f"the container didn't start: {state['Error'][-500:]}")
            return state["Running"]

        self.wait("the container", running)
        self.check_bundle()
        self.check_processes("before the request")
        self.process.stdin.write(b"ping\n")
        self.process.stdin.flush()
        self.check("ISO-00", "the program answers", "ping\n", self.answer())
        self.check_processes("after the answer")
        self.read_limits("while it runs")
        own = self.cgroup / f"docker-{self.id}.scope"
        self.check("LIM-00", "the container's cgroup is below the slice", True, own.is_dir())
        self.samples["limits of the container's own cgroup"] = {name: content(own / name) for name in LIMITS}
        self.samples["running"] = self.counters()

    def answer(self):
        found = b""
        while len(found) < 5:
            left = max(0, self.deadline - time.monotonic())
            if not select.select([self.process.stdout], [], [], left)[0]:
                break
            if not (part := os.read(self.process.stdout.fileno(), 5 - len(found))):
                break
            found += part
        return found.decode("ascii", "replace")

    def check_bundle(self):
        files = [path / self.id / "config.json" for path in BUNDLES]
        spec = json.loads(next((text for text in map(content, files) if text), "{}"))
        for path, wanted in {
            "process.args": ["cat"], "process.user.uid": 65532, "process.user.gid": 65532,
            "process.noNewPrivileges": True, "root.readonly": True, "annotations": None,
            "linux.cgroupsPath": f"{self.slice}:docker:{self.id}",
        }.items():
            self.check("ISO-00", f"specification: {path}", wanted, find(spec, path))
        self.check("ISO-00", "specification: capabilities", [], sorted(
            name for names in (find(spec, "process.capabilities") or {}).values() for name in names or []))
        self.check("ISO-00", "specification: other environment variables", [], sorted(
            name for name in find(spec, "process.env") or []
            if name != PATH and name.split("=")[0] not in ("HOSTNAME", "HOME")))
        self.check("ISO-00", "specification: namespaces", sorted(NAMESPACES),
                   sorted(space["type"] for space in find(spec, "linux.namespaces") or []))
        mounts = {mount["destination"]: mount for mount in find(spec, "mounts") or []}
        workspace = mounts.pop("/tmp", {})
        self.check("ISO-00", "specification: workspace", ["tmpfs", True], [workspace.get("type"), {
            "noexec", "nosuid", "nodev", f"size={WORKSPACE}"} <= set(workspace.get("options", []))])
        self.check("ISO-00", "specification: input is there", True, "/input" in mounts)
        self.check("ISO-00", "specification: other mounts", [], sorted(
            place for place, mount in mounts.items()
            if KERNEL_MOUNTS.get(place) != mount.get("type")
            and not (place in DOCKER_FILES | {"/input"} and {"ro", "rro"} & set(mount.get("options", [])))))

    def check_processes(self, when):
        """Compare the program of every host process of the run, byte by byte, with the pinned files."""
        pinned = {digest: name for name, digest in self.gvisor["files"].items()}
        found = {}
        for listing in self.cgroup.rglob("cgroup.procs"):
            for number in (content(listing) or "").split():
                folder = PROC / number
                try:
                    digest = hashlib.sha256((folder / "exe").read_bytes()).hexdigest()
                    devices = [line.split(":")[0].strip() for line in (folder / "net/dev").read_text().splitlines()[2:]]
                    arguments = (folder / "cmdline").read_text().replace("\0", " ")[:1000]
                except OSError as error:
                    if number not in (content(listing) or "").split():
                        continue  # It ended in the meantime.
                    digest, devices, arguments = type(error).__name__, [], ""
                found[number] = {"program": pinned.get(digest, "unknown: " + digest), "network": devices,
                                 "arguments": arguments}
        self.samples[f"processes {when}"] = found
        self.check("ISO-00", f"programs that aren't from the pinned gVisor {when}", [],
                   sorted({process["program"] for process in found.values()} - set(pinned.values())))
        # Without any process this list is empty, so that fails too.
        self.check("ISO-00", f"network interfaces {when}", ["lo"],
                   sorted({device for process in found.values() for device in process["network"]}))

    def counters(self):
        return {
            "cpu usage_usec": int(table(self.cgroup / "cpu.stat")["usage_usec"]),
            "memory.peak": int(content(self.cgroup / "memory.peak")),
            "pids.peak": int(content(self.cgroup / "pids.peak")),
            "memory.events": table(self.cgroup / "memory.events"),
            "pids.events": table(self.cgroup / "pids.events"),
        }

    def empty(self):
        return table(self.cgroup / "cgroup.events").get("populated") == "0"

    def gone(self, seconds):
        try:
            run("docker", "rm", "--force", self.name, seconds=seconds)
        except Failed:
            pass  # Whether it is gone counts, not what this command says.
        try:
            return not run("docker", "ps", "--all", "--quiet", f"--filter=name={self.name}", seconds=seconds).strip()
        except Failed:
            return False

    def stop(self):
        """Rule 5 of UD-1: kill and remove until the container is gone and after that the cgroup is empty."""
        begin = time.monotonic()
        if self.cgroup:
            kill(self.cgroup)
            if self.started:  # Does the order work without Docker's help?
                while not self.empty() and time.monotonic() - begin < CLEANUP / 5:
                    time.sleep(0.01)
                self.check("LIM-00", "cgroup.kill alone empties the cgroup", True, self.empty())
                self.samples["seconds until empty"] = round(time.monotonic() - begin, 3)
        while True:
            confirmed = self.gone(CLEANUP / 3) and (not self.cgroup or self.empty())
            if time.monotonic() - begin > CLEANUP:
                self.check("LIM-00", "cleanup", "confirmed", "[CLEANUP_UNCONFIRMED]")
                self.error = f"{self.error + '; ' if self.error else ''}[CLEANUP_UNCONFIRMED]"
                raise Failed(self.error)
            if confirmed:
                break
            if self.cgroup:
                kill(self.cgroup)
            time.sleep(0.05)
        self.samples["seconds until cleaned up"] = round(time.monotonic() - begin, 3)
        if self.process:
            self.process.kill()
            self.process.wait()
        if "running" in self.samples:
            after, before = self.counters(), self.samples["running"]
            self.samples["after"] = after
            names = ("cpu usage_usec", "memory.peak", "pids.peak")
            self.check("LIM-00", "counters outlive the container", dict.fromkeys(names, True),
                       {name: after[name] >= before[name] > 0 for name in names})
            self.check("LIM-00", "oom_kill", "0", after["memory.events"].get("oom_kill"))
        run("systemctl", "stop", self.slice, "clouddialect.slice")
        self.check("LIM-00", "the slice is gone", False, bool(self.cgroup and self.cgroup.exists()))


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("This changes Docker's configuration. It runs only on a new GitHub-hosted runner.")
    result = Experiment().report()
    names = {"revision": "GITHUB_SHA", "run": "GITHUB_RUN_ID", "runner image": "ImageVersion"}
    print(json.dumps({name: os.environ.get(variable) for name, variable in names.items()} | result, indent=1))
    return 0 if set(result["results"].values()) == {"PASS"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
