# UD-3: no credentials for workers

Status: **OPEN**. The owner [decided](README.md) on 2026-12-28; the cases [passed in two runs](../qualification/isolation-plan.md#runs), and the report waits for the owner. TASK-003.
REQ-004, REQ-005, REQ-006, REQ-010; DES-005, DES-006, DES-010.

## Rules for version 1

1. A worker has no credentials and no way to get any: no secret in environment variables, files,
   image layers, the request or inherited file descriptors; no credential agent, no metadata
   service, no presigned URL and no SDK search for credentials that could succeed.
2. There is no credential broker, no external cloud operation and no external model.
3. The environment of a container is an allowlist of fixed, public values. The core never passes on
   its own environment.
4. An operation that needs something from outside stops before any container starts. The first reason
   that fits counts: `[EGRESS_DENIED]` for a model or another external processor,
   `[OFFLINE_DEPENDENCY]` for anything else that needs the network, `[CREDENTIAL_UNAVAILABLE]` for a
   credential alone.
5. Secrets may still be in the *input*, for example a key that someone committed. Inputs are run
   data, stay in their project and are deleted with it. Logs, audit records and checkpoints never
   contain input or worker text ([UD-4](UD-4-persistence.md)).

Rules 1 to 3 are enforced by the container settings of [UD-1](UD-1-isolation.md), not by the worker's
good behavior. The core itself needs no cloud credentials either.

## What Spec 3 can prove with this

| Claim about an OSS-to-S3 migration | With version 1 |
|---|---|
| Every OSS call was found, the patch is reproducible and applies cleanly | Yes, on synthetic fixtures |
| The migrated code sends the intended S3 calls and handles the intended errors | Against a local fake, labeled **local-only** (Spec 3 REQ-006.3). Not as independent evidence while code next to the fake can forge its record ([open risk](UD-1-isolation.md#open-risks)) |
| The fake behaves like the real service | No |
| Permissions, signed URLs, consistency, limits, multipart and error details of real OSS or S3 | No |
| AC-04 with real services, and qualification of the pack (Spec 3 REQ-006.4 and 006.9) | No, blocked until its own UD-5 is decided |

Spec 3 numbers its own decisions UD-1 to UD-5 too. They are different decisions, and all are open.

## Closure

The gate closes when the [cases](../qualification/credential-cases.md) pass in the experiment for UD-1
and the owner has accepted the report. Real cloud access is a new decision with its own review; it
can't be switched on by configuration.

Superseded: the [draft of 2026-10-30](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/decisions/UD-3-credentials.md)
with a broker and scoped cloud operations. It is history and counts for nothing here.
