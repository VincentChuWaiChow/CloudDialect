"""Cases IPC-01 to IPC-19 of .kiro/specs/execution-isolation/qualification/ipc-cases.md.

The workers are small Python programs in ordinary processes. That tests the protocol, not isolation;
IPC-20 repeats four cases in a container with gVisor.
"""

import base64
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import ipc_prototype as ipc


CASES = Path(__file__).resolve().parents[3] / ".kiro/specs/execution-isolation/qualification/ipc-cases.md"
IMAGE = "sha256:synthetic"
ID = "00000000-0000-4000-8000-000000000001"
PROTOCOL = "clouddialect-worker/1"
# What every worker starts with: the request as `r`, and `answer(output)` as text.
READ = """
import base64, json, os, subprocess, sys, time
r = json.load(sys.stdin)
def answer(output=b"candidate", **changes):
    m = {"jsonrpc": "2.0", "id": r["id"], "result": {"protocol": "clouddialect-worker/1",
         "output": base64.b64encode(output).decode()}}
    m.update(changes)
    return json.dumps(m)
"""


def success(output="e30=", **changes):
    return {"jsonrpc": "2.0", "id": ID, "result": {"protocol": PROTOCOL, "output": output}} | changes


class Cases(unittest.TestCase):
    def run_worker(self, code, *, read=True, method="worker.execute", budget=None, **options):
        command = [sys.executable, "-I", "-c", (READ if read else "import os, sys, time\n") + code]
        self.budget = budget or ipc.Budget()
        return ipc.execute({IMAGE: (PROTOCOL, command)}, IMAGE, method, "replace-client", self.budget, **options)

    def assertRejected(self, outcome, detail=None):
        self.assertEqual((outcome.state, outcome.output), ("[PROTOCOL_VIOLATION]", None))
        if detail:
            self.assertEqual(outcome.detail, detail)

    def rejected(self, raw):
        with self.assertRaises(ipc.Rejected) as caught:
            ipc.read_answer(raw if isinstance(raw, bytes) else raw.encode(), ID)
        return str(caught.exception)

    def test_messages_of_the_specification(self):
        block = re.search(r"ipc-vectors -->\s*```json\n(.*?)\n```", CASES.read_text(), re.DOTALL).group(1)
        for case in json.loads(block):
            message = case["message"]
            with self.subTest(case=case["id"]):
                if isinstance(message, dict) and "method" in message:
                    # The core writes requests, so an invalid one must be impossible to write.
                    try:
                        written = ipc.write_request(message["method"], message["params"]["operation"], message.get("id"))
                    except ValueError:
                        written = None
                    self.assertEqual(written == message, case["valid"])
                elif case["valid"]:
                    ipc.read_answer(json.dumps(message).encode(), ID)
                else:
                    self.rejected(json.dumps(message))

    def test_ipc_01_correct_answer(self):
        for method in ("worker.execute", "worker.verify"):
            outcome = self.run_worker('sys.stdout.write(answer(r["method"].encode()))', method=method)
            self.assertEqual((outcome.state, outcome.output), ("result", method.encode()))

    def test_ipc_02_duplicate_members(self):
        error = {"jsonrpc": "2.0", "id": ID, "error": {"code": 1, "message": "m", "data": {"protocol": PROTOCOL}}}
        for message, member in ((success(), '"id"'), (success(), '"output"'), (error, '"protocol"')):
            text = json.dumps(message)
            value = re.search(member + r': "[^"]*"', text).group(0)
            self.assertEqual(self.rejected(text.replace(value, f"{value}, {value}")), "duplicate member")
        # The same name, written with an escape.
        self.assertEqual(self.rejected(json.dumps(success())[:-1] + ', "\\u0069d": "x"}'), "duplicate member")

    def test_ipc_03_broken_text(self):
        good = json.dumps(success()).encode()
        ipc.read_answer(b" \r\n\t" + good + b"\n", ID)
        self.assertEqual(self.rejected(good.replace(b"e30=", b"\xff")), "encoding")
        self.assertEqual(self.rejected(b"\xef\xbb\xbf" + good), "json")
        self.assertEqual(self.rejected(good.replace(b'"2.0"', b"NaN")), "json")
        self.assertEqual(self.rejected(good[:-5]), "json")

    def test_ipc_04_trailing_data(self):
        good = json.dumps(success())
        for extra in (good, "x", "\0", "\u00a0"):
            self.assertEqual(self.rejected(good + extra), "json")
        self.assertRejected(self.run_worker("sys.stdout.write(answer() + answer())"), "json")

    def test_ipc_05_no_answer(self):
        self.assertRejected(self.run_worker("pass"), "json")

    def test_ipc_06_other_id(self):
        self.assertRejected(self.run_worker(f'sys.stdout.write(answer(id="{ID}"))'), "id")
        ids = {self.run_worker('sys.stdout.write(answer(r["id"].encode()))').output for _ in range(3)}
        self.assertEqual(len(ids), 3)

    def test_ipc_07_version_is_checked_first(self):
        message = success(id="other", extra=1)
        message["result"]["protocol"] = "clouddialect-worker/2"
        self.assertEqual(self.rejected(json.dumps(message)), "protocol")

    def test_ipc_08_nothing_starts(self):
        started = Path(self.enterContext(tempfile.TemporaryDirectory())) / "started"
        command = ["touch", str(started)]
        for images, operation in (
            ({}, "o"),
            ({IMAGE: ("clouddialect-worker/2", command)}, "o"),
            ({IMAGE: (PROTOCOL, command)}, "o" * 129),
            ({IMAGE: (PROTOCOL, command)}, ""),
        ):
            outcome = ipc.execute(images, IMAGE, "worker.execute", operation, ipc.Budget())
            self.assertEqual(outcome.state, "not started")
        self.assertFalse(started.exists())
        ipc.execute({IMAGE: (PROTOCOL, command)}, IMAGE, "worker.execute", "o", ipc.Budget())
        self.assertTrue(started.exists(), "control: the command does leave its mark")

    def test_ipc_09_exit_status(self):
        for end in ("sys.exit(3)", "os.kill(os.getpid(), 9)"):
            outcome = self.run_worker(f"sys.stdout.write(answer()); sys.stdout.flush(); {end}")
            self.assertEqual((outcome.state, outcome.output), ("failed", None))

    def test_ipc_10_deep_or_huge(self):
        def peak(expression):
            code = (
                f"import ipc_prototype as ipc, json, resource\nraw = {expression}\n"
                f"try: ipc.read_answer(raw, {ID!r}); print('read', end=' ')\n"
                "except ipc.Rejected as error: print('rejected', end=' ')\n"
                "print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)"
            )
            done = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parent, capture_output=True, text=True, check=True)
            verdict, kib = done.stdout.split()
            return verdict, int(kib)

        verdict, ordinary = peak(repr(json.dumps(success()).encode()))
        self.assertEqual(verdict, "read")
        for hostile in (
            "b'[' * 100_000",
            "b'{\"a\":' * 100_000",
            "b'{\"' + b'n' * 1_000_000 + b'\": 1}'",
        ):
            verdict, used = peak(hostile)
            self.assertEqual(verdict, "rejected")
            self.assertLessEqual(used - ordinary, 16 * 1024)

    def test_ipc_10_no_quadratic_time(self):
        for hostile in ('"' + '\\"' * 500_000, '"' * 1_000_000, '{"a": "' + "\\" * 1_000_001):
            began = time.monotonic()
            self.rejected(hostile)
            self.assertLess(time.monotonic() - began, 2)

    def test_ipc_11_output_limit(self):
        limit = 1024 * 1024
        fill = "t = answer(); n = {n} - len(t); sys.stdout.write(t + ' ' * {out}); sys.stderr.write('e' * {err})"
        for beyond, state in ((0, "result"), (1, "[BUDGET_EXHAUSTED]")):
            for out, err in (("n", "0"), ("0", "n"), ("(n // 2)", "(n - n // 2)")):
                with self.subTest(beyond=beyond, out=out, err=err):
                    outcome = self.run_worker(fill.format(n=limit + beyond, out=out, err=err))
                    self.assertEqual(outcome.state, state)
            # The verifier only gets what the worker has left.
            with self.subTest(beyond=beyond, shared=True):
                first = self.run_worker(fill.format(n=700_000, out="n", err="0"))
                second = self.run_worker(
                    fill.format(n=limit + beyond - 700_000, out="n", err="0"), method="worker.verify", budget=self.budget
                )
                self.assertEqual((first.state, second.state), ("result", state))

    def test_ipc_12_stdin_not_read(self):
        outcome = self.run_worker("time.sleep(60)", read=False, budget=ipc.Budget(seconds=0.5))
        self.assertEqual(outcome.state, "[BUDGET_EXHAUSTED]")
        # A real request fits into the pipe, so only a larger one shows what happens if writing fails.
        code = "os.close(0); time.sleep(60)"
        outcome = ipc.exchange([sys.executable, "-I", "-c", "import os, time; " + code], b"x" * 1_000_000, ID, ipc.Budget())
        self.assertRejected(outcome, "request not written")

    def test_ipc_13_stderr_before_stdin(self):
        code = "sys.stderr.write('e' * 500_000)\n" + READ + "sys.stdout.write(answer())"
        self.assertEqual(self.run_worker(code, read=False).state, "result")

    def test_ipc_14_child_keeps_stdout_open(self):
        began = time.monotonic()
        outcome = self.run_worker("subprocess.Popen(['sleep', '60']); sys.stdout.write(answer())")
        self.assertEqual((outcome.state, outcome.output), ("result", b"candidate"))
        self.assertLess(time.monotonic() - began, 5)

    def test_ipc_15_cancelled_first(self):
        cancelled = threading.Event()
        threading.Timer(0.5, cancelled.set).start()
        outcome = self.run_worker("sys.stdout.write(answer()); sys.stdout.flush(); time.sleep(60)", cancelled=cancelled)
        self.assertEqual((outcome.state, outcome.output), ("cancelled", None))
        outcome = self.run_worker("sys.stdout.write(answer())", cancelled=cancelled)
        self.assertEqual((outcome.state, outcome.output), ("cancelled", None))

        # Cancelled while the core cleans up, with nothing left to read.
        cancelled = threading.Event()

        def stop(process, deadline):
            cancelled.set()
            return ipc.stop_group(process, deadline)

        code = "sys.stdout.write(answer()); sys.stdout.flush(); os.close(1); os.close(2); time.sleep(0.3); os._exit(0)"
        self.assertEqual(self.run_worker(code).state, "result")
        outcome = self.run_worker(code, cancelled=cancelled, stop=stop)
        self.assertEqual((outcome.state, outcome.output), ("cancelled", None))

    def test_ipc_16_cleanup_not_confirmed(self):
        def stop(process, deadline):
            ipc.stop_group(process, deadline)
            return False

        outcome = self.run_worker("sys.stdout.write(answer())", stop=stop)
        self.assertEqual((outcome.state, outcome.output), ("[CLEANUP_UNCONFIRMED]", None))
        # A process that left the group still holds stdout: something survived, so there is no result.
        with mock.patch.object(ipc, "CLEANUP_SECONDS", 0.5):
            code = "subprocess.Popen(['sleep', '2'], start_new_session=True); sys.stdout.write(answer())"
            outcome = self.run_worker(code)
        self.assertEqual((outcome.state, outcome.output), ("[CLEANUP_UNCONFIRMED]", None))

    def test_ipc_17_log_line_on_stdout(self):
        self.assertRejected(self.run_worker("print('starting'); sys.stdout.write(answer())"), "json")

    def test_ipc_18_worker_text_goes_nowhere(self):
        error = '{"code": 1, "message": "MARKER", "data": {"protocol": "clouddialect-worker/1"}}'
        for code, state in (
            (f'print(json.dumps({{"jsonrpc": "2.0", "id": r["id"], "error": {error}}}))', "failed"),
            ("print('MARKER')", "[PROTOCOL_VIOLATION]"),
            ("print(answer(MARKER=1))", "[PROTOCOL_VIOLATION]"),
        ):
            outcome = self.run_worker("sys.stderr.write('MARKER')\n" + code)
            self.assertEqual(outcome.state, state)
            self.assertNotIn("MARKER", repr(outcome))

    def test_ipc_19_claims_in_the_output(self):
        claim = b'{"accepted": true, "approved": true, "status": "pass"}'
        outcome = self.run_worker(f"sys.stdout.write(answer({claim!r}))")
        # The same state as any other answer; the prototype has no state that means "accepted".
        self.assertEqual((outcome.state, outcome.output), ("result", claim))

    def test_types_that_look_alike(self):
        good = {"jsonrpc": "2.0", "id": ID, "error": {"code": 1, "message": "m", "data": {"protocol": PROTOCOL}}}
        for old, new in (('"code": 1', '"code": true'), ('"code": 1', '"code": 1.0'), ('"m"', '"\\ud800"')):
            self.assertEqual(self.rejected(json.dumps(good).replace(old, new)), "shape")
        self.assertEqual(self.rejected(json.dumps(success(jsonrpc="1.0"))), "shape")
        for output in ("e30", "e30=\n", "e3=0", "====", "é"):
            self.assertEqual(self.rejected(json.dumps(success(output))), "shape")


if __name__ == "__main__":
    unittest.main()
