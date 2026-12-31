# BG-01: is Spec 1 ready to build on?

Status: **OPEN**. Assessed again on 2026-12-31 against the code, after
the owner's [decisions](../../../../.workflow/ultracode/bg01-closure-2026-12-31/decisions.md) of that day. TASK-006. REQ-001, REQ-004, REQ-008;
DES-004, DES-008.

The code is usable for a consumer, but four things are missing: 3.2.41 with the network off, the proof
that the limited process works (LIM-08), a merged commit with the repair of Spec 1, and both owner approvals.

## What was checked

At commit `460f317735aadec4dad9e5922ba094c0b6c20ce2`; digests are in
[upstream-compatibility.md](../qualification/upstream-compatibility.md). The repair of 2026-12-31 isn't
in that commit, so **this table has to be made again for the commit that BG-01 closes on**.

| Question | Finding |
|---|---|
| Public Rust API | The [consumer probe](../../../../scripts/verification/execution-isolation/upstream_signatures.rs) compiles as part of the crate's tests. It covers types, fields and signatures, not every public item. |
| Schemas and catalog | Five schemas at 1.0.0, one catalog digest. 18 of the 38 file digests recorded in October no longer match; the new table replaces them. |
| Structural and semantic validation | Implemented; 352 Rust tests pass, and 366 with the repair |
| Conformance | 103 fixtures pass, also with the repair. Missing: 3.2.41 with the network off. 3.2.46 (access between projects) belongs to TASK-014 |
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
| 1 | Fixture 3.2.46 needs a real project store, which is TASK-014, and that waits for this gate. **Decided:** the criterion moved to [TASK-014](../tasks.md) and stays mandatory there. | Settled for BG-01; not yet shown |
| 2 | 3.2.41 with the network off. **Decided:** it becomes a named case of the [isolation experiment](../qualification/isolation-plan.md). The case is written as a separate change and has not run. | Owner approves the run |
| 3 | Requirement 11.3 of Spec 1 (operations that a manifest doesn't cover) waits for BG-02, a gate of Spec 3. **Decided:** it isn't part of BG-01, because nothing in Spec 2 uses it; Spec 3 does. Once it is implemented, the public API changes, so Spec 2 has to check its compatibility again. | Settled for BG-01 |
| 4 | Validation could need gigabytes for a small hostile document. **Decided:** Spec 1 gets repaired, and the [limited process](UD-5-budgets.md#accounting) stays mandatory, because many independent errors [still cost much memory](../../../../docs/compatibility-policy.md#documents-from-outside). The repair is written and tested, but not merged. | Owner reviews the repair; LIM-08 |
| 5 | The license scan still rejects 20 dependencies ([scan](../../../../.workflow/ultracode/bg01-closure-2026-12-31/results/license-scan.txt)). **Decided:** that blocks every release (Spec 1, task 26), not this gate. TASK-007 needs a recorded license review before it adds dependencies. | Settled for BG-01 |
| 6 | The five questions of October (result fields, capabilities, verification configuration, catalog override, export locations) are answered in the code. Nobody has signed that off. | Both approvals |

## Closure record required

BG-01 closes when this table is complete for **one** commit. A later change to Spec 1 needs a new check.

| Entry | Now |
|---|---|
| Commit, crate version, digests of API, schemas and catalog | MISSING for a commit with the repair |
| Points 1 to 6 settled | MISSING: 2, 4 and 6 |
| Conformance and consumer tests at that commit | MISSING. They pass on the proposed repair, except 3.2.41 |
| LIM-08 and 3.2.41 at that commit | NOT RUN |
| Approval by the owner of Spec 1 | MISSING |
| Approval by the owner of Spec 2 | MISSING |

Superseded: the [inventories of October 2026](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/decisions/BG-01-upstream.md)
and the [prerequisite plan](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/decisions/BG-01-prerequisite-plan.md).
