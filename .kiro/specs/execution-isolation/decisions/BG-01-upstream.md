# BG-01: is Spec 1 ready to build on?

Status: **OPEN**. Assessed again on 2026-12-28 against the code. TASK-006. REQ-001, REQ-004, REQ-008;
DES-004, DES-008.

The code is usable for a consumer, but three things are missing: some conformance evidence, a limit on
what validation may cost, and both owner approvals.

## What was checked

At commit `460f317735aadec4dad9e5922ba094c0b6c20ce2`; digests are in
[upstream-compatibility.md](../qualification/upstream-compatibility.md).

| Question | Finding |
|---|---|
| Public Rust API | The [consumer probe](../../../../scripts/verification/execution-isolation/upstream_signatures.rs) compiles as part of the crate's tests. It covers types, fields and signatures, not every public item. |
| Schemas and catalog | Five schemas at 1.0.0, one catalog digest. 18 of the 38 file digests recorded in October no longer match; the new table replaces them. |
| Structural and semantic validation | Implemented; 352 Rust tests pass |
| Conformance | 103 fixtures pass. Missing: 3.2.41 with the network off, and 3.2.46 (access between projects) |
| Completeness of evidence | Implemented. `Deferred`, `EvidenceComplete` and `Blocked` are all outcomes, and **none of them accepts anything**. There is no "passed" outcome. |
| Behavioral acceptance | Not in Spec 1. Filling and checking `verification_result` and `test_results` is TASK-015. |
| Spec 1's own tasks | 22 of 26 closed; 16, 21, 22 and 26 are open |

## Rules for the consumer

- Structural success isn't semantic success, and neither is acceptance. Conversions between them don't
  compile.
- `BehavioralResult` can be deserialized and has public fields. The core never reads one from a worker;
  it only builds its own.
- A capability in a manifest is a wish, an approval in a document is a claim, and an extension grants
  nothing.
- The store that the core passes in must know tenant and project. Spec 1 doesn't check that.
- Error texts quote documents. These raw descriptions are transient-only: they may be shown to the
  caller who owns the document, and are never stored, logged or exported.

## Needed to close

| | Open point | Who |
|---|---|---|
| 1 | **A circle.** Fixture 3.2.46 needs a real project store. That store is TASK-014, which waits for this gate. Proposal: check it in TASK-014, as ruling D1 did for the projection of results. The criterion stays and just moves. | Owner decides |
| 2 | 3.2.41 with the network off. It can run inside the [isolation experiment](../qualification/isolation-plan.md). | Owner approves the run |
| 3 | Requirement 11.3 of Spec 1 (operations that a manifest doesn't cover) waits for BG-02, a gate of Spec 3. Proposal: it isn't part of BG-01, because Spec 2 doesn't use it. | Owner decides |
| 4 | Validation can need gigabytes for a small hostile document. Spec 2 contains that with a [limited process](UD-5-budgets.md#accounting); LIM-08 has to prove it. Repairing Spec 1 as well is an older open decision. | LIM-08; owner |
| 5 | The license scan rejected 20 dependencies in October and wasn't repeated in December, because the tool isn't installed here. | Owner reviews |
| 6 | The five questions of October (result fields, capabilities, verification configuration, catalog override, export locations) are answered in the code. Nobody has signed that off. | Both approvals |

## Closure record required

BG-01 closes when this table is complete for **one** commit. A later change to Spec 1 needs a new check.

| Entry | Now |
|---|---|
| Commit, crate version, digests of API, schemas and catalog | Recorded, see above |
| Points 1 to 6 settled | MISSING |
| Conformance and consumer tests at that commit | Pass, without 3.2.41 and 3.2.46 |
| Approval by the owner of Spec 1 | MISSING |
| Approval by the owner of Spec 2 | MISSING |

Superseded: the [inventories of October 2026](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/decisions/BG-01-upstream.md)
and the [prerequisite plan](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/decisions/BG-01-prerequisite-plan.md).
