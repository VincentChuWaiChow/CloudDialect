# UD-1: untrusted code runs in Docker with gVisor

Status: **OPEN**. The owner [decided](README.md) on 2026-12-28; the cases [passed in two runs](../qualification/isolation-plan.md#runs), and the report waits for the owner. TASK-001.
REQ-001, REQ-002, REQ-005, REQ-008; DES-001, DES-002, DES-008.

## Rules

1. Every untrusted execution gets a new container: one for the worker, another for verifying its
   candidate. Containers are never reused, and only one container of a run exists at a time.
2. Only the core starts containers, and only with the settings below. A worker, pack or repository
   can't choose a setting.
3. If gVisor, cgroup v2 or any setting is missing or differs, nothing starts: `[ISOLATION_UNAVAILABLE]`.
   There is no fallback to ordinary Docker or to a native process.
4. The core asks systemd for one transient slice per run, with the limits as its properties. That
   slice is "the run's cgroup"; all containers of the run live below it. The core never writes the
   limits into the cgroup itself, because systemd may overwrite them. After `docker create` it
   compares every setting that Docker reports with the wanted one, and only then starts the container.
   Before it sends the request, it reads the limits back from the kernel and checks which host
   processes appeared in the cgroup. A violation that the host sees then or later ends the attempt as
   `[ISOLATION_VIOLATION]`.
5. To stop an execution, for whatever reason, the core writes to `cgroup.kill` of the run's cgroup and
   removes the container, and repeats both until the container is gone and **after that**
   `cgroup.events` says `populated 0`. In the other order, a container that is just starting could
   still join. If that isn't confirmed within the cleanup deadline, the attempt ends as
   `[CLEANUP_UNCONFIRMED]` and keeps its reservation. The slice is stopped last, after its counters
   have been stored.
6. Expected results never enter a container. The core compares them with what the candidate's program
   answered. What code in a container says about itself is never a verdict.

## Settings

| Control | Setting | Seen from the host in |
|---|---|---|
| gVisor | `--runtime` names the `runsc` of a pinned release archive (version and SHA-512), started with `--platform=systrap`, without debug or strace logs; no annotations | `docker info`: path and arguments of that runtime; the program of every process in the run's cgroup has the digest of a file from the archive |
| Image | By digest, `--pull=never`, `--no-healthcheck`; an image that declares a volume is refused | `docker inspect` of image and container |
| Network | `--network=none` | Only `lo` in the namespace; an observer sees no packet |
| User | Fixed UID and GID that aren't 0, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, never `--privileged` | `docker inspect` |
| Namespaces | `--ipc=none`; never `host` for any of them | `docker inspect` |
| Files | `--read-only`; read-only bind mounts, and nothing else: the admitted input for the worker; the input, the candidate and the admitted test programs for the verifier | Mount list in the container's OCI specification; `docker inspect` leaves out Docker's own mounts |
| Workspace | `--tmpfs /tmp` with the size limit, `noexec`, `nosuid`, `nodev`; no other writable place | Mount list; test that fills every writable path |
| Environment | Fixed allowlist, see [UD-3](UD-3-credentials.md) | `docker inspect` |
| Limits | On the run's cgroup, which is the `--cgroup-parent`; also `--memory` and `--memory-swap` with the same value, and `--pids-limit`; values in [UD-5](UD-5-budgets.md) | `cpu.max`, `memory.max`, `memory.swap.max`, `pids.max` |
| Streams | `--interactive`, so that stdin is open; `--log-driver=none`, no `--tty`; the core reads both streams itself | `docker inspect`; no log file |

The container never sees Docker's socket. The core uses it, and whoever controls that socket
controls the host, so the core is trusted like the host itself.

## Facts behind it

Checked on 2026-12-28 in the official documentation:

- `systrap` is gVisor's default platform and needs no KVM ([platforms](https://gvisor.dev/docs/user_guide/platforms/)).
- `dmesg` can't prove that gVisor runs, because an attacker can imitate it
  ([Docker quick start](https://gvisor.dev/docs/user_guide/quick_start/docker/)). The proof has to
  come from the host.
- gVisor enforces no limits inside a sandbox. Only the host's cgroup does
  ([compatibility](https://gvisor.dev/docs/user_guide/compatibility/)).
- gVisor mounts a tmpfs of its own at `/tmp` if nothing else is there, and Docker one at `/dev/shm`.
  Both would be outside the workspace limit. gVisor also doesn't cap the CPU while it creates a
  sandbox (source code of `runsc`, read by a reviewer on the same day; check again for the version
  that gets pinned). That is why `/tmp` is the workspace, `--ipc=none` is set and the CPU limit sits
  on the run's cgroup.
- Slices are the inner nodes of systemd's tree and hold no processes. Nobody else may write to a cgroup
  that systemd manages. Each `-` in the name of a slice adds a parent slice, so the name contains no
  raw UUID ([delegation](https://systemd.io/CGROUP_DELEGATION/)). Our one exception is `cgroup.kill`:
  it is an order and not a setting, so there is nothing that systemd could overwrite. LIM-00 tests it.
- Since July 2026 a gVisor release is an archive: `runsc` starts helper programs that lie next to it
  ([installation](https://gvisor.dev/docs/user_guide/install/), checked on 2026-12-30). So the digest of
  `runsc` alone proves nothing about the program that holds the sandbox.
- Docker's default log driver has no size limit
  ([json-file](https://docs.docker.com/engine/logging/drivers/json-file/)), and a memory limit
  without `--memory-swap` allows as much swap again
  ([constraints](https://docs.docker.com/engine/containers/resource_constraints/)).

## Open risks

- **Riskiest assumption, tested first:** a run's cgroup as the parent of a gVisor container, with
  Docker's systemd driver. It [held once](../qualification/isolation-plan.md#runs) on 2026-12-31 for a
  harmless program without load, and LIM-01 to LIM-07 passed in two runs on 2027-01-02. All on
  hosted runners.
- **Observing side effects.** The core can compare answers with results that the container never saw.
  It can't yet prove what a program *did*, for example which S3 calls it made: a recorder in the same
  container can be forged by the program next to it. Such a record doesn't count as independent
  evidence (REQ-008.13): obligations that rest on one are never accepted. ISO-09 b [showed no way](../qualification/isolation-plan.md#runs)
  on 2027-01-02.
  TASK-015 and Spec 3 depend on that.
- gVisor can have bugs of its own. Side channels, a compromised host and a compromised Docker daemon
  are not covered.

## Closure

The gate closes when all of this exists for one revision, one `runsc` and one image:

1. ISO-00 to ISO-09, ISO-12 and LIM-00 of the [qualification plan](../qualification/isolation-plan.md)
   passed in an approved experiment, and each observer proved that it can see a violation.
2. The report names the host, kernel, versions, digests and what the observers can't see.
3. The owner has accepted the report.

With the other gates closed, implementation may start, if the owner also accepts a result from
GitHub's runner as enough for that. It supports no environment yet: a supported host is named and
qualified with the real engine in TASK-020. Results from GitHub's runners show feasibility only,
because their image and kernel change without notice.

<a id="first-owner-checkpoint--proposed-2026-10-29"></a>
Superseded: the [Firecracker draft](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/decisions/UD-1-isolation.md),
approved as the direction on 2026-10-29 and replaced on 2026-12-28.
