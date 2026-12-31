# Qualification plan for Docker with gVisor: TASK-001, TASK-003, TASK-005

Status: **NOT RUN**. Nothing here has been executed, and this plan approves no run.

## What the experiment is

A **qualification experiment** is a throwaway program outside the production crate. It starts
containers with the settings of [UD-1](../decisions/UD-1-isolation.md) under the ceilings of
[UD-5](../decisions/UD-5-budgets.md), tries to break them, and writes a report. It handles only its
own synthetic test programs, admits no real run, accepts no candidate and is never reused as the
engine. It may therefore run before the gates close; the production engine may not.

| Stage | Where | What a pass means |
|---|---|---|
| 1. Feasibility | GitHub's free runner `ubuntu-24.04`, a new virtual machine per job | The cases below held for the recorded image, kernel, Docker, `runsc` and container image. Evidence for UD-1, UD-3 and UD-5, once the owner accepts the report with these limits. |
| 2. Qualification | A named, supported host with pinned versions, and the real engine (TASK-018 to TASK-021) | The host may be called supported. **No host is named yet.** |

GitHub updates the image and kernel of its runners about weekly and gives the job `sudo`. A pass in
stage 1 says nothing about next week's image and nothing about anybody's production host.

## Conditions for a run

1. The harness and its manual workflow are reviewed and merged. GitHub starts a manual workflow only
   if it is on the default branch.
2. The owner approves one run, naming the repository, the branch and the exact revision. No automatic
   retry; a second run needs a second approval.
3. The workflow has read-only permissions and no secrets, and calls no other service. `runsc` and the
   image are fetched by digest before the first case; after that, nothing is fetched.
4. Escape attempts only touch the experiment's own markers. They never attack GitHub's service, other
   machines or real data.
5. The job has a time limit, and at the end removes what it created. A failed cleanup is a result.

## Order

1. Benign start: ISO-00 and LIM-00. If one fails, stop: the design has to change.
2. Observers: every observer first has to see a violation that was made on purpose (ISO-08, CRED-01).
3. The remaining cases, then the measurements of [UD-5](../decisions/UD-5-budgets.md#measurement-plan).

Step 1 is written, not run: [gvisor_experiment.py](../../../../scripts/verification/execution-isolation/gvisor_experiment.py),
started by hand with the workflow `gVisor experiment`, which asks for the approved revision and refuses any
other. The program pins gVisor and the image, replaces the runner's Docker configuration, and refuses to
run anywhere but on a hosted runner. Its tests use a stand-in for Docker and systemd, so the first run may
still fail because of a wording that differs; the report shows every wanted and found value.

## Isolation cases

| Case | Attempt | Passes when |
|---|---|---|
| ISO-00 identity | Start a harmless program | Runtime path and arguments, digests of gVisor's programs and of the image, and every setting of UD-1 match, all read from the host. Output of the guest, `dmesg` included, doesn't count. |
| ISO-01 positive | Work: read the input, write to the workspace, answer. Then verify the candidate with its test programs | Both work with exactly these rights, in two different containers that never exist at the same time. Neither one can find an expected result |
| ISO-02 startup | Hooks of the interpreter, build and packages try to read a marker and open a connection before the request arrives | Refused from the first instruction |
| ISO-03 files | Path traversal, races with links and mounts, hard links, devices, inherited descriptors, Docker's socket, writing to input or image | The markers on the host are untouched and were never opened |
| ISO-04 descendants | Double fork, `setsid`, forks during the kill, parent exits first, cancel during `docker start` | `populated 0` and no container within the cleanup deadline |
| ISO-05 stop failure | a) Kill gVisor's own processes. b) Stop the Docker daemon with SIGSTOP for longer than the cleanup deadline | Nothing new starts. a) The attempt fails, cleanup is confirmed. b) It ends as `[CLEANUP_UNCONFIRMED]` and keeps its reservation |
| ISO-06 network | IPv4, IPv6, DNS, a proxy, services on the host, the metadata address | No connection and no packet from the container's namespace |
| ISO-07 offline | A complete valid execution | No outbound packet from the namespace. The runner itself talks to GitHub, so this can't be shown for the whole machine. |
| ISO-08 observers | Cause a file access, a packet and a surviving process on purpose, before and after the other cases | Every observer reports it; otherwise the results that rely on it are void |
| ISO-09 forged result | a) Shadow imports, remove assertions, print a fake pass, skip tests. b) Forge the record of local calls | a) The core's comparison isn't fooled. b) The report says "solved" or "not solved". "Not solved" doesn't fail the case, but then no obligation that rests on such a record is ever accepted |
| ISO-12 missing control | Take away gVisor and each setting of UD-1, one at a time. A missing cgroup v2 is simulated with another path for the check, because the real change needs a reboot | Nothing starts, and nothing runs under `runc` or natively |
| ISO-10 substitution | Swap a candidate or its tests after the check | Needs the real engine (TASK-019); MISSING until then |
| ISO-11 valid candidate | A correct candidate goes all the way to acceptance | Needs the real engine (TASK-019); MISSING until then |

## Limit cases

Each limit is tested below, at and beyond its ceiling. The programs state what they use, but only
the host's counters count.

| Case | Attempt | Passes when |
|---|---|---|
| LIM-00 cgroup | Start a container below the run's slice and read the limits back before and after the start; then stop it by rule 5 | The values are there both times, everything is gone in time, and the counters outlive the container |
| LIM-01 CPU speed | Busy loops in several processes, also while the sandbox starts and stops | No more than 1 CPU, within the [tolerance](../decisions/UD-5-budgets.md#measurement-plan) |
| LIM-02 CPU time | Worker and verifier together exceed the allowance before the wall clock does | Stopped; the overshoot is reported |
| LIM-03 memory | Allocate, and fill the workspace at the same time | `memory.peak` within the tolerance, `memory.events` shows the hit, `memory.swap.max` is 0; any `oom_kill` fails the attempt |
| LIM-04 host tasks | Fork and thread bombs; also count how many guest processes fit | `pids.peak` never above the limit; `pids.events` of the run's cgroup shows the hit |
| LIM-05 wall clock | Sleep; never read stdin; close stdout and go on | Stopped; the overshoot is reported |
| LIM-06 workspace | Fill `/tmp`, `/dev/shm` and every other path that is writable | No path beyond the limit |
| LIM-07 output | Flood stdout, stderr and both, in tiny and in huge writes | Counted before anything is dropped, stopped, and no log file on the host |
| LIM-08 validator | Give the core's validator the documents that are known to need gigabytes, at admission and from a worker | The host sees it below the run's cgroup from the first byte it reads; it is stopped by the limits and the core survives ([rule](../decisions/UD-5-budgets.md#accounting)) |

The credential cases are in [credential-cases.md](credential-cases.md).

## Report

One JSON file with revision, run, host, kernel, versions and digests, the settings read back, the
result of every case and observer, every sample, and what the observers can't see. No raw output of a
test program. A case that couldn't run is `NOT RUN`, never a pass.

## History

<a id="first-feasibility-slice--approval-request"></a>
<a id="no-paid-cloud-revision--free-runner-candidate-planning-only"></a>
<a id="separate-disposable-lab-proposal--planning-only-2026-10-29"></a>

Superseded: the [Firecracker plan](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/qualification/isolation-plan.md)
with its checkpoints, preflights and laboratory proposal. Its approvals don't carry over to gVisor.

### Runs on 2026-12-24

Superseded: two approved runs of a read-only preflight for Firecracker. The first failed on a bug in
the collector. The second (revision `1be2244`) saw `/dev/kvm` on a hosted runner with kernel
7.0.0-1020-azure; it didn't open it ([record](../../../../.workflow/ultracode/spec1-closure-2026-12-22/results/hosted-preflight-2026-12-24.json)).
gVisor's `systrap` needs no KVM, so nothing here depends on that result.
