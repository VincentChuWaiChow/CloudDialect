# UD-1: untrusted code runs in Docker with gVisor

Status: **OPEN**. The owner [decided](README.md) on 2026-12-28; test evidence is MISSING. TASK-001.
REQ-001, REQ-002, REQ-005, REQ-008; DES-001, DES-002, DES-008.

## Rules

1. Every untrusted execution gets a new container: one for the worker, another for verifying its
   candidate. Containers are never reused, and only one container of a run exists at a time.
2. Only the core starts containers, and only with the settings below. A worker, pack or repository
   can't choose a setting.
3. If gVisor, cgroup v2 or any setting is missing or differs, nothing starts: `[ISOLATION_UNAVAILABLE]`.
   There is no fallback to ordinary Docker or to a native process.
4. The core creates one cgroup per run, sets its limits and reads them back. All containers of the
   run live below it. After `docker create` it compares every setting that Docker reports with the
   wanted one, and only then starts the container. Then it checks which host processes appeared in
   the cgroup, before it sends the request.
5. To stop an execution, for whatever reason, the core writes to `cgroup.kill` of the run's cgroup,
   waits until `cgroup.events` says `populated 0`, and removes the container. If that isn't confirmed
   within the cleanup deadline, the attempt ends as `[CLEANUP_UNCONFIRMED]` and keeps its reservation.
6. Expected results never enter a container. The core compares them with what the candidate's program
   answered. What code in a container says about itself is never a verdict.

## Settings

| Control | Setting | Seen from the host in |
|---|---|---|
| gVisor | `--runtime` names a `runsc` with pinned version and SHA-512, started with `--platform=systrap`, without debug or strace logs; no annotations | `docker info`: path and arguments of that runtime; digest of the file; `runsc` processes in the run's cgroup |
| Image | By digest, `--pull=never` | Image ID in `docker inspect` |
| Network | `--network=none` | Only `lo` in the namespace; an observer sees no packet |
| User | Fixed UID and GID that aren't 0, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, never `--privileged` | `docker inspect` |
| Namespaces | `--ipc=none`; never `host` for any of them | `docker inspect` |
| Files | `--read-only`; one read-only bind mount, the admitted input; no volume, device or socket | `docker inspect`: complete list of mounts |
| Workspace | `--tmpfs /tmp` with the size limit, `nosuid`, `nodev`; no other writable place | Mount list; test that fills every writable path |
| Environment | Fixed allowlist, see [UD-3](UD-3-credentials.md) | `docker inspect` |
| Limits | On the run's cgroup; also `--memory` and `--memory-swap` with the same value, and `--pids-limit`; values in [UD-5](UD-5-budgets.md) | `cpu.max`, `memory.max`, `memory.swap.max`, `pids.max` |
| Logs | `--log-driver=none`, no `--tty`; the core reads both streams itself | `docker inspect`; no log file |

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
- Docker's default log driver has no size limit
  ([json-file](https://docs.docker.com/engine/logging/drivers/json-file/)), and a memory limit
  without `--memory-swap` allows as much swap again
  ([constraints](https://docs.docker.com/engine/containers/resource_constraints/)).

## Open risks

- **Riskiest assumption, tested first:** a run's cgroup as the parent of a gVisor container, with
  Docker's systemd driver. If that fails, the limits need another design and this record changes.
- **Observing side effects.** The core can compare answers with results that the container never saw.
  It can't yet prove what a program *did*, for example which S3 calls it made: a recorder in the same
  container can be forged by the program next to it. Such a record doesn't count as independent
  evidence (REQ-008.13) until ISO-09 shows a way. TASK-015 and Spec 3 depend on that.
- gVisor can have bugs of its own. Side channels, a compromised host and a compromised Docker daemon
  are not covered.

## Closure

The gate closes when all of this exists for one revision, one `runsc` and one image:

1. ISO-00 to ISO-09, ISO-12 and LIM-00 of the [qualification plan](../qualification/isolation-plan.md)
   passed in an approved experiment, and each observer proved that it can see a violation.
2. The report names the host, kernel, versions, digests and what the observers can't see.
3. The owner has accepted the report.

That allows implementation to start. It supports no environment yet: a supported host is named and
qualified with the real engine in TASK-020. Results from GitHub's runners show feasibility only,
because their image and kernel change without notice.

<a id="first-owner-checkpoint--proposed-2026-10-29"></a>
Superseded: the [Firecracker draft](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/decisions/UD-1-isolation.md),
approved as the direction on 2026-10-29 and replaced on 2026-12-28.
