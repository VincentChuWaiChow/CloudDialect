"""Draft-document consistency only; never launches a worker or grants authority.

Requires the already-installed developer tool `jsonschema`; no dependency is
installed or fetched. This is not a production parser, broker or qualification.
"""

import copy
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import unittest

from jsonschema import Draft202012Validator


SPEC = Path(__file__).resolve().parents[3] / ".kiro/specs/execution-isolation"
GATES = ("UD-1-isolation", "UD-2-ipc", "UD-3-credentials", "UD-4-persistence", "UD-5-budgets", "BG-01-upstream")
CLOSED = {"UD-5-budgets"}  # By the owner, on 2027-01-02.
# Parts of designs that were replaced on 2026-12-28.
REPLACED = re.compile(
    r"firecracker|worker\.hello|core\.tool|worker\.cancel|CredentialUseHandle|authorize_use"
    r"|technology unresolved|mechanism not selected|backend and retention undefined",
    re.IGNORECASE,
)


def read(path):
    return (SPEC / path).read_text()


def active(text):
    """Text without what is marked as history."""
    text = re.split(r"^(?:Superseded:|## History$)", text, maxsplit=1, flags=re.MULTILINE)[0]
    return "\n".join(line for line in text.splitlines() if "/blob/" not in line)


def anchors(text):
    found = set(re.findall(r'<a id="([^"]+)">', text))
    for heading in re.findall(r"^#{1,6} (.+)$", re.sub(r"```.*?```", "", text, flags=re.DOTALL), re.MULTILINE):
        heading = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).lower()
        found.add(re.sub(r"[^\w\- ]", "", heading).replace(" ", "-"))
    return found


def cases(text):
    """Case IDs in a text; "ISO-00 to ISO-09" stands for all ten."""
    found = set(re.findall(r"\b(?:ISO|LIM|IPC|CRED|STORE)-\d\d\b", text))
    for name, first, last in re.findall(r"\b([A-Z]+)-(\d\d) to \1-(\d\d)\b", text):
        found |= {f"{name}-{number:02}" for number in range(int(first), int(last) + 1)}
    return found


def proposal(path, name):
    text = (SPEC / path).read_text()
    blocks = re.findall(
        rf"<!-- offline-proposal: {re.escape(name)} -->\s*```json\n(.*?)\n```",
        text,
        re.DOTALL,
    )
    if len(blocks) != 1:
        raise AssertionError(f"expected one {name} JSON block, got {len(blocks)}")
    return json.loads(blocks[0])


class OfflineProposalTests(unittest.TestCase):
    def test_handoff_does_not_reintroduce_raw_diagnostic_retention(self):
        handoff = (SPEC / "decisions/BG-01-upstream.md").read_text()
        self.assertNotIn("retain locally under policy", handoff)
        self.assertIn("raw descriptions are transient-only", handoff)

    def test_ipc_schema_and_examples(self):
        schema = proposal("decisions/UD-2-ipc.md", "ipc-schema")
        # The artifact grader is offline: do not allow an edited reference to
        # turn schema validation into an implicit documentation/network fetch.
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        pending = [schema]
        while pending:
            node = pending.pop()
            if isinstance(node, dict):
                for keyword in ("$ref", "$dynamicRef"):
                    if keyword in node:
                        self.assertTrue(node[keyword].startswith("#/"), "external schema reference")
                pending.extend(node.values())
            elif isinstance(node, list):
                pending.extend(node)
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        cases = proposal("qualification/ipc-cases.md", "ipc-vectors")
        self.assertTrue(cases, "empty schema coverage is not evidence")
        self.assertEqual(len(cases), len({case["id"] for case in cases}))
        self.assertEqual({case["valid"] for case in cases}, {True, False})
        methods = set()
        for case in cases:
            with self.subTest(case=case["id"]):
                self.assertEqual(validator.is_valid(case["message"]), case["valid"])
                if case["valid"] and "method" in case["message"]:
                    methods.add(case["message"]["method"])
                    extra = copy.deepcopy(case["message"])
                    extra["accept"] = True
                    self.assertFalse(validator.is_valid(extra), "unknown authority field")
                    extra = copy.deepcopy(case["message"])
                    extra["id"] = None
                    self.assertFalse(validator.is_valid(extra), "null request ID")
        self.assertEqual(methods, {"worker.execute", "worker.verify"})

    def test_numbered_tasks_stay_open_and_only_the_owner_closed_a_gate(self):
        tasks = (SPEC / "tasks.md").read_text()
        self.assertFalse(re.search(r"^\s*- \[[xX]\] \d+\.", tasks, re.MULTILINE))
        self.assertEqual(len(re.findall(r"^  - \[ \] \d+\.\d+ TASK-\d+", tasks, re.MULTILINE)), 21)
        for gate in GATES:
            with self.subTest(gate=gate):
                status = "CLOSED by the owner on 2027-01-02" if gate in CLOSED else "OPEN"
                self.assertTrue(read(f"decisions/{gate}.md").split("\n\n", 2)[1].startswith(f"Status: **{status}**."))
        self.assertEqual(re.findall(r"^\*\*Evidence status:\*\* (.*)$", read("requirements.md"), re.MULTILINE), ["`MISSING`"] * 10)

    def test_replaced_designs_only_appear_as_history(self):
        for path in sorted(SPEC.rglob("*.md")):
            name = path.relative_to(SPEC).as_posix()
            if name in ("decisions/README.md", "analysis.md"):
                continue  # The register names what was not chosen; the analysis is history.
            text = active(path.read_text())
            text = re.sub(r"<!-- offline-proposal: ipc-vectors -->.*?```\n", "", text, flags=re.DOTALL)
            with self.subTest(file=name):
                self.assertEqual(REPLACED.findall(text), [])

    def test_ceilings_agree_and_are_the_approved_limits(self):
        record = json.loads(read("qualification/budget-measurements.json"))
        ceilings = record["experimental_ceilings"]
        approved = record["approved_limits"]
        self.assertEqual({name: approved[name] for name in ceilings if name in approved},
                         {name: value for name, value in ceilings.items() if name not in ("purpose", "accepted_by_owner_on")})
        rows = dict(re.findall(r"^\| ([\w ]+?) \| ([^|]+?) \|", read("decisions/UD-5-budgets.md"), re.MULTILINE))
        mib = 1024 * 1024
        self.assertEqual(ceilings["swap_bytes"], 0)
        self.assertEqual(rows["CPU speed"], f"{ceilings['cpu_bandwidth_cpus']} CPU")
        self.assertEqual(rows["Memory"], f"{ceilings['memory_bytes'] // (1024 * mib)} GiB, no swap")
        self.assertEqual(rows["Host tasks"], str(ceilings["host_tasks"]))
        self.assertEqual(rows["Wall clock"], f"{ceilings['wall_clock_seconds']} s")
        self.assertEqual(rows["Workspace"], f"{ceilings['workspace_bytes'] // mib} MiB")
        self.assertEqual(rows["Output"], f"{ceilings['output_bytes'] // mib} MiB")
        self.assertEqual(rows["Attempts"], str(ceilings["attempts"]))
        self.assertEqual(rows["Cleanup"], f"{ceilings['cleanup_seconds']} s")
        self.assertIn(
            f"{ceilings['cpu_bandwidth_cpus']} CPU, {ceilings['memory_bytes'] // (1024 * mib)} GiB memory, "
            f"{ceilings['host_tasks']} host tasks (gVisor's own count too), {ceilings['wall_clock_seconds']} seconds, "
            f"{ceilings['workspace_bytes'] // mib} MiB workspace, {ceilings['output_bytes'] // mib} MiB output, "
            f"{ceilings['attempts']} attempt, {ceilings['cleanup_seconds']} seconds to clean up",
            read("decisions/README.md"),
        )
        # CPU time must be able to run out before the wall clock does.
        cpu_time = approved["cpu_time_seconds"]
        self.assertLess(cpu_time, ceilings["cpu_bandwidth_cpus"] * ceilings["wall_clock_seconds"])
        self.assertEqual(rows["CPU time"], f"{cpu_time} s")
        self.assertIn(f"{cpu_time} seconds of CPU time", read("decisions/README.md"))

    def test_measurements_are_what_the_reports_say(self):
        record = json.loads(read("qualification/budget-measurements.json"))
        reports = [json.loads((SPEC.parents[2] / path).read_text()) for path in record["reports"]]
        self.assertEqual([len(set(record["reports"])), len({json.dumps(report) for report in reports})], [3, 3])
        environment = record["environment"]
        taken = {}
        for report in reports:
            self.assertEqual(report["revision"], record["revision"])
            self.assertEqual([report["host"]["KernelVersion"], report["host"]["ServerVersion"], report["image"],
                              report["gvisor"]["sha512"], report["runner image"]],
                             [environment[name] for name in (
                                 "kernel", "docker", "image_digest", "runsc_sha512", "runner_image")])
            self.assertEqual(set(report["results"].values()), {"PASS"})
            for workload, found in report["samples"].items():
                self.assertEqual([sample["broken rules"] for sample in found["samples"]], [[]] * 30)
                taken.setdefault(workload, []).extend(sample["use"] for sample in found["samples"])
        crossed = {"CPU time": ("cpu usage_usec", 20_000_000), "output": ("output", 1024 * 1024),
                   "wall clock": ("wall_ns", 30_000_000_000)}
        wanted = {}
        for workload, uses in taken.items():
            metrics = {
                "cpu_time": [use["cpu usage_usec"] for use in uses],
                "memory_peak": [use["memory.peak"] for use in uses],
                "host_tasks_peak": [use["pids.peak"] for use in uses],
                "wall_clock": [use["wall_ns"] for use in uses],
                "output": [use["output"] for use in uses],
                "sample_gap": [round(use["largest gap between samples"] * 1e9) for use in uses],
                "cleanup": [round(use["cleanup seconds"] * 1e9) for use in uses],
            }
            if all(use["order"] for use in uses):
                metrics["stop_delay"] = [round(use["order"]["seconds from crossing to order"] * 1e9) for use in uses]
                name, limit = crossed[uses[0]["order"]["reason"]]
                metrics["overshoot"] = [use[name] - limit for use in uses]
            wanted[workload] = {name: {
                "count": len(values), "median": statistics.median(values),
                "p95": sorted(values)[math.ceil(0.95 * len(values)) - 1], "maximum": max(values),
            } for name, values in metrics.items()}
        self.assertEqual({entry["workload"]: entry["metrics"] for entry in record["measurements"]}, wanted)
        self.assertIn(environment["runsc_version"].removeprefix("release-"), reports[0]["gvisor"]["archive"])

    def test_results_in_the_text_are_the_measured_ones(self):
        record, text = json.loads(read("qualification/budget-measurements.json")), read("decisions/UD-5-budgets.md")
        found = {entry["workload"]: entry["metrics"] for entry in record["measurements"]}
        ceilings = record["experimental_ceilings"]
        for name, metric, scale, form, ceiling, shown in (
            ("CPU time", "cpu_time", 1e6, "{:.2f} s", record["approved_limits"]["cpu_time_seconds"], "20 s"),
            ("memory", "memory_peak", 1e6, "{:.0f} MB", ceilings["memory_bytes"] / 1e6, "1,074 MB"),
            ("host tasks", "host_tasks_peak", 1, "{:.0f}", ceilings["host_tasks"], "256"),
            ("wall clock", "wall_clock", 1e9, "{:.2f} s", ceilings["wall_clock_seconds"], "30 s"),
        ):
            used = found["W1"][metric]
            cells = [form.format(used[column] / scale) for column in ("median", "p95", "maximum")]
            margin = ceiling / (used["maximum"] / scale)
            self.assertIn(f"| W1 {name} | {' | '.join(cells)} | {shown} | {margin:.1f} |", text)
        for name, row, scale, delay, unit in (
            ("CPU time", "CPU time, 20 s", 1e6, "{:.0f}", "s"), ("wall clock", "Wall clock, 30 s", 1e9, "{:.0f}", "s"),
            ("output", "Output, 1 MiB", 1024 * 1024, "{:.1f}", "MiB"),
        ):
            used = found[f"W2, {name}, beyond"]
            self.assertIn(f"| {row} | {delay.format(used['stop_delay']['maximum'] / 1e6)} ms | "
                          f"{used['overshoot']['maximum'] / scale:.2f} {unit}", text)
        gap, cleanup = (max(metrics[name]["maximum"] for metrics in found.values()) for name in ("sample_gap", "cleanup"))
        self.assertIn(f"Cleanup took at most {cleanup / 1e9:.2f} s, and samples were at most {gap / 1e6:.0f} ms", text)

    def test_only_what_the_owner_approved_is_recorded(self):
        """The limits of version 1, the reports about them with three tolerances, and no other gate."""
        record, text = json.loads(read("qualification/budget-measurements.json")), read("decisions/UD-5-budgets.md")
        self.assertEqual(list(record), [
            "artifact_kind", "status", "experimental_ceilings", "approved_limits", "approved_tolerances",
            "not_approved_separately", "accepted_reports", "environment", "workloads", "metrics", "not_measured",
            "revision", "reports", "measurements"])
        self.assertEqual(record["status"],
                         "MEASURED_ONCE_ON_THREE_HOSTED_RUNNERS; limits of version 1 approved, reports accepted, gate closed")
        limits = {name: value for name, value in record["experimental_ceilings"].items()
                  if name not in ("purpose", "accepted_by_owner_on")}
        self.assertEqual(record["approved_limits"], limits | {
            "for": "version 1", "approved_by_owner_on": "2027-01-02", "cpu_time_seconds": 20,
            "input_bytes": 32 * 1024 * 1024, "input_files": 10_000,
            "test_program_bytes": 32 * 1024 * 1024, "test_program_files": 10_000})
        self.assertEqual(record["accepted_reports"], {
            "accepted_by_owner_on": "2027-01-02", "limit tests": ["run-53241722633", "run-53255216339"],
            "measurements": [f"run-53244213131-runner-{runner}" for runner in (1, 2, 3)]})
        self.assertEqual(record["approved_tolerances"], {
            "approved_by_owner_on": "2027-01-02", "memory_ratio": 0.01, "order_to_stop_seconds": 0.5,
            "sample_gap_seconds": 0.1})
        self.assertEqual(record["not_approved_separately"], {
            "single workspace in LIM-06": "memory of the run below 160 MiB",
            "CPU speed": "1 ms per CPU in each period of 100 ms"})
        for name in (*record["accepted_reports"]["limit tests"], *record["accepted_reports"]["measurements"]):
            used = json.loads((SPEC.parents[2] / f".workflow/gvisor-experiment/{name}.json").read_text())[
                "proposed, not approved ceilings"]
            self.assertEqual([used["memory tolerance"], used["order within"], used["largest sample gap"]],
                             [0.01, 0.5, 0.1])
        approvals = re.findall(r"[^.|]*(?:\b(?:approved|accepted) by the owner|\bowner (?:\w+ ){0,2}(?:approved|accepted))[^.|]*",
                               text, re.IGNORECASE)
        self.assertEqual([" ".join(approval.split()) for approval in approvals], [
            "Its ceiling is **32 MiB and 10,000 files**, approved by the owner on 2027-01-02; a larger project is "
            "refused before launch",
            "The admitted test programs, which only the verifier gets, have the same ceiling, counted separately: "
            "**32 MiB and 10,000 files**, approved by the owner on 2027-01-02",
            "- The owner accepted the 1 %, 500 ms and 100 ms on 2027-01-02, together with the reports",
            "**Approved by the owner on 2027-01-02:** the ceilings above, 20 s of CPU time included, are the limits of "
            "version 1",
            "## Closure The gate closes when the measurements exist and the owner has approved real limits with a stated "
            "margin above the W1 maximum and ceilings for the input and for the verifier's test programs, and has "
            "accepted the reports",
            "** On 2027-01-02 the owner accepted the reports of LIM-00 to LIM-08 and of the measurements, after approving "
            "the limits and ceilings on the same day"])
        flat = " ".join(text.split())
        for stated in (
            "Status: **CLOSED by the owner on 2027-01-02**.",
            "The owner accepted the 1 %, 500 ms and 100 ms on 2027-01-02, together with the reports.",
            "Two more were used in the runs and weren't named in that question", "That bound is weak.",
            "The other gates stay open, also for the cases that ran in the same runs.",
            "The ceiling for both is reasoning, not a measurement",
            "**How to count** is our reading and not part of these approvals.",
            "The input is the admitted files of the project, and the test programs are the admitted protected suite, also "
            "when a request only verifies. The candidate belongs to neither.",
            "Every name below the root counts as a file, also directories, links and further names of the same file, "
            "and links aren't followed. Exactly 32 MiB or 10,000 is admitted. Too much of either is refused before any "
            "container starts, so that no run ends for it halfway. The refusal is `[BUDGET_EXHAUSTED]`.",
        ):
            self.assertIn(stated, flat)
        peaks = {name: [json.loads((SPEC.parents[2] / f".workflow/gvisor-experiment/{run}.json").read_text())[
            "samples"][f"LIM-06, {name}"]["memory.peak"] / 1024 / 1024 for run in record["accepted_reports"]["limit tests"]]
            for name in ("every place", "workspace, reached", "workspace, beyond")}
        full = peaks["workspace, reached"] + peaks["workspace, beyond"]
        self.assertIn("peaked at {:.1f} and {:.1f} MiB, and runs that only fill the workspace at {:.1f} to {:.1f} MiB. "
                      "Another 64 MiB would end between {:.0f} and {:.0f} MiB".format(
                          *peaks["every place"], min(full), max(full), min(full) + 64, max(full) + 64), flat)
        for gate in set(GATES) - CLOSED - {"BG-01-upstream"}:
            self.assertEqual(re.findall(r"\baccepted by the owner|\bowner (?:\w+ ){0,2}accepted",
                                        read(f"decisions/{gate}.md").split("\n\n", 2)[1], re.IGNORECASE), [])
        register = read("decisions/README.md")
        self.assertEqual(register.count("the report waits for the owner |"), 2)
        self.assertEqual(re.findall(
            r"[^.|\n]*(?:\baccepted by the owner|\bowner (?:\w+ ){0,2}accepted)[^.|\n]*", register, re.IGNORECASE), [
            "**The owner accepted all five on 2026-12-28",
            "A gate closes when its cases have passed **and** the owner has accepted the report"])
        self.assertIn("with 20 seconds of CPU time. Input and test programs: 32 MiB and 10,000 files each. |", register)
        self.assertIn("CLOSED by the owner on 2027-01-02, [reports accepted](UD-5-budgets.md#closure) |", register)

    def test_runs_in_the_text_are_what_the_reports_say(self):
        plan = read("qualification/isolation-plan.md")
        for run in ("53241722633", "53255216339"):
            report = json.loads((SPEC.parents[2] / f".workflow/gvisor-experiment/run-{run}.json").read_text())
            self.assertEqual(set(report["results"].values()), {"PASS"})
            self.assertTrue(all(check["passed"] for check in report["checks"]))
            row = re.search(rf"^\| [\d-]+, \[run {run}\].*$", plan, re.MULTILINE).group()
            self.assertIn(f"| `{report['revision'][:7]}` | Every case **passed**", row)
            self.assertIn(f"{len(report['results'])} results, {len(report['checks'])} checks", row)
        uses = [use for use in report["samples"].values() if isinstance(use, dict) and "wall_ns" in use]
        delay = max(use["order"]["seconds from crossing to order"] for use in uses if use["order"])
        self.assertIn(f"The latest order to kill came {delay * 1000:.0f} ms after crossing,\ncleanup took at most "
                      f"{max(use['cleanup seconds'] for use in uses) * 1000:.0f} ms, and output reached at most "
                      f"{max(use['output'] for use in uses) / 1024 / 1024:.2f} MiB.", plan)
        self.assertIn(f"Linux {report['host']['KernelVersion']}", plan)

    def test_numbers_stated_twice_agree(self):
        register = read("decisions/README.md")
        self.assertIn("deleted 30 days after it ends, its audit log after 180", register)
        stored = read("decisions/UD-4-persistence.md").split("## What is stored", 1)[1].split("\n## ", 1)[0]
        kept = re.findall(r"^\| [^|]+ \| (File|Database) \| (\d+) days after the run ends \|$", stored, re.MULTILINE)
        self.assertEqual(set(kept), {("File", "30"), ("Database", "180")})
        limits = dict(re.findall(r"^\| `([\w.]+)` \| (\d+) characters \|$", read("decisions/UD-2-ipc.md"), re.MULTILINE))
        messages = proposal("decisions/UD-2-ipc.md", "ipc-schema")["$defs"]
        operation = messages["request"]["properties"]["params"]["properties"]["operation"]
        message = messages["failure"]["properties"]["error"]["properties"]["message"]
        self.assertEqual(limits, {"operation": str(operation["maxLength"]), "error.message": str(message["maxLength"])})

    def test_every_gate_names_existing_cases(self):
        defined = set()
        for path in (SPEC / "qualification").glob("*.md"):
            defined |= set(re.findall(r"^\| ((?:ISO|LIM|IPC|CRED|STORE)-\d\d)\b", path.read_text(), re.MULTILINE))
        register = read("decisions/README.md")
        matrix = register.split("## When a gate closes", 1)[1].split("\n## ", 1)[0]
        self.assertEqual(cases(matrix), defined)
        for gate in GATES:
            row = [line for line in matrix.splitlines() if re.match(rf"\| \[?{gate[:5].rstrip('-')}\b", line)]
            with self.subTest(gate=gate):
                self.assertEqual(len(row), 1)
                self.assertRegex(row[0], rf"\| {'CLOSED' if gate in CLOSED else 'OPEN'}\b[^|]*\|$")
                if gate == "BG-01-upstream":
                    continue
                # Register, record and task must name the same requirements and cases.
                task = re.search(rf"^  - \[ \] 1\.{gate[3]} (.*?)(?=^  - \[)", read("tasks.md"), re.DOTALL | re.MULTILINE).group(1)
                wanted = re.findall(r"REQ-\d+", row[0])
                self.assertEqual(re.findall(r"REQ-\d+", read(f"decisions/{gate}.md").split("\n\n", 2)[1]), wanted)
                self.assertEqual(re.findall(r"REQ-\d+", task), wanted)
                self.assertEqual(cases(task.split("- Tests:", 1)[1].split("\n", 1)[0]), cases(row[0]))
                if gate == "UD-1-isolation":
                    closure = read(f"decisions/{gate}.md").split("## Closure", 1)[1].split("\n2. ", 1)[0]
                    self.assertEqual(cases(closure), cases(row[0]))
        # The engine has to pass every case again, and each one belongs to exactly one task.
        engine = read("tasks.md").split("- [ ] 2. ", 1)[1].split("## Notes", 1)[0]
        named = [case for line in re.findall(r"^    - Tests: (.*)$", engine, re.MULTILINE) for case in cases(line)]
        self.assertEqual(sorted(named), sorted(defined))
        for path in SPEC.rglob("*.md"):
            with self.subTest(file=path.name):
                self.assertLessEqual(cases(path.read_text()), defined)

    def test_criteria_are_unambiguous_and_covered_by_the_design(self):
        coverage = read("design.md").split("### Criterion-to-design coverage", 1)[1].split("\n## ", 1)[0]
        covered = re.findall(r"\b\d+\.\d+\b", "".join(re.findall(r"^\| REQ-\d+ \|([^|]+)\|", coverage, re.MULTILINE)))
        criteria, texts = [], []
        for number, body in re.findall(
            r"^### Requirement (\d+):.*?#### Acceptance Criteria\n(.*?)(?=^##)", read("requirements.md"), re.DOTALL | re.MULTILINE
        ):
            for item, text in re.findall(r"^(\d+)\. (.+)$", body, re.MULTILINE):
                criteria.append(f"{number}.{item}")
                texts.append(text)
                with self.subTest(criterion=criteria[-1]):
                    self.assertRegex(text, r"^(WHEN|IF|WHILE|WHERE|THE) ")
                    self.assertEqual(len(re.findall(r"\bSHALL\b", text)), 1)
        self.assertEqual(len(criteria), 104)
        self.assertEqual(sorted(covered), sorted(criteria))
        # A criterion changes only on purpose: whoever edits one has to renew this digest too.
        self.assertEqual(
            hashlib.sha256("\n".join(texts).encode()).hexdigest(),
            "845fe7fea2195f2fcc108232fc2783820d378dbed884c2e10b44c936ef7d48be",
        )

    def test_declared_task_dependencies_match_the_graph(self):
        tasks = read("tasks.md")
        graph = tasks.split("Explicit leaf prerequisites", 1)[1].split("```", 2)[1]
        edges = set(re.findall(r"^([\d.]+) → ([\d.]+)$", graph, re.MULTILINE))
        declared, order = set(), []
        for task, body in re.findall(r"^  - \[ \] (\d+\.\d+) TASK(.*?)(?=^  - \[|^- \[|^## )", tasks, re.DOTALL | re.MULTILINE):
            order.append(task)
            line = re.search(r"Dependencies: (.*)$", body, re.MULTILINE).group(1)
            declared |= {(needed, task) for needed in re.findall(r"\b\d+\.\d+\b", line)}
        self.assertEqual(declared, edges)
        # Every edge points forward in the document, so there is no cycle.
        self.assertTrue(all(order.index(needed) < order.index(task) for needed, task in edges))

    def test_relative_links_lead_somewhere(self):
        for path in SPEC.rglob("*.md"):
            for target in re.findall(r"\]\(([^)\s]+)\)", path.read_text()):
                if re.match(r"[a-z]+:", target):
                    continue
                name, _, anchor = target.partition("#")
                full = path.parent / name if name else path
                with self.subTest(file=path.name, link=target):
                    self.assertTrue(full.exists())
                    if anchor and full.suffix == ".md":
                        self.assertIn(anchor, anchors(full.read_text()))


if __name__ == "__main__":
    unittest.main()
