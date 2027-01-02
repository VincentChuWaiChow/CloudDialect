# UD-5: what a run may use

Status: **CLOSED by the owner on 2027-01-02**. The owner [decided](README.md) on 2026-12-28 on ceilings for the
experiments, and on 2027-01-02 that they are the limits of version 1. LIM-00 to LIM-08
[passed in two runs](../qualification/isolation-plan.md#runs), the [measurements](#results) ran once, and the
[reports are accepted](#closure). TASK-005. REQ-001, REQ-003, REQ-010;
DES-001, DES-003, DES-010.

These are the limits of every experiment and, [approved](#results) on 2027-01-02, of version 1. They make no host
supported. The core refuses to run anything without approved limits (REQ-003.1).

| Resource | Ceiling | What counts | How it is enforced | Read from |
|---|---|---|---|---|
| CPU speed | 1 CPU | Everything in the run's cgroup, gVisor included | Kernel, `cpu.max` | `cpu.stat`, throttling |
| CPU time | 20 s | The same, added up over the whole run | Core reads the counter and stops the run | `cpu.stat`, `usage_usec` |
| Memory | 1 GiB, no swap | The same, plus files in the workspace, which is a tmpfs | Kernel, `memory.max` and `memory.swap.max` | `memory.peak`, `memory.events` |
| Host tasks | 256 | Host threads and processes in the run's cgroup, gVisor's own included | Kernel, `pids.max` | `pids.peak`, `pids.events` |
| Wall clock | 30 s | From the first `docker create` of the run to the last end of a container or validator | Core's monotonic clock | Core |
| Workspace | 64 MiB | Bytes in the tmpfs at `/tmp`, the only writable place | Size of the tmpfs | Fill test |
| Output | 1 MiB | Every byte of stdout and stderr together, counted before anything is cut or dropped | Core counts and stops the run | Core |
| Attempts | 1 | Admitted attempts of the run | Core, in the database | Database |
| Cleanup | 15 s | From the order to kill until the container is removed and the cgroup empty | Core's monotonic clock | Core |

## Accounting

- **CPU speed isn't CPU time.** `cpu.max` limits how much is used per period, not the total. One CPU
  for 30 s allows about 30 CPU-seconds, so a time limit of 30 s or more would never be reached
  before the deadline and couldn't be tested. 20 s follows from that reasoning. W1 [needed at most 2.6 s](#results).
- **Host tasks aren't guest processes.** The kernel counts threads, and gVisor adds its own: extra
  processes for each address space, and the threads of its kernel. A reviewer estimates from the
  source that 256 host tasks are roughly 80 busy guest processes. In LIM-04, 113 processes
  fitted that only wait; how many busy ones fit is not measured.
- **A run is the worker plus the verifier.** Both draw on the same CPU time, wall clock and output.
  All limits sit on the run's cgroup, and its counters survive the containers.
- **Validating counts too.** Spec 1's validator can need a gigabyte for a small hostile document
  ([known limits](../../../../docs/compatibility-policy.md#documents-from-outside)). So the core never
  runs it on documents from outside in its own process, but in a child process below the run's cgroup. The
  child gets a systemd scope of its own there, because a slice holds no processes, and enters it before
  it reads the document.
  If that is killed, the document counts as rejected. At admission there is no run yet; then the child
  gets a slice of its own with the same ceilings.
- **One run at a time.** All ceilings are per run, so version 1 never executes two runs at once.
- **Not in the run's cgroup:** Docker, its shim and the core, which carry the output. The output limit
  bounds that work; the experiment reports it separately.
- **Input and results on disk** aren't part of the workspace. A result can't be larger than the
  output limit, because it only leaves through stdout. The size of the input is recorded before
  launch. Its ceiling is **32 MiB and 10,000 files**, approved by the owner on 2027-01-02; a larger project is refused
  before launch. The admitted test programs, which only the verifier gets, have the same ceiling, counted separately:
  **32 MiB and 10,000 files**, approved by the owner on 2027-01-02.
- **How to count** is our reading and not part of these approvals. The input is the admitted files of the project, and
  the test programs are the admitted protected suite, also when a request only verifies. The candidate belongs to
  neither. Sizes are those that the file system states, also for files with holes. Every name below the root counts as
  a file, also directories, links and further names of the same file, and links aren't followed. Exactly 32 MiB or
  10,000 is admitted. Too much of either is refused before any container starts, so that no run ends for it halfway.
  The refusal is `[BUDGET_EXHAUSTED]`.
- **After an interruption** the ledger in the database counts. If the use of an interrupted attempt
  is unknown, the whole reservation stays charged and the run ends as `[ACCOUNTING_UNKNOWN]`.

## Measurement plan

It runs in the experiment for [UD-1](../qualification/isolation-plan.md) and fills
[budget-measurements.json](../qualification/budget-measurements.json).

| Workload | Purpose |
|---|---|
| W0: worker that answers at once | Fixed cost of gVisor and Docker |
| W1: read, change and test the repository's own [example application](../../../../examples/python-oss-document-store/) | Representative use |
| W2: one program per limit that stays below it, reaches it or goes far beyond it | Does the limit hold, and how late |

- Report every sample, and median, 95th percentile and maximum. At least 30 repetitions per
  workload on each of three different runners; fewer are reported as too few, not filled up.
- Units: microseconds of CPU, nanoseconds of the monotonic clock, bytes, host tasks.
- Kernel limits (memory, tasks, CPU speed) pass if no sample shows more than the limit and the
  event counters show that the limit was hit. The kernel itself promises a little less for two of
  them, so memory may be 1 % above, and CPU speed is judged by the 100 ms periods that a window
  touches, plus 1 ms per CPU ([memory.max](https://docs.kernel.org/admin-guide/cgroup-v2.html),
  [bandwidth](https://docs.kernel.org/scheduler/sched-bwc.html)).
- Limits enforced by the core (CPU time, wall clock, output) will be overshot. Report the time
  between crossing and the order to kill, and the amount used beyond the limit. They pass if the
  order to kill came within 500 ms of crossing and the cleanup was finished 15 s after the order. The
  core reads the counters at least every 100 ms.
- The owner accepted the 1 %, 500 ms and 100 ms on 2027-01-02, together with the reports. Two more were used in the
  runs and weren't named in that question: the 1 ms per CPU above, and for LIM-06 that the run's memory stays below
  160 MiB. That bound is weak. The run that looks for a second place to write peaked at 97.3 and 97.5 MiB, and runs
  that only fill the workspace at 93.6 to 101.8 MiB. Another 64 MiB would end between 158 and 166 MiB, so it might
  have stayed below the bound. That no second place exists therefore rests on the program's own statement and on the
  settings that the host compares before the start: a read-only root and the one tmpfs that we ask for. For `/dev`,
  which is a tmpfs too, only the program's statement shows that it can't be written.
- A missing counter, or samples more than 100 ms apart, makes the result invalid, never zero.

## Results

One [run](../qualification/isolation-plan.md#measurements) on three hosted runners with the same image and kernel,
30 samples per workload and runner. No sample broke a rule. The figures come from
[budget-measurements.json](../qualification/budget-measurements.json), and a test compares them.

| Use of one container | Median | 95th percentile | Maximum | Ceiling | Ceiling ÷ maximum |
|---|---|---|---|---|---|
| W1 CPU time | 2.22 s | 2.52 s | 2.60 s | 20 s | 7.7 |
| W1 memory | 51 MB | 59 MB | 65 MB | 1,074 MB | 16.5 |
| W1 host tasks | 29 | 30 | 30 | 256 | 8.5 |
| W1 wall clock | 2.33 s | 2.67 s | 2.78 s | 30 s | 10.8 |

The runners differed: the most CPU time that W1 used was 2.35 s, 1.98 s and 2.60 s. The reports don't name the
processor.

| Limit enforced by the core | Latest order to kill | Most used beyond the limit |
|---|---|---|
| CPU time, 20 s | 23 ms | 0.09 s |
| Wall clock, 30 s | 22 ms | 0.26 s, cleanup included |
| Output, 1 MiB | 2.4 ms | 1.11 MiB, so 2.11 MiB in all |

For CPU time the delay counts from the earliest moment at which the limit can have been crossed, so it is an upper
bound. For output it counts from when the core found the data to read; time in Docker's pipes isn't in it.

Memory and host tasks never went above their limits. Cleanup took at most 0.41 s, and samples were at most 28 ms
apart.

What they don't show:

- **Whether real projects fit.** W1 is a small example. A large test suite may need more than 20 s of CPU time.
- **What a whole run uses.** W1 is one container. A run has two, and Spec 1's validator on top, which wasn't measured
  and can need a gigabyte. Two containers like W1 would leave about 3.8 times for CPU time; that is an estimate.
- **How much of the workspace W1 uses.** REQ-003.1 asks for a measured limit. Only the W2 programs say how much they
  wrote.
- **How large the input and the test programs may be.** No workload varied them. The ceiling for both
  is reasoning, not a measurement: a worker that copies 32 MiB in a few large files still has half of its
  workspace. Many small files take more, because a tmpfs stores whole pages of 4 KiB: 10,000 files of 32 MiB in all can need 71 MiB, which doesn't fit. Then the copy
  fails and with it the run. The 10,000 files are an estimate; whether so many fit into the time is unknown.
- **The limit of one attempt, and the 15 s for cleanup.** Nothing came near either.
- **Any other host.** All three runners had the same image and kernel.

**Approved by the owner on 2027-01-02:** the ceilings above, 20 s of CPU time included, are the limits of version 1. The
margin above the W1 maximum is the last column of the first table. What speaks for and against it:

- For: the kernel's limits held, and the core stopped every run with the overshoot above.
- Against: a limit that is too low stops a run midway, and with one attempt that run is lost. Nothing here shows that
  the limits aren't higher than needed either.
- Memory may run out before 256 tasks: the run with the most tasks reached 1,047 of 1,074 MB.

## Closure

The gate closes when the measurements exist and the owner has approved real limits with a stated margin above the W1
maximum and ceilings for the input and for the verifier's test programs, and has accepted the reports. A different
supported host needs its own measurement.

**Closed.** On 2027-01-02 the owner accepted the reports of LIM-00 to LIM-08 and of the measurements, after approving
the limits and ceilings on the same day. The reports are those of the
[two runs with every case](../qualification/isolation-plan.md#runs) and of the
[measurements](../qualification/isolation-plan.md#measurements).

What that doesn't mean:

- The other gates stay open, also for the cases that ran in the same runs.
- No host is supported, and the gaps under [Results](#results) remain. A project that needs more than these limits
  needs a new decision.
- The engine has to pass every case again. BG-01 asks for a new run of LIM-08 when Spec 1 changes.
