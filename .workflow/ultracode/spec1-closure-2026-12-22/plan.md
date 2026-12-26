# Spec 1 closure run — 2026-12-22

## Objective and authority
User request: work the remaining uncompleted spec tasks with the ultracode
workflow. Baseline `6a70dd5`, clean tree. Authorized: local implementation, tests,
documentation, commits and pushes to the session's designated branch only.
**Not** authorized, because nothing in the request names them: native/network
isolation probes, provider calls, any UD-1–UD-5/BG approval, license-policy
changes, releases, Spec 2/3 runtime code, pull requests.

## Triage of every unchecked numbered task
| Spec | Open | Disposition |
|---|---|---|
| contracts-evidence-foundation | 2–12, 15 | Audit each acceptance criterion; close only with a named, mutation-sensitive check |
| contracts-evidence-foundation | 21, 22 | Implement batch 3.2.47 as a candidate; 3.2.41 (native) and 3.2.46 (real backend) stay open |
| contracts-evidence-foundation | 26 | Blocked: owner kept the license policy on 2026-10-29 |
| execution-isolation | all 21 | Blocked: UD-1–UD-5 and BG-01 owner decisions |
| python-oss-to-s3-pack | all 17 | Blocked: UD-1–UD-5, BG-01–BG-03 |

## Eval contract (fixed before source changes)
| Criterion | Grader / pass signal |
|---|---|
| Existing behavior preserved | Complete Rust suite, all prior fixtures, clippy `-D warnings`, fmt, Python suites |
| Req 8.5 statement delivered | New test RED before, GREEN after; schemas otherwise unchanged |
| 3.2.47 delivered honestly | Decoy catalog proven to reject the input, environment proven present in the child, embedded identity unchanged; an env-reading mutant must fail |
| Two independent validators (Req 1.1, NFR-1) | Python `jsonschema`/`tomllib` verdicts agree with recorded oracles; every divergence is named and explained |
| Task closure is not test-name matching | One deliberate defect per task criterion must be killed by the mapped tests; survivors reported and fixed or the task stays open |
| No false gate closure | Checkbox diff reviewed; Spec 2/3 numbered tasks unchanged |

Correction (same day): this plan first called 3.2.47 "ungated". The fixture
inventory lists it as `draft-not-approved` with an `owner-approval` dependency and
a `runner-setup-amendment` gate. It is therefore an unadmitted candidate.

Limits: one independent read-only reviewer, one consolidated repair pass, no recursion.
