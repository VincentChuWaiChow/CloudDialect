"""Throwaway prototype of the exchange in .kiro/specs/execution-isolation/decisions/UD-2-ipc.md.

It shows whether the rules work and is never the engine. The worker is an ordinary process with
YOUR rights: run only the harmless programs of test_ipc_prototype.py. Linux only.
"""

import binascii
import ctypes
from dataclasses import dataclass, field
import json
import os
import re
import selectors
import signal
import subprocess
import threading
import time
import uuid


PROTOCOL = "clouddialect-worker/1"
METHODS = ("worker.execute", "worker.verify")
ERROR_CODES = (-32600, -32601, -32602, -32603, 1)
CLEANUP_SECONDS = 15
PR_SET_CHILD_SUBREAPER = 36
# A whole string, also one that never ends, or a bracket outside of strings. Reading each character
# once is what keeps the time linear.
TOKENS = re.compile(r'"[^"\\]*+(?:\\.[^"\\]*+)*+(?:"|\\?\Z)|[\[{}]', re.DOTALL)


class Rejected(Exception):
    """The answer breaks a rule. The text is one of a few fixed words, never worker text."""


@dataclass
class Budget:
    """What worker and verifier of one run share."""

    output: int = 1024 * 1024
    seconds: float = 30
    deadline: float = field(init=False)

    def __post_init__(self):
        self.deadline = time.monotonic() + self.seconds


@dataclass(frozen=True)
class Outcome:
    state: str
    detail: str = ""
    output: bytes | None = None


def write_request(method, operation, request_id):
    if method not in METHODS or not 1 <= len(operation) <= 128:
        raise ValueError("method or operation")
    params = {"protocol": PROTOCOL, "operation": operation}
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}


def unique(pairs):
    members = dict(pairs)
    if len(members) != len(pairs):
        raise Rejected("duplicate member")
    return members


def no_constant(_):
    raise Rejected("json")


def read_answer(raw, request_id):
    """Return the output, or None if the worker reports an error. Raise Rejected for all else."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Rejected("encoding") from None
    depth = 0
    for token in TOKENS.finditer(text):
        first = token[0][0]
        depth += {"{": 1, "}": -1}.get(first, 0)
        if first == "[" or depth > 3:
            raise Rejected("nesting")
    try:
        message = json.loads(text, object_pairs_hook=unique, parse_constant=no_constant)
    except ValueError:
        raise Rejected("json") from None

    message = message if isinstance(message, dict) else {}
    result, error = message.get("result"), message.get("error")
    holder = result if "result" in message else error.get("data") if isinstance(error, dict) else None
    if not isinstance(holder, dict) or holder.get("protocol") != PROTOCOL:
        raise Rejected("protocol")
    if message.get("id") != request_id:
        raise Rejected("id")
    if message.get("jsonrpc") != "2.0":
        raise Rejected("shape")
    if message.keys() == {"jsonrpc", "id", "result"} and holder.keys() == {"protocol", "output"}:
        try:
            return binascii.a2b_base64(holder["output"], strict_mode=True)
        except (TypeError, ValueError):
            raise Rejected("shape") from None
    if message.keys() == {"jsonrpc", "id", "error"} and error.keys() == {"code", "message", "data"}:
        code, words = error["code"], error["message"]
        # In Python 1 == 1.0 == True, so the type has to be checked too.
        if type(code) is int and code in ERROR_CODES and isinstance(words, str) and len(words) <= 64:
            if holder.keys() == {"protocol"} and not re.search("[\ud800-\udfff]", words):
                return None
    raise Rejected("shape")


def stop_group(process, deadline):
    """Kill the process group. True if nothing of it is left before the deadline.

    A process that starts its own session escapes from this. The cgroup of UD-1 has to catch it.
    """
    while time.monotonic() < deadline:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            return True
        process.poll()
        try:
            while os.waitpid(-process.pid, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            pass
        time.sleep(0.002)
    return False


def exchange(command, request, request_id, budget, cancelled=None, stop=stop_group):
    cancelled = cancelled or threading.Event()
    # Orphans of the worker come to this process, which reaps them; process 1 of a container may not.
    ctypes.CDLL(None).prctl(PR_SET_CHILD_SUBREAPER, 1)
    pipe = subprocess.PIPE
    process = subprocess.Popen(command, stdin=pipe, stdout=pipe, stderr=pipe, env={}, bufsize=0, start_new_session=True)
    ended = os.pidfd_open(process.pid)
    for stream in (process.stdin, process.stdout, process.stderr):
        os.set_blocking(stream.fileno(), False)
    answer, order, status, clean, deadline = bytearray(), None, None, None, budget.deadline

    with selectors.DefaultSelector() as waiting, process.stdin, process.stdout, process.stderr:
        waiting.register(process.stdin, selectors.EVENT_WRITE)
        waiting.register(process.stdout, selectors.EVENT_READ)
        waiting.register(process.stderr, selectors.EVENT_READ)
        waiting.register(ended, selectors.EVENT_READ)
        while waiting.get_map() and order is None:
            if cancelled.is_set():
                order = Outcome("cancelled")
            elif time.monotonic() >= deadline:
                # After the end of the program, only a process that survived the stop keeps a stream open.
                clean = None if status is None else False
                order = Outcome("[BUDGET_EXHAUSTED]", "wall clock")
            for key, _ in waiting.select(0.05) if order is None else ():
                if key.fileobj == ended:
                    status = process.wait()
                    waiting.unregister(ended)
                    # The answer may still be in the pipe; end of file comes when all writers are gone.
                    deadline = time.monotonic() + CLEANUP_SECONDS
                    clean = stop(process, deadline)
                elif key.fileobj is process.stdin:
                    try:
                        request = request[os.write(key.fd, request) :]
                    except BrokenPipeError:
                        order = Outcome("[PROTOCOL_VIOLATION]", "request not written")
                    if order or not request:
                        waiting.unregister(process.stdin)
                        process.stdin.close()
                else:
                    data = os.read(key.fd, max(1, min(65536, budget.output + 1)))
                    budget.output -= len(data)
                    if not data:
                        waiting.unregister(key.fileobj)
                    elif budget.output < 0:
                        order = Outcome("[BUDGET_EXHAUSTED]", "output")
                    elif key.fileobj is process.stdout:
                        answer += data
                if order:
                    break
    if clean is None:
        clean = stop(process, time.monotonic() + CLEANUP_SECONDS)
    os.close(ended)

    if not clean:
        return Outcome("[CLEANUP_UNCONFIRMED]")
    if order or cancelled.is_set():
        return order or Outcome("cancelled")
    if status != 0:
        return Outcome("failed", "exit status")
    try:
        output = read_answer(bytes(answer), request_id)
    except Rejected as error:
        return Outcome("[PROTOCOL_VIOLATION]", str(error))
    return Outcome("failed", "reported by the worker") if output is None else Outcome("result", output=output)


def execute(images, image, method, operation, budget, **options):
    """`images` is the operator's list: digest of an image -> its protocol version and command."""
    protocol, command = images.get(image, (None, None))
    if protocol != PROTOCOL:
        return Outcome("not started", "protocol")
    request_id = str(uuid.uuid4())
    try:
        request = write_request(method, operation, request_id)
    except ValueError:
        return Outcome("not started", "request")
    return exchange(command, json.dumps(request).encode(), request_id, budget, **options)
