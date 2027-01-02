# Implementation Plan: execution-isolation

## Overview

**No task is marked complete, and one gate is closed: [UD-5](decisions/UD-5-budgets.md#closure).** TASK-005 met its done criteria, but TASK-001, on which it depends, still waits for the owner. The owner [decided](decisions/README.md) the five questions on 2026-12-28. First the gates have to close, then the engine is built, then it is qualified on a supported host.

Two kinds of work must not be confused:

- **Before the gates close:** tasks 1.1 to 1.6. They include [qualification experiments](qualification/isolation-plan.md#what-the-experiment-is), because those produce the evidence that closes the gates. Code for them lives in `scripts/verification/execution-isolation/`, never in the engine's crate. Every run that starts a container needs the owner's yes for that run and its exact revision.
- **After all six gates are closed:** task 1.7 and everything behind it, in `crates/clouddialect-execution/` (`EXEC/` below). That crate doesn't exist yet and may not be started earlier.

Spec 1 owns `clouddialect-contracts`; changes there need their own approval. Estimates are engineering hours per task once its prerequisites exist. Split a task that turns out larger.

Earlier preparation, its counts and the Firecracker plan are history: see the [version before these decisions](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/tasks.md).

## Roadmap

| Order | Step | Task | Needs first | Blocked by |
|---|---|---|---|---|
| 1, done | Prototypes of the [protocol](qualification/ipc-cases.md#report) and the [storage rules](qualification/restore-cases.md#report) | 1.2, 1.4 | Nothing | Nobody |
| 2, done | The [first test](qualification/isolation-plan.md#order) and its manual workflow | 1.1 | Nothing | Nobody |
| 3, done | One harmless run: ISO-00 and LIM-00 [passed](qualification/isolation-plan.md#runs) | 1.1 | Step 2 merged | Owner approves the run |
| 4, done | All other cases [passed in two runs](qualification/isolation-plan.md#runs), and the measurements in one | 1.1, 1.2, 1.3, 1.5 | Step 3 passed | Owner approved each run |
| **5, next** | Close BG-01 | 1.6 | Step 4, and the open points in [BG-01](decisions/BG-01-upstream.md#needed-to-close) | Owner decides and signs |
| 6 | Accept the reports | 1.1 to 1.6 | Steps 1, 4, 5 | Owner |
| 7 | Build the engine | 1.7 to 11.1 | Step 6 | Owner authorizes implementation |
| 8 | Integrate, and qualify a named host | 12.1 to 12.3 | Step 7 | Owner names the host |
| 9 | Release readiness | 12.4 | Step 8 | A decision about backups (REQ-009.9), signing |

Step 3 comes before everything else in gVisor because it tests the [riskiest assumption](decisions/UD-1-isolation.md#open-risks).

## Tasks

- [ ] 1. Resolve decision gates and establish shared contracts
  - [ ] 1.1 TASK-001 Prove the isolation design with gVisor
    - Write the throwaway experiment, get one run approved at a time, and report. Includes the observers and the attempt to forge results.
    - Files: `scripts/verification/execution-isolation/`, a manual workflow, `qualification/isolation-plan.md`.
    - Tests: ISO-00 to ISO-09, ISO-12 and LIM-00.
    - Done criteria: [closure of UD-1](decisions/UD-1-isolation.md#closure).
    - Estimate: 2 × 4h, without waiting for approvals. Dependencies: none; no prerequisite on other tasks.
    - Design: DES-001, DES-002, DES-008.
    - _Requirements: REQ-001, REQ-002, REQ-005, REQ-008_
  - [ ] 1.2 TASK-002 Prove the protocol with a prototype
    - Strict reader and one-shot exchange with a child process; no container except for IPC-20.
    - Files: `scripts/verification/execution-isolation/`, `qualification/ipc-cases.md`.
    - Tests: schema vectors, IPC-01 to IPC-20.
    - Done criteria: [closure of UD-2](decisions/UD-2-ipc.md#closure).
    - Estimate: 3h. Dependencies: 1.1, for IPC-20 only.
    - Design: DES-001, DES-006, DES-010.
    - _Requirements: REQ-001, REQ-003, REQ-006, REQ-010_
  - [ ] 1.3 TASK-003 Prove that a worker has no credentials
    - Add the canary cases to the experiment of 1.1.
    - Files: `scripts/verification/execution-isolation/`, `qualification/credential-cases.md`.
    - Tests: CRED-01 to CRED-06 and CRED-08.
    - Done criteria: [closure of UD-3](decisions/UD-3-credentials.md#closure).
    - Estimate: 2h. Dependencies: 1.1.
    - Design: DES-005, DES-006, DES-010.
    - _Requirements: REQ-004, REQ-005, REQ-006, REQ-010_
  - [ ] 1.4 TASK-004 Prove the storage rules with a prototype
    - SQLite and files with synthetic data; kill the process at every step.
    - Files: `scripts/verification/execution-isolation/`, `qualification/restore-cases.md`.
    - Tests: STORE-01 to STORE-53.
    - Done criteria: [closure of UD-4](decisions/UD-4-persistence.md#closure).
    - Estimate: 4h. Dependencies: none.
    - Design: DES-007, DES-009, DES-010.
    - _Requirements: REQ-007, REQ-009, REQ-010_
  - [ ] 1.5 TASK-005 Measure, and propose real limits
    - Follow the [measurement plan](decisions/UD-5-budgets.md#measurement-plan) in the experiment of 1.1.
    - Files: `scripts/verification/execution-isolation/`, `qualification/budget-measurements.json`.
    - Tests: LIM-00 to LIM-08, W0 to W2.
    - Done criteria: [closure of UD-5](decisions/UD-5-budgets.md#closure).
    - Estimate: 4h. Dependencies: 1.1.
    - Design: DES-003, DES-001, DES-010.
    - _Requirements: REQ-001, REQ-003, REQ-010_
  - [ ] 1.6 TASK-006 Close the Spec 1 dependency
    - Settle what is [needed to close](decisions/BG-01-upstream.md#needed-to-close), then record the exact revision and both approvals.
    - Files: `decisions/BG-01-upstream.md`, `qualification/upstream-compatibility.md`.
    - Tests: the checks in [upstream-compatibility.md](qualification/upstream-compatibility.md), at that revision.
    - Done criteria: [closure record](decisions/BG-01-upstream.md#closure-record-required) complete.
    - Estimate: 3h without the work in Spec 1. Dependencies: 1.1 for the conformance fixture without network, 1.5 for LIM-08.
    - Design: DES-004, DES-008.
    - _Requirements: REQ-001, REQ-004, REQ-008_
  - [ ] 1.7 TASK-007 Re-gate the approved design and establish the minimal compile/test foundation
    - Parent integration owner reconciles all six packets against requirements/design; no unresolved mechanism becomes a default. That includes how callers, approvers and signers are recognized ([open](decisions/README.md#waiting-for-the-owner)). After separate implementation authorization, establish the standalone execution library and shared internal typed ports/identities from the approved design, with a path dependency on the delivered contracts crate.
    - Files: `EXEC/Cargo.toml`, `EXEC/Cargo.lock`, `EXEC/src/lib.rs`, `EXEC/src/model.rs`, `EXEC/tests/contracts.rs` (five-file implementation scope; affected spec amendments reviewed before this task starts).
    - Tests: compile shared signatures; reject accepting conversion from structural/semantic/completeness results; prove input/output identity distinction and semantic execution errors separate from ValidatorError. No runnable unsandboxed fallback.
    - Done criteria: all UD/BG gates explicitly approved and consistent, dependency license review recorded without changing the project model, contracts compile, tests pass, runtime remains inert. If five files or four hours are insufficient, split the approved foundation task before implementation.
    - Estimate: 4h. Dependencies: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6 and separate implementation authorization.
    - Design: DES-001, DES-002, DES-003, DES-004, DES-005, DES-006, DES-007, DES-008, DES-009, DES-010.
    - _Requirements: REQ-001, REQ-002, REQ-003, REQ-004, REQ-005, REQ-006, REQ-007, REQ-008, REQ-009, REQ-010_

- [ ] 2. Supervised worker lifecycle and IPC
  - [ ] 2.1 TASK-008 Implement bounded protocol handling and lifecycle orchestration
    - Bind admitted input context before spawn; send one request and read one answer under the rules of [UD-2](decisions/UD-2-ipc.md); bind newly produced candidate identities; invoke whole-domain cleanup on normal exit, crash, disconnect, cancellation and exhaustion.
    - Files: `EXEC/src/supervisor.rs`, `EXEC/tests/supervisor.rs`, `EXEC/tests/fixtures/protocol-cases.json`.
    - Tests: IPC-01 to IPC-19 again with the Rust code, descendant crash cleanup, cleanup timeout/quarantine, raw success text cannot accept.
    - Done criteria: module passes focused tests against frozen fake ports, with no direct host process launch bypassing IsolationPort; integration and native cleanup remain for task 12.
    - Estimate: 4h. Dependencies: 1.7.
    - Design: DES-001.
    - _Requirements: REQ-001, REQ-003, REQ-010_

- [ ] 3. gVisor adapter
  - [ ] 3.1 TASK-009 Implement the approved execution-domain adapter
    - Implement only the UD-1 approved profile's startup/handle/filesystem/network enforcement and full descendant termination/reaping. Unsupported profiles deny launch; no new platform support is implied.
    - Files: `EXEC/src/isolation.rs`, `EXEC/tests/isolation.rs`, `EXEC/tests/fixtures/isolation-probes.rs`.
    - Tests: restricted environment/handles, path/link races, host sockets/metadata, descendant escape, read-only acceptance material, unsupported host, positive network observer control.
    - Done criteria: approved disposable native profile passes targeted containment and cleanup tests; mock-only passes are explicitly insufficient. Stop and split adapter work after selection if beyond four hours.
    - Estimate: 4h conditional slice; platform expansion needs another approved plan. Dependencies: 1.7.
    - Design: DES-002.
    - _Requirements: REQ-001, REQ-002, REQ-005, REQ-008_

- [ ] 4. Cumulative execution budget accounting
  - [ ] 4.1 TASK-010 Implement reservation, consumption and recovery accounting
    - Enforce approved finite bounds, aggregate active memory/process reservations, cumulative CPU, elapsed time and output, and the single attempt; preserve unknown accounting as a blocker.
    - Files: `EXEC/src/budget.rs`, `EXEC/tests/budget.rs`.
    - Tests: boundary reservation races, descendants/parallel attempts, no reset after restart, over-limit dispatch denial, an incomplete profile (`[BUDGET_UNCONFIGURED]`), unreconciled cleanup reservation, accounting corruption.
    - Done criteria: deterministic and generated-boundary tests pass with approved units and test clock; no unlimited defaults or retry replenishment.
    - Estimate: 3h. Dependencies: 1.7.
    - Design: DES-003.
    - _Requirements: REQ-003, REQ-010_

- [ ] 5. Admission, capability and provenance policy
  - [ ] 5.1 TASK-011 Implement external authorization and immutable admission
    - Implement grant intersection, separate propose/approve/deploy/delete categories, fresh approval checks, revocation, admitted executable/dependency identity and signer/provenance policy. Consume agreed capability representation only.
    - Files: `EXEC/src/policy.rs`, `EXEC/tests/policy.rs`, `EXEC/tests/fixtures/admission-cases.json`.
    - Tests: pre-candidate grant succeeds with bound input/context and no future digest; candidate-specific grant or approval requires frozen verification binding; unknown declarations, optional-extension escalation, tamper/substitution, disallowed signer/version, malicious valid signature, expired approval, project mismatch and missing policy; an input, and test programs, at the [ceiling](decisions/UD-5-budgets.md#accounting) are admitted, and one byte or one entry more is refused before anything starts.
    - Done criteria: denied cases never dispatch; approvals and signatures cannot waive isolation/verification; real Spec 1 fixtures validate consumed input.
    - Estimate: 4h. Dependencies: 1.7.
    - Design: DES-004.
    - _Requirements: REQ-004, REQ-008, REQ-009_

- [ ] 6. No credentials
  - [ ] 6.1 TASK-012 Refuse credentials and cloud operations
    - Implement the refusal before launch and the environment allowlist of [UD-3](decisions/UD-3-credentials.md). No broker, no handle, no provider code.
    - Files: `EXEC/src/credentials.rs`, `EXEC/tests/credentials.rs`.
    - Tests: CRED-07; the environment handed over is exactly the allowlist; every way to request a credential is refused; the retry of a run gets none either.
    - Done criteria: no path in the crate hands a secret to a container, and every refusal names the right reason.
    - Estimate: 2h. Dependencies: 1.7.
    - Design: DES-005.
    - _Requirements: REQ-004, REQ-005, REQ-010_

- [ ] 7. No egress
  - [ ] 7.1 TASK-013 Refuse egress and keep worker text out of diagnostics
    - Every request to send data out is refused. Diagnostics consist of fixed reasons and numbers.
    - Files: `EXEC/src/egress.rs`, `EXEC/tests/egress.rs`, `EXEC/tests/fixtures/injection-cases.json`.
    - Tests: instructions hidden in code, documents, file names, test output and `error.message`; a message shaped like a tool call; a marker in every diagnostic channel.
    - Done criteria: no untrusted input changes authority or expected results; nothing is sent; no worker text in a diagnostic.
    - Estimate: 2h. Dependencies: 1.7.
    - Design: DES-006.
    - _Requirements: REQ-002, REQ-005, REQ-006_

- [ ] 8. Project artifacts and retention
  - [ ] 8.1 TASK-014 Implement scoped storage and retention
    - Implement the file and retention rules of [UD-4](decisions/UD-4-persistence.md): scope on every operation, digests, expiry, reconciliation at start. No cache, no index, no restore.
    - Files: `EXEC/src/project.rs`, `EXEC/tests/project.rs`, `EXEC/tests/fixtures/project-cases.json`.
    - Tests: STORE-08 to STORE-14, STORE-19 to STORE-28, STORE-37 to STORE-40 and STORE-45 again with the Rust code; the only shared content is what the operator admitted; no cache exists.
    - Done criteria: access across tenants and across projects of one tenant fails; no path deletes cloud resources; a missing retention rule blocks the launch.
    - Fixture 3.2.46 of Spec 1, `integration/scoped-store/same-tenant-cross-project-denial`, moved here from BG-01 ([owner decision 1](../../../.workflow/ultracode/bg01-closure-2026-12-31/decisions.md)). It isn't optional. It uses Spec 1's `DocumentStore` on this storage, never a synthetic or temporary one, and shows that:
      - another tenant gets nothing, and neither does another project of the same tenant;
      - the authorized project gets its document;
      - a missing, ambiguous or unauthorized reference is an error and never falls back to another document.
    - Estimate: 4h without that fixture. Dependencies: 1.7.
    - Design: DES-007.
    - _Requirements: REQ-001, REQ-006, REQ-007, REQ-010_

- [ ] 9. BehavioralResult completion and protected verification
  - [ ] 9.1 TASK-015 Implement trusted verification control using delivered contracts
    - Consume real Spec 1 structural/semantic/results/errors without redefining schemas; bind exact candidate/suite/configuration/policy/attempt; enforce independent observation provenance ([open risk](decisions/UD-1-isolation.md#open-risks)); run Spec 1's validators only in a limited child process ([rule](decisions/UD-5-budgets.md#accounting)); never read a `BehavioralResult` from worker output, although the type can be deserialized; return non-accepting obligation diagnostics and acceptance intents only.
    - Fill `verification_result` and `test_results` of a `BehavioralResult` only from the validated verification result of the bound attempt. Before any acceptance intent, compare both with that document and refuse a mismatched or stale projection. Moved here on 2026-12-25 from Spec 1 task 9 and Req 8.6 ([ruling D1](../../../.workflow/ultracode/spec1-closure-2026-12-22/final-report.md#rulings-of-2026-12-25)); Spec 1 does not check it.
    - Files: `EXEC/src/verifier.rs`, `EXEC/tests/verifier.rs`, `EXEC/tests/fixtures/verification-cases.json`.
    - Tests: Deferred/EvidenceComplete non-acceptance, unknown/failed/skipped/stale/missing evidence, false pass/import shadowing, assertion removal, candidate substitution, a suite other than the admitted one, unauthorized approval; a projection that differs from its document in the reference, in any field of a test, or by a missing, added or reordered test, or that belongs to an earlier attempt; include valid positive candidate.
    - Done criteria: actual contracts compile, all mapped outcomes are representable, every declared seeded critical defect blocked/rejected, no mismatched or stale projection reaches an intent, valid reference path produces only an intent pending final commit; mocks alone cannot establish observation authenticity.
    - Estimate: 4h conditional slice. Dependencies: 1.7.
    - Design: DES-008.
    - _Requirements: REQ-004, REQ-006, REQ-008, REQ-009, REQ-010_

- [ ] 10. Audit integrity and durability
  - [ ] 10.1 TASK-016 Implement the approved audit persistence contract
    - Persist linked admission/transition/approval/budget records with project authorization and approved retention; detect tampering/missing links; return durability receipts and explicit write uncertainty.
    - Files: `EXEC/src/audit.rs`, `EXEC/tests/audit.rs`, `EXEC/tests/fixtures/audit-cases.json`.
    - Tests: STORE-01, STORE-05 to STORE-07, STORE-15, STORE-16, STORE-34 to STORE-36, STORE-43 and STORE-44 again with the Rust code; append failure/timeout, duplicate identity, forged worker records, project access, secrets excluded, expired content reference still honestly unavailable.
    - Done criteria: approved backend's real persistence tests pass; failure never produces a durability receipt; emergency cleanup can proceed without waiting on this port.
    - Estimate: 4h conditional slice. Dependencies: 1.7.
    - Design: DES-009.
    - _Requirements: REQ-005, REQ-007, REQ-009, REQ-010_

- [ ] 11. Checkpoints and authoritative terminal state
  - [ ] 11.1 TASK-017 Implement ordered cancellation, recovery and acceptance commitment
    - Implement state transition table/CP-0–CP-4, current-policy/accounting/effect checks, immutable terminal attempts, and acceptance ordering. Document transient versus permanent failures; no blanket retry or replay of uncertain writes.
    - Files: `EXEC/src/recovery.rs`, `EXEC/tests/recovery.rs`, `EXEC/tests/fixtures/checkpoint-cases.json`.
    - Tests: STORE-02 to STORE-04, STORE-17, STORE-18, STORE-29 to STORE-33, STORE-41, STORE-42, STORE-46 to STORE-53 again with the Rust code; every permitted/forbidden transition, cancellation-before/after-commit, unknown cleanup/effects, corrupt checkpoint, late old-attempt output, retry budget preservation, duplicate commit readback.
    - Done criteria: model/state tests demonstrate safe continuation or terminal blocker at each boundary; final ordering/durability must still pass real integrated fault injection in 12.2.
    - Estimate: 4h. Dependencies: 1.7.
    - Design: DES-010.
    - _Requirements: REQ-001, REQ-003, REQ-005, REQ-008, REQ-009, REQ-010_

- [ ] 12. Integrate and qualify the selected execution profile
  - [ ] 12.1 TASK-018 Wire the real modules and verify end-to-end authority boundaries
    - Parent integration owner alone updates shared registry/manifest/lock surfaces. Wire real ports; run admitted input → produced candidate → independent verification → approval → durable commit, plus no-approval/invalid-control paths. Preserve actual Spec 1 compatibility.
    - Files: `EXEC/src/lib.rs`, `EXEC/src/coordinator.rs`, `EXEC/tests/integrated.rs`, `EXEC/Cargo.toml`, `EXEC/Cargo.lock`.
    - Tests: valid candidate accepted, invalid candidate blocked, missing decision/retention/control denies launch, structural success never accepts, actual worker and verification cleanup gates commit.
    - Done criteria: whole crate builds/lints/tests; no production operations; real selected adapters—not only mocks—complete the positive path and reject unsafe authority paths.
    - Estimate: 4h. Dependencies: 2.1, 3.1, 4.1, 5.1, 6.1, 7.1, 8.1, 9.1, 10.1, 11.1.
    - Design: DES-001, DES-002, DES-003, DES-004, DES-005, DES-006, DES-007, DES-008, DES-009, DES-010.
    - _Requirements: REQ-001, REQ-002, REQ-003, REQ-004, REQ-005, REQ-006, REQ-007, REQ-008, REQ-009, REQ-010_
  - [ ] 12.2 TASK-019 Qualify AC-05 and AC-08 under adversarial failure injection
    - Execute protected-oracle/forged-result/stale-candidate cases and all CP-0–CP-4 before/after failures, including allocation, audit write, file operations and acceptance race. Record suite and executable identities.
    - Files: `EXEC/tests/acceptance_adversarial.rs`, `EXEC/tests/interruption.rs`, `qualification/ac-05-ac-08.md` under this spec directory for the report.
    - Tests: ISO-10 and ISO-11; every seeded critical defect rejected/blocked plus a valid accepted reference; every declared checkpoint yields valid resumption or explicit terminal blocker; no stale attempt pass reuse.
    - Done criteria: real integrated-profile evidence satisfies AC-05/08 scope or gates remain MISSING/failed; distinguish unavailable observer evidence from a pass.
    - Estimate: 4h per approved bounded fixture slice. Dependencies: 12.1.
    - Design: DES-001, DES-003, DES-005, DES-008, DES-009, DES-010.
    - _Requirements: REQ-001, REQ-003, REQ-004, REQ-005, REQ-006, REQ-008, REQ-009, REQ-010_
  - [ ] 12.3 TASK-020 Qualify AC-06 and measured limits on the selected profile
    - Run T-01–T-06 containment/access cases including malicious signed packs, startup/build scripts, host files/sockets, cross-project access and run-serving core egress. Capture offline traffic with tested positive observer controls.
    - Files: `EXEC/tests/containment_adversarial.rs`, `EXEC/tests/offline.rs`, `qualification/ac-06-profile.md` under this spec directory for the report.
    - Tests: ISO-00 to ISO-09, ISO-12, LIM-00 to LIM-08, CRED-01 to CRED-06, CRED-08 and IPC-20 again with the engine; zero forbidden accesses and zero run-attributable outbound traffic offline; approved budget boundary/overshoot checks; data without a retention rule or after its deletion is not accessible.
    - Done criteria: supported-profile report states observer coverage, measured limits, environment identities and residual risks; no extrapolation to untested Linux/macOS/CI profiles.
    - Estimate: 4h per approved bounded fixture slice. Dependencies: 12.1.
    - Design: DES-001, DES-002, DES-003, DES-004, DES-005, DES-006, DES-007.
    - _Requirements: REQ-001, REQ-002, REQ-003, REQ-004, REQ-005, REQ-006, REQ-007, REQ-009_
  - [ ] 12.4 TASK-021 Verify restore/runbooks and produce release-readiness evidence
    - **Blocked** until the owner decides about backups: without them there is nothing to restore, and REQ-009.9 can't be met.
    - Drill audit/project restore, quarantine cleanup, cancellation and uncertain-commit recovery in a disposable environment. Link actual signed-build evidence, dependency inventory/provenance, supported-profile qualification and named compatibility ownership. This task does not publish a release.
    - Files: `docs/execution-isolation-runbook.md`, `qualification/restore-report.md`, `qualification/release-readiness.md` (qualification reports under this spec directory).
    - Tests: restored deletion restrictions and audit chain checked before access; signatures/inventory/provenance match tested executable identities; runbook steps produce recorded outcomes.
    - Done criteria: AC reports, restore evidence, ownership and license/dependency review are complete and reproducible; unavailable signing/restore evidence remains explicit blocker. No publication/deployment without separate authorization.
    - Estimate: 4h. Dependencies: 12.2, 12.3.
    - Design: DES-004, DES-007, DES-009, DES-010.
    - _Requirements: REQ-004, REQ-007, REQ-009, REQ-010_

## Notes

- The tasks of wave 1 have separate files and read the frozen `model.rs`. Only 12.1 changes `lib.rs`, the manifest and the lock file.
- A task is done when its tests, the whole crate's tests, format and lint pass and its requirements were read again. A test with mocks alone never proves isolation, durability or the origin of an observation.
- Commands once the crate exists: `cargo test --manifest-path crates/clouddialect-execution/Cargo.toml --locked --offline`, `cargo fmt --check` and `cargo clippy -- -D warnings`.
- Nobody commits, pushes, publishes, deploys or starts a container without the authorization for it.

## Task Dependency Graph

Kiro canonical waves reference **parent** IDs; each parent completes only when all its children meet their done criteria. Three parent scheduling levels, no circular dependencies:

```json
{
  "waves": [
    { "id": 0, "tasks": ["1"] },
    { "id": 1, "tasks": ["2", "3", "4", "5", "6", "7", "8", "9", "10", "11"] },
    { "id": 2, "tasks": ["12"] }
  ]
}
```

Explicit leaf prerequisites (all listed edges are binding):

```text
1.1 → 1.2
1.1 → 1.3
1.1 → 1.5
1.1 → 1.6
1.1 → 1.7
1.2 → 1.7
1.3 → 1.7
1.4 → 1.7
1.5 → 1.6
1.5 → 1.7
1.6 → 1.7
1.7 → 2.1
1.7 → 3.1
1.7 → 4.1
1.7 → 5.1
1.7 → 6.1
1.7 → 7.1
1.7 → 8.1
1.7 → 9.1
1.7 → 10.1
1.7 → 11.1
2.1 → 12.1
3.1 → 12.1
4.1 → 12.1
5.1 → 12.1
6.1 → 12.1
7.1 → 12.1
8.1 → 12.1
9.1 → 12.1
10.1 → 12.1
11.1 → 12.1
12.1 → 12.2
12.1 → 12.3
12.2 → 12.4
12.3 → 12.4
```

Parallel opportunities after prerequisites: `1.1 || 1.4`, and 1.2 up to IPC-19; `2.1 || 3.1 || 4.1 || 5.1 || 6.1 || 7.1 || 8.1 || 9.1 || 10.1 || 11.1` for disjoint module work and isolated test resources. `12.2 || 12.3` only with separate qualified test environments and observers; otherwise serialize. Source-safe parallel opportunities exceed 30% of leaves, but no concurrency benefit is claimed before effective resource isolation is verified.
