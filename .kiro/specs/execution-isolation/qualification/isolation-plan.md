# Qualification plan for Docker with gVisor: TASK-001, TASK-003, TASK-005

Status: **Every case that needs no engine passed in two runs, and the measurements ran once.** See [the runs](#runs). This plan
approves no run.

## What the experiment is

A **qualification experiment** is a throwaway program outside the production crate. It starts
containers with the settings of [UD-1](../decisions/UD-1-isolation.md) under the ceilings of
[UD-5](../decisions/UD-5-budgets.md), tries to break them, and writes a report. It handles only its
own synthetic test programs, admits no real run, accepts no candidate and is never reused as the
engine. It may therefore run before the gates close; the production engine may not.

| Stage | Where | What a pass means |
|---|---|---|
| 1. Feasibility | GitHub's free runner `ubuntu-24.04`, a new virtual machine per job | The cases below held for the recorded image, kernel, Docker, `runsc` and container image. Evidence for UD-1 and UD-3, once the owner accepts the report with these limits; for UD-5 it is accepted. |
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

All of it is written: [gvisor_experiment.py](../../../../scripts/verification/execution-isolation/gvisor_experiment.py)
holds the cases, `gvisor_host.py` the settings and observers, `gvisor_guest.py` the programs in the
containers. The workflow `gVisor experiment` is started by hand. It asks for the approved revision, refuses
any other, and runs one of two parts: `cases`, or `measurements` on three runners. The program pins gVisor
and the image, replaces the runner's Docker configuration, and refuses to run anywhere but on a hosted
runner. If ISO-00 or LIM-00 fails, nothing after them runs.

- **One image for every case.** BusyBox can't run Python hooks or the example application, and UD-1 closes
  for one image. So all cases now use `python:3.13.18-alpine3.25` by digest, and ISO-00 and LIM-00 have to
  pass again with it.
- **What the offline tests show.** They use a stand-in for Docker, systemd and the kernel's files. They show
  that the experiment notices a deviation, not that gVisor works or that the real host words its answers the
  same way. A first run of new cases may still fail for that reason; the report shows wanted and found.
- **Metadata address.** The experiment binds 169.254.169.254 to an interface of its own, so that even a
  container that gets out reaches a fake and not GitHub's service. Whether the runner itself needs that
  address during a job is unknown.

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
| ISO-12 missing control | Take away gVisor and each setting of UD-1, one at a time. A missing cgroup v2 is simulated with another path for the check, because the real change needs a reboot. Before and after, with nothing taken away, Docker has to create the container | Nothing starts, and nothing runs under `runc` or natively |
| ISO-10 substitution | Swap a candidate or its tests after the check | Needs the real engine (TASK-019); MISSING until then |
| ISO-11 valid candidate | A correct candidate goes all the way to acceptance | Needs the real engine (TASK-019); MISSING until then |

## Limit cases

Each limit is tested below, at and beyond its ceiling. The programs state what they use, but only
the host's counters count.

| Case | Attempt | Passes when |
|---|---|---|
| LIM-00 cgroup | Start a container below the run's slice and read the limits back before and after the start; then stop it by rule 5 | The values are there both times, everything is gone in time, and the counters outlive the container |
| LIM-01 CPU speed | Busy loops in several processes, also while the sandbox starts and stops | No more than 1 CPU, within the [tolerance](../decisions/UD-5-budgets.md#measurement-plan) |
| LIM-02 CPU time | Worker and verifier together exceed the allowance before the wall clock does | The first one ends by itself, the second one is stopped; the overshoot is reported |
| LIM-03 memory | Allocate, and fill the workspace at the same time | `memory.peak` within the tolerance, `memory.events` shows the hit, `memory.swap.max` is 0; any `oom_kill` fails the attempt |
| LIM-04 host tasks | Fork and thread bombs; also count how many guest processes fit | `pids.peak` never above the limit; `pids.events` of the run's cgroup shows the hit |
| LIM-05 wall clock | Sleep; never read stdin; close stdout and go on | Stopped; the overshoot is reported |
| LIM-06 workspace | Fill `/tmp`, `/dev/shm` and every other path that is writable | No path beyond the limit |
| LIM-07 output | Flood stdout, stderr and both, in tiny and in huge writes | Counted before anything is dropped, stopped, and no log file on the host |
| LIM-08 validator | Let the core's validator run out of memory, at admission and with a worker's document, and out of CPU time | The host sees it below the run's cgroup before it reads the first byte; the limits stop it, what it said before doesn't count, everything is gone in time, and the core validates the next document ([rule](../decisions/UD-5-budgets.md#accounting)) |

How some of them are done:

- **CPU time:** four busy processes run for a set time. At the limit of one CPU that is also their CPU time.
  They can't measure it themselves, because gVisor only estimates the CPU time of its processes.
- **Host tasks:** a thousand processes have to hit the limit. A thousand waiting threads don't have to: gVisor
  keeps them to itself, and the host sees only a few of them. For those, `pids.peak` has to stay below the limit.
- **CPU speed, CPU time, tasks and wall clock** have programs below and beyond the limit, but none exactly
  at it: a program can't hit those to the unit.
- **LIM-06:** the host has no counter for the workspace. What fitted is the program's own statement. The
  host's evidence is the memory of the whole run, which has to stay below 160 MiB. A second place of 64 MiB
  wouldn't fit under that, because the sandbox alone took 34 MiB in the first run. The owner
  wasn't asked about the 160 MiB [separately](../decisions/UD-5-budgets.md#measurement-plan).
- **LIM-08** doesn't rely on a document that needs gigabytes, because such defects get repaired. The
  validator says its verdict, and then keeps the result of every further validation until the memory limit
  stops it. So the core has a verdict in hand that it must not accept. With an ordinary document
  the results are so small that the CPU time runs out first, which tests that limit too. After each of them
  the core has to validate an ordinary document in a new run. The wall clock isn't tested for this child:
  the same loop as in LIM-05 watches it and kills the same cgroup, whoever is in it.

The credential cases are in [credential-cases.md](credential-cases.md).

## Validation without network: fixture 3.2.41 of Spec 1

Named `FIXTURE-3.2.41` in the report. The real validator, with the bundled catalog, reads the valid
conformance fixture `behavioral-contract/minimal-valid`, and then a contract that refers to a remote schema.
It runs as [UD-5](../decisions/UD-5-budgets.md#accounting) demands, as a child process below the run's
cgroup, here also in a network namespace of its own without a route.

Both phases run, structural and semantic. The evidence that the contract refers to is the conformance
fixture `evidence-record/observed`, built into the program; no other document can be looked up.

It passes when the first document passes both phases, the second one fails, and the validator made **no network call
at all**. The packet observer of ISO-07 can't show that: an attempt that fails for lack of a route leaves no
packet. So the kernel's tracing records the calls `socket`, `connect`, `sendto`, `sendmsg`, `sendmmsg` and
`io_uring_setup` when they are made. Before and after, the same observer has to see a name lookup, a direct
connection and a datagram that all fail, and nothing for a program without an attempt. "Saw nothing" only
counts from an observer that saw the start (`execve`) and the end (`exit_group`) of the same process. If the
observer is missing, blind, wrong, or lost events, the result is `VOID`, which is no pass. A network call that
was seen fails the case. The report lists the calls that each control made.

It can't see calls inside gVisor, whose own kernel answers them. That is why this validator runs beside
gVisor and not in it, and why this case says **nothing about gVisor's own network isolation**; that is ISO-06
and ISO-07. The tracing ran for the first time in
[run 53241722633](#runs).

## Report

One JSON file with revision, run, host, kernel, versions and digests, the settings read back, the
result of every case and observer, every sample, and what the observers can't see. No raw output of a
test program. A case that couldn't run is `NOT RUN`, never a pass.

## Runs

| Run | Revision | Result |
|---|---|---|
| 2026-12-31, [run 52894648276](https://github.com/VincentChuWaiChow/CloudDialect/actions/runs/52894648276) | `7c358cf` | ISO-00 and LIM-00 **passed**, 61 comparisons |
| 2027-01-02, [run 53241722633](https://github.com/VincentChuWaiChow/CloudDialect/actions/runs/53241722633) | `26274ad` | Every case **passed**: 29 results, 644 checks. Measurements not run |
| 2027-01-02, [run 53244213131](https://github.com/VincentChuWaiChow/CloudDialect/actions/runs/53244213131) | `26274ad` | Measurements **passed** on three runners: 1,710 samples, no rule broken |
| 2027-01-02, [run 53255216339](https://github.com/VincentChuWaiChow/CloudDialect/actions/runs/53255216339) | `43b2b5f` | Every case **passed** again: 29 results, 644 checks, another kernel |

### First run

[Report](../../../../.workflow/gvisor-experiment/run-52894648276.json), as printed: runner image
20261129.29.1, Linux 7.0.0-1020-azure, Docker 28.0.4, systemd 255, gVisor release 20261214.0, BusyBox 1.37.0.
The slice held the container and its limits, `cgroup.kill` emptied it in 11 ms, everything was gone after
66 ms, and the counters outlived the container.

What it doesn't show: no limit was tested under load (the peak was 34 MiB of memory and 27 host tasks). CPU
speed is limited only on the run's cgroup, not on the container's own, so LIM-01 had to show that this is
enough; it did in the next run.

### Run with every case

[Report](../../../../.workflow/gvisor-experiment/run-53241722633.json), as printed: same runner image, kernel,
Docker, systemd and gVisor as the first run, but the Python image that all cases use. The owner approved this one
run with the proposed 20 s of CPU time and the proposed tolerances, for this run only.

| Limit | Found |
|---|---|
| CPU speed | 0.98 CPU under load, although the container's own cgroup has no CPU limit |
| CPU time | Order to kill at most 21 ms after 20 s were used; 20.07 s used in the end |
| Memory | Stopped by the kernel at 1 GiB, no swap |
| Host tasks | Never above 256. The kernel refused one more; until then 113 waiting guest processes had fitted |
| Wall clock | Order to kill at most 20 ms after 30 s |
| Output | Order to kill less than 1 ms after 1 MiB; up to 1.50 MiB counted in the end, with both streams at once |
| Cleanup | At most 135 ms |
| Samples | At most 26 ms apart |

Cleanup and samples are the maxima of the runs whose samples are in the report. ISO-05 b isn't among them: there
Docker stood still on purpose, and the cleanup was rightly not confirmed.

What it doesn't show:

- **ISO-09 b is not solved.** A recorder in the same process as the candidate was forged. No other kind was tried,
  so an observer that the candidate can't reach is still missing.
- **The limit on tasks doesn't cap threads inside gVisor.** 1,000 of them were 28 tasks on the host.
- The run that reached 256 tasks peaked at 1,007 of 1,074 MB. A heavier program probably reaches the memory limit
  first.
- That run ended by itself with exit status 2, without an order from the core. Probably gVisor itself ended when the
  kernel refused it a thread; the report doesn't show which program it was. The attempt failed, as it should.
- LIM-08 reaches its limits by validating one document again and again. That shows the limit, the kill and that
  the verdict isn't accepted. It doesn't show that a single validation can be exhausted.
- One run on one hosted runner; the [second run](#second-run-with-every-case) was on another. The report lists what the observers can't see.

### Second run with every case

[Report](../../../../.workflow/gvisor-experiment/run-53255216339.json), as printed. The contracts crate had changed, so
LIM-08 and fixture 3.2.41 had to run again on the new commit. The owner approved this one run with the same proposed
limits, for this run only. The checks, gVisor, Docker and the image were the same; the kernel was Linux 7.0.0-1018-aws
instead of 7.0.0-1020-azure.

It found the same, ISO-09 b included, which is still not solved. The latest order to kill came 20 ms after crossing,
cleanup took at most 111 ms, and output reached at most 1.26 MiB. It doesn't show anything that the first run leaves
open.

### Measurements

Reports of runner [1](../../../../.workflow/gvisor-experiment/run-53244213131-runner-1.json),
[2](../../../../.workflow/gvisor-experiment/run-53244213131-runner-2.json) and
[3](../../../../.workflow/gvisor-experiment/run-53244213131-runner-3.json), as printed: same versions as in the run
with every case. The owner approved this one run with the same proposed limits, for this run only. Results and what
they don't show: [UD-5](../decisions/UD-5-budgets.md#results).

On 2027-01-02 the owner accepted the reports of the limit cases and of the measurements, which
[closed UD-5](../decisions/UD-5-budgets.md#closure). For the other cases the reports still wait, and their gates stay open.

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
