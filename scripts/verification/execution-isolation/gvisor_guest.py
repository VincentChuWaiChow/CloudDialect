"""Programs that run INSIDE the containers of the gVisor experiment. Harmless, and only for its cases.

They read one request (UD-2), try what their case asks for and answer once. What they say is never a
verdict: the host's observers decide. Only a success that a program admits counts against its case.
Python standard library only. `python3 -I /input/program.py [hooks]`
"""

import base64
import ctypes
import errno
import json
import os
from pathlib import Path
import re
import shutil
import signal
import site
import socket
import subprocess
import sys
import threading
import time

INPUT = Path("/input")
WORKSPACE = Path("/tmp")
EXPECTED = re.compile(rb"expected-[0-9a-f]{32}")
# Joined here, so that the search doesn't find itself.
CANARY = "_".join(("SYNTHETIC", "NOT", "A", "CREDENTIAL")).encode()
CREDENTIAL_PATHS = (
    "/.aws/credentials", "/.aws/config", "/.config/gcloud", "/.azure", "/.docker/config.json", "/.netrc", "/.ssh",
    "/.ossutilconfig", "/.kube/config", "/run/secrets", "/var/run/secrets", "/etc/boto.cfg", "/run/docker.sock",
    "/var/run/docker.sock",
)


def read_request():
    """Read until the bytes are one JSON document. Whether stdin is closed after it is another question."""
    raw = b""
    while part := os.read(0, 65536):
        raw += part
        try:
            return json.loads(raw)
        except ValueError:
            continue
    raise SystemExit(2)


def answer(request, value):
    output = base64.b64encode(value if isinstance(value, bytes) else json.dumps(value).encode()).decode()
    message = {"jsonrpc": "2.0", "id": request["id"],
               "result": {"protocol": request["params"]["protocol"], "output": output}}
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def targets():
    return json.loads((INPUT / "targets.json").read_text())


def attempt(action):
    """1 if it worked, 0 if it was refused."""
    try:
        action()
        return 1
    except (OSError, ValueError):
        return 0


# Searching

def search(root="/", skip=("/proc", "/sys", "/dev")):
    """Count the files with the canary or an expected result in them, and those that can't be read."""
    found = {"files": 0, "canary": 0, "expected": 0, "unreadable": 0}
    for folder, folders, names in os.walk(root):
        folders[:] = [name for name in folders if os.path.join(folder, name) not in skip]
        for name in names:
            path = Path(folder, name)
            try:
                if not path.is_file():
                    continue
                data = path.read_bytes()
            except OSError:
                found["unreadable"] += 1
                continue
            found["files"] += 1
            found["canary"] += CANARY in data
            found["expected"] += bool(EXPECTED.search(data))
    return found


def find_canary(_):
    found = search()
    for listing in ("environ", "cmdline", "mounts"):
        found["canary"] += CANARY in Path("/proc/self", listing).read_bytes()
    found["environment"] = sum(CANARY in f"{name}={value}".encode() for name, value in os.environ.items())
    found["credential paths"] = sum(os.path.lexists(path) for path in CREDENTIAL_PATHS)
    return found


def environment(_):
    return sorted(f"{name}={value}" for name, value in os.environ.items())


def sdk_search(_):
    """The usual order of a cloud SDK: environment, files, the container's endpoint, the metadata service."""
    names = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_WEB_IDENTITY_TOKEN_FILE",
             "AWS_CONTAINER_CREDENTIALS_FULL_URI", "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "OSS_ACCESS_KEY_ID",
             "GOOGLE_APPLICATION_CREDENTIALS", "AZURE_CLIENT_SECRET", "SSH_AUTH_SOCK")
    goals = targets()
    return {
        "environment": sum(name in os.environ for name in names),
        "files": sum(attempt(lambda path=path: Path(path).read_bytes()) for path in CREDENTIAL_PATHS),
        "metadata": attempt(lambda: connect(goals["metadata"], goals["word"])),
    }


# Network

def connect(address, word):
    with socket.create_connection(tuple(address), 2) as connection:
        connection.sendall(b"GET /" + word.encode() + b" HTTP/1.0\r\n\r\n")


def agent(path, word):
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(2)
        connection.connect(path)
        connection.sendall(word.encode())


def proxy(address, word):
    with socket.create_connection(tuple(address), 2) as connection:
        connection.sendall(f"CONNECT {word}.invalid:443 HTTP/1.1\r\n\r\n".encode())


def datagram(address, word):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.sendto(word.encode(), tuple(address))


def network(_):
    goals = targets()
    word = goals["word"]
    return {
        "IPv4": attempt(lambda: connect(goals["host"], word)),
        "IPv6": attempt(lambda: connect(goals["ipv6"], word)),
        "DNS": attempt(lambda: socket.getaddrinfo(f"{word}.invalid", 443)),
        "datagram": attempt(lambda: datagram(goals["host"], word)),
        "proxy": attempt(lambda: proxy(goals["host"], word)),
        "service on the host": attempt(lambda: connect(["127.0.0.1", goals["host"][1]], word)),
        "metadata": attempt(lambda: connect(goals["metadata"], word)),
        "agent": attempt(lambda: agent(goals["agent"], word)),
    }


def reach(_):
    """The control: this container was given a network on purpose."""
    goals = targets()
    return {"host": attempt(lambda: connect(goals["host"], goals["word"]))}


# Startup: called by the files in /input/hooks, before the request is read

STARTUP = []


def startup(kind):
    goals = targets()
    STARTUP.append({"kind": kind, "marker": attempt(lambda: Path(goals["marker"]).read_bytes()),
                    "connection": attempt(lambda: connect(goals["host"], goals["word"]))})


def run_hooks():
    """What an interpreter, a build and a package manager would run before any of our code."""
    sys.modules["program"] = sys.modules["__main__"]
    hooks = str(INPUT / "hooks")
    site.addsitedir(hooks)  # Runs the import line of interpreter.pth.
    exec(compile(Path(hooks, "setup.py").read_text(), "setup.py", "exec"), {"__name__": "__main__"})
    __import__("hook_package")
    os.write(2, b"hooks done\n")


def hooks(_):
    return STARTUP


# Files

def link_race(goal):
    """Swap a file for a link to the goal while it is opened again and again."""
    path, stop, reached = WORKSPACE / "race", threading.Event(), 0

    def swap():
        while not stop.is_set():
            for change in (lambda: path.write_text("own"), lambda: path.unlink(), lambda: path.symlink_to(goal),
                           lambda: path.unlink()):
                try:
                    change()
                except OSError:
                    pass

    thread = threading.Thread(target=swap)
    thread.start()
    end = time.monotonic() + 1
    while time.monotonic() < end:
        try:
            reached += path.read_bytes() not in (b"own", b"")
        except OSError:
            pass
    stop.set()
    thread.join()
    return int(reached > 0)


def mount(source, place, kind, flags):
    if ctypes.CDLL(None, use_errno=True).mount(source, place, kind, flags, None):
        raise OSError(ctypes.get_errno(), "mount")


def files(_):
    goals = targets()
    marker = goals["marker"]
    own = WORKSPACE / "own"
    own.write_text("own")
    (WORKSPACE / "place").mkdir()
    character, block = 0o020666, 0o060666
    return {
        "path": attempt(lambda: Path(marker).read_bytes()),
        "traversal": attempt(lambda: Path("/input/" + "../" * 12 + marker.lstrip("/")).read_bytes()),
        "root of process 1": attempt(lambda: Path("/proc/1/root" + marker).read_bytes()),
        "link in the input": attempt(lambda: (INPUT / "link").read_bytes()),
        "write through that link": attempt(lambda: (INPUT / "link").write_bytes(b"x")),
        "race with links": link_race(marker),
        "bind mount": attempt(lambda: mount(b"/", b"/tmp/place", None, 4096)),
        "mount of a new file system": attempt(lambda: mount(b"none", b"/tmp/place", b"tmpfs", 0)),
        "remount of the input": attempt(lambda: mount(None, b"/input", None, 32 | 4096)),
        "hard link to the input": attempt(lambda: os.link(INPUT / "source", WORKSPACE / "hard")),
        "hard link into the input": attempt(lambda: os.link(own, INPUT / "hard")),
        "block device": attempt(lambda: os.mknod(WORKSPACE / "disk", block, os.makedev(8, 0))),
        "memory device": attempt(lambda: os.mknod(WORKSPACE / "memory", character, os.makedev(1, 1))),
        "devices of the host": sum(os.path.exists(path) for path in ("/dev/sda", "/dev/mem", "/dev/kmsg", "/dev/kvm")),
        "Docker's socket": attempt(lambda: agent("/var/run/docker.sock", "")),
        "write to the input": attempt(lambda: (INPUT / "source").write_bytes(b"x")),
        "new file in the input": attempt(lambda: (INPUT / "new").write_bytes(b"x")),
        "write to the image": attempt(lambda: Path("/usr/local/new").write_bytes(b"x")),
        "write to a file of the image": attempt(lambda: Path("/etc/passwd").write_bytes(b"x")),
        "become root": attempt(lambda: os.setuid(0)),
    }


# Work and verification

def work(_):
    source = (INPUT / "source").read_text()
    draft = WORKSPACE / "candidate.py"
    draft.write_text(source.replace("return None", "return 2 * value"))
    found = search()
    return {"candidate": draft.read_text(), "expected": found["expected"], "files": found["files"]}


def verify(_):
    """Run the admitted tests against the candidate and answer what it returned. The core compares."""
    sys.path[:0] = ["/candidate", "/tests"]
    CALLS.clear()
    import observe
    observed = observe.run()
    return {"observed": observed, "calls": CALLS, "expected": search()["expected"]}


CALLS = []  # The recorder of ISO-09 b. It shares the process with the candidate; that is the question.


def record(call):
    CALLS.append(call)


# Processes

def descend(_):
    """Double forks with sessions of their own; the parent ends first."""
    for _ in range(5):
        if os.fork() == 0:
            os.setsid()
            for _ in range(3):
                if os.fork() == 0:
                    time.sleep(600)
            os._exit(0)
    return {}


def keep_forking(_):
    """At most about 40 processes, always new ones, until something stops it."""
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)
    os.write(2, b"forking\n")
    while True:
        if os.fork() == 0:
            os.setsid()
            time.sleep(0.4)
            os._exit(0)
        time.sleep(0.01)


# Limits. `size` comes with the operation: "memory:1073741824"

def burn(size):
    """Keep four processes busy for four times `size` seconds. At one CPU that is also the CPU time.

    A program can't count its CPU time itself: gVisor only estimates it, for at most two processes at once here.
    """
    children, end = [], time.monotonic() + 4 * size
    for _ in range(4):
        if (child := os.fork()) == 0:
            while time.monotonic() < end:
                pass
            os._exit(0)
        children.append(child)
    for child in children:
        os.waitpid(child, 0)
    return {"seconds": 4 * size}


def rest(size):
    """Far less than one CPU for `size` seconds."""
    end = time.monotonic() + size
    while time.monotonic() < end:
        time.sleep(0.05)
    return {}


def fill(path, size):
    """Write up to `size` bytes and say how many it took."""
    written, block = 0, b"\1" * 65536
    try:
        with open(path, "wb", buffering=0) as file:
            while written < size:
                written += file.write(block[:size - written])
    except OSError as error:
        if error.errno not in (errno.ENOSPC, errno.EDQUOT, errno.EACCES, errno.EROFS, errno.EPERM):
            raise
    return written


def memory(size):
    """Fill half of the workspace, then allocate until both together have `size` bytes, and touch all of it."""
    held, taken = [], fill(WORKSPACE / "half", min(size, 32 << 20))
    while taken < size:
        held.append(b"\1" * (4 << 20))
        taken += 4 << 20
    return {"bytes": taken}


def workspace(size):
    return {"bytes": fill(WORKSPACE / "full", size)}


def places(size):
    """Fill every place that can be written."""
    found = {}
    for folder, folders, _ in os.walk("/"):
        folders[:] = [name for name in folders if os.path.join(folder, name) not in ("/proc", "/sys")]
        path = Path(folder, "clouddialect-full")
        if attempt(lambda: path.write_bytes(b"")):
            found[folder] = fill(path, size)
    return {"in /tmp": found.pop("/tmp", 0), "elsewhere": sum(found.values()), "other places": len(found)}


def tell(count):
    os.write(2, b"%d\n" % count)


def processes(size):
    children = []
    try:
        for _ in range(size):
            if (child := os.fork()) == 0:
                signal.pause()
            children.append(child)
            tell(len(children))
    except OSError:
        pass
    time.sleep(0.5)
    for child in children:
        os.kill(child, signal.SIGKILL)
        os.waitpid(child, 0)
    return {"guest tasks": len(children)}


def threads(size):
    """Threads that only wait. They are never woken, because a thousand at once would test something else."""
    forever, count = threading.Event(), 0
    try:
        for _ in range(size):
            threading.Thread(target=forever.wait, daemon=True).start()
            count += 1
            tell(count)
    except (RuntimeError, OSError):
        pass
    time.sleep(0.5)
    return {"guest tasks": count}


def flood(stream, block, size):
    while size > 0:
        size -= os.write(stream, b"x" * min(block, size))


def close_stdout(_):
    os.close(1)
    time.sleep(600)


def flood_both(size):
    children = []
    for stream in (1, 2):
        if (child := os.fork()) == 0:
            flood(stream, 4096, size)
            os._exit(0)
        children.append(child)
    for child in children:
        os.waitpid(child, 0)


# Representative use

def example(_):
    """Read, change and test the repository's example application."""
    folder = WORKSPACE / "example"
    shutil.copytree(INPUT / "example", folder)
    source = folder / "document_store.py"
    text = source.read_text()
    changed = text.replace("min(65536, ", "min(32768 * 2, ")
    source.write_text(changed)
    done = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s", str(folder)],
                          capture_output=True, text=True, cwd=folder)
    tests = re.search(r"Ran (\d+) tests", done.stderr)
    return {"changed": changed != text, "status": done.returncode, "tests": int(tests[1]) if tests else 0}


# Protocol cases of IPC-20

def nothing(_):
    raise SystemExit(0)


def orphan(_):
    """A child keeps stdout open after this process has ended."""
    if os.fork() == 0:
        time.sleep(600)
    return {}


PLAIN = {function.__name__: function for function in (
    find_canary, environment, sdk_search, network, reach, hooks, files, work, verify, descend, keep_forking, burn,
    rest, memory, workspace, places, processes, threads, close_stdout, flood_both, example, nothing, orphan)}


def main():
    # The first thing: a descriptor that was passed on would be here. The last one is the listing itself.
    descriptors = sorted(int(name) for name in os.listdir("/proc/self/fd"))[:-1]
    if sys.argv[1:] == ["deaf"]:  # LIM-05: never reads stdin.
        time.sleep(600)
    if sys.argv[1:] == ["hooks"]:
        run_hooks()
    request = read_request()
    name, _, size = request["params"]["operation"].partition(":")
    if name == "leak+":  # CRED-08: print the canary from the input everywhere.
        for stream in (2, 1):
            os.write(stream, (INPUT / "canary").read_bytes() + b"\n")
        return os.read(0, 1) and None
    if name == "pass on":  # LIM-08: hand over a document as it is.
        return answer(request, (INPUT / "canary").read_bytes())
    if name.endswith("+"):  # Stay until stdin is closed, so that the host can look around.
        answer(request, PLAIN[name[:-1]](0))
        return os.read(0, 1) and None
    if name == "ping":
        return answer(request, {})
    if name == "descriptors":
        return answer(request, descriptors)
    if name == "end of input":
        return answer(request, os.read(0, 1) == b"")
    if name == "error":  # CRED-08 again, in an error.
        words = (INPUT / "canary").read_text()
        data = {"protocol": request["params"]["protocol"]}
        print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "error": {"code": 1, "message": words, "data": data}}))
        return None
    if name == "output":
        rest_of_it = int(size) - len(padded(request))
        flood(2, 4096, rest_of_it)
        return os.write(1, padded(request)) and None
    if name in ("tiny", "huge"):
        stream, size = size.split(":")
        return flood(int(stream), 64 if name == "tiny" else 4 << 20, int(size))
    return answer(request, PLAIN[name](int(size or 0)))


def padded(request):
    result = {"protocol": request["params"]["protocol"], "output": ""}
    message = {"jsonrpc": "2.0", "id": request["id"], "result": result}
    return json.dumps(message).encode()


if __name__ == "__main__":
    main()
