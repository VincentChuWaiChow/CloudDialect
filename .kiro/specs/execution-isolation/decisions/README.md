# Five decisions for Spec 2

**Waiting for the owner's answers.** Each recommendation is the smallest first version that the
[requirements](../requirements.md) allow. The drafts behind the links plan for more. Where they
differ, the answers here will count.

| | Question | Recommendation | Other options | What it costs |
|---|---|---|---|---|
| 1 | [How is untrusted code locked in?](UD-1-isolation.md) | In a Docker container with gVisor and without network. Linux only, [no KVM needed](https://gvisor.dev/docs/architecture_guide/platforms/). | **Firecracker**, approved as the direction on 2026-10-29: needs KVM, and the only free machine with it is [a poor candidate](../qualification/isolation-plan.md#runs-on-2026-12-24). **Docker alone:** the code talks to the host's kernel directly. | No hardware isolation, unlike a virtual machine. |
| 2 | [How do core and worker talk?](UD-2-ipc.md) | One JSON-RPC request in, one answer out, each with a version number, over stdin and stdout. To stop a worker, kill its container. | **The whole draft**, with handshake, tool calls and cancel message. **HTTP:** opens a port. | A worker can't ask the core for anything while it runs. |
| 3 | [How does a worker get credentials?](UD-3-credentials.md) | It gets none. | **A broker** that makes the cloud calls for the worker. **Files or environment variables:** the worker could copy the secret. | Spec 3 can claim "tested locally", but not "tested with real OSS and S3". |
| 4 | [Where is state kept, and for how long?](UD-4-persistence.md) | In SQLite and files on one machine. A run's data is deleted 30 days after it ends, its audit log after 180. No caches, no backups. | **PostgreSQL on a server:** doesn't work offline. **The draft's nine retention rules.** | A broken disk loses the history. A release will need backups. |
| 5 | [How much may a run use?](UD-5-budgets.md) | For the first tests: 1 CPU, 1 GiB memory, 256 processes (gVisor's own threads count too), 30 seconds, 64 MiB disk, 1 MiB output, 1 attempt, 15 seconds to clean up. Then measure, and set the real limits. | **Real limits now:** guesses, but the requirements ask for measured values. | A second approval. |

The answers set the direction. A decision closes once its tests pass:

- **1, 3 and 5:** attempts to break out, to find credentials and to exceed the limits, on GitHub's
  free runner. Each run needs its own approval.
- **2 and 4:** broken messages and crashes in the middle of a write, with a small prototype.

[BG-01](BG-01-upstream.md), the sixth gate, needs evidence from Spec 1, not a choice.
