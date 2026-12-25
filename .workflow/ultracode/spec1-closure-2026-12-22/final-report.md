# Spec 1 closure run: final report

**Status: partial.** Eleven Spec 1 tasks are closed: 2–8, 10–12 and 15. Four stay
open there (9, 21, 22 and 26), and so does every task in Specs 2 and 3. Two
untracked requirement gaps are closed and a third is narrowed. One fixture batch
is admitted, and another is implemented but not admitted.

**Corrected on 2026-12-24.** A second review found a bug behind task 10's tick and
several claims in this report that went too far. The bug is fixed and the claims
are corrected below; see [What the first version got wrong](#what-the-first-version-got-wrong).

**Extended on 2026-12-24.** The owner decided that unresolvable references inside a
contract must be rejected. They now are; see
[References inside a contract](#references-inside-a-contract).

**Extended on 2026-12-25.** The owner approved the conformance fixture that Req 1.3
names. It is batch 3.2.61 ([record](results/batch-3.2.61.json)).

## Delivered
| Item | Result |
|---|---|
| Req 8.5 | Every document schema now states that a structurally valid document never, by itself, establishes migration correctness. The test failed first, then passed. |
| Req 11.1, error positions | When a document repeats a member, `byte_offset` now gives its place in the whole document. It used to count from the start of the object inside, so it was wrong for nested objects and after leading whitespace. The test failed first, then passed. |
| Req 1.3, references inside a contract | A contract fails if a reference in its `inputs` or `outputs` leads to no schema that the validator knows. The tests failed first, then passed. The conformance fixture that the requirement names was added later as batch 3.2.61; it fails on the old code and passes on the new. |
| Req 1.1, NFR-1 (partly) | `cross_validate.py` compares the recorded fixture verdicts with Python `jsonschema` (81 JSON fixtures) and `tomllib` (22 TOML files, syntax only). Eleven verdicts differ, each listed with its reason. |
| Batch 3.2.47 | One fixture shows that structural validation of one evidence record, the embedded catalog and the static schema accessor ignore hostile catalog variables. It is an unadmitted candidate: the inventory requires owner approval. |
| No network, environment, process or file access | A test checks that the library's source names no such API. This covers what the fixture does not: the loader, semantic validation and manifest validation. Dependencies were only read. |
| Tasks 2–8, 10–12, 15 | `mutation_audit.py` planted 138 defects against the criteria of tasks 2–12 and 15, and each was caught by the test named for it ([results](results/planted-defects.json)). Two criteria have none: nothing rejects a projection mismatch (task 9), and task 4's review of format migrations is a decision, not code. |
| The five schemas | The same script deleted all 729 rules and list entries one at a time. Tests noticed 674; the other 55 are implied by a neighbouring rule. It also made 313 edits that turn a rule too generous or too strict, and tests noticed every one. |
| Schema tests | At the baseline the schemas' own test files missed 305 of the 729 deletions. Before 2026-12-24 they also missed 170 of the 313 looser or stricter edits. New tests damage every field of a complete document of each kind, and try values at the edge of every string rule and closed list. |
| Other tests | For tasks 4, 10 and 15, three loose tests are tighter and one is new. The review added tests for mandatory extensions on newer minor versions, catalog admission, extension warnings beside errors, root keywords of supplied schemas, and extension fields inside nested objects. Work on batch 3.2.61 showed that no test noticed when validation went on after an unresolvable `$schema`; one does now. |
| Coverage | 95.4% of the lines of production code run in the tests, 91.4% of its functions. One file is below 80%: `mandatory_extensions.rs`, at 76.7%. The lines it misses guard against declarations that structural validation has already refused ([results](results/coverage-2026-12-24.json)) |

Apart from the position bug and the missing reference check, the validator and the
schemas were already correct where the new tests look, so those tests passed at once. The planted defects show
that they can fail.

## Eval contract outcome
| Criterion | Outcome |
|---|---|
| Existing behavior preserved | Met. See the checks below. The two intended changes are the corrected error position and the reference check. |
| Req 8.5 delivered | Met. |
| 3.2.47 delivered honestly | Met for what the fixture runs: structural validation, the embedded catalog and the static accessor. Variants of these that read the environment fail it ([first variants](results/batch-3.2.47-variants.txt)). |
| Two independent validators | Met for the fixture corpus only. |
| A planted defect per task criterion | Met since 2026-12-24 for every criterion of tasks 2–8, 10–12 and 15 that code can break. Task 9's projection criterion has no test to break, so task 9 stays open. |
| No false gate closure | Met. Only those eleven Spec 1 boxes and unit 2.6 of the implementation plan changed, and batch 3.2.61 was added as delivered. No box changed in Specs 2 and 3. |

## Checks on the final tree
| Check | Result |
|---|---|
| Rust suite, `--locked --offline` | 315 tests passed, including doctests; 103 fixtures (102 admitted, 1 candidate) |
| `cargo fmt --check`, `cargo clippy --all-targets -- -D warnings` | Clean |
| Python: `tests/`, release tooling, offline proposals, hosted preflight, example workload | 27, 7, 3, 25 and 17 tests passed |
| `cross_validate.py`; embedded-schema test of `verify-p0.py` | Passed |
| `mutation_audit.py` | 138 of 138 defects caught; 0 of 1042 schema edits left a gap |

Not run: `cargo-deny`, Spec 3's `check_docs.py` (it already failed at the
baseline), and any native or network-disabled probe.

## Independent reviews
**First review, 2026-12-22 to 23.** One read-only reviewer examined the uncommitted
tree. It confirmed the Req 8.5 and 3.2.47 results and refuted part of the
second-validator claim. One repair pass followed.

| Finding | Disposition |
|---|---|
| The TOML comparison never read the oracles; four recorded verdicts contradict `tomllib` | Fixed, test first. The four are now listed. |
| Two listed divergences were not divergences; the script's date check was too lenient | Fixed, test first. |
| The comparison notices few schema regressions (the reviewer measured 51 of 302 single-keyword deletions) | Claim narrowed. It is not a schema regression suite; the Rust schema tests now are. |
| The static accessor and `ManifestValidator` could read the variables unnoticed | Both are now checked, the first by the fixture and the second by the source test. |
| The Spec 2 upstream record, fixture inventory and traceability wording were stale | Corrected. No approval status was changed. |
| `content_hash.value` has no whitespace guard, so Python accepts a trailing newline that Boon rejects | Left as is: a schema rule change needs a version decision. |

**Second review, 2026-12-24, at the owner's request.** Three reviewers looked at the
eleven ticks and at everything written about them: one read the changes for bugs,
one compared each written claim with its evidence, and one tried to refute the
ticks by planting its own defects. They found no gate closed without cause and no
approval that was made up. No review by a person or a separate agent is recorded for the
repairs that followed, the reference check or its fixture. An automated Codex review of
[pull request 6](https://github.com/VincentChuWaiChow/CloudDialect/pull/6) reported no
findings at `736fb1e`; its comment does not say what it looked at.

| Finding | Disposition |
|---|---|
| `byte_offset` was wrong for repeated members, so task 10's tick did not hold | Fixed, test first. The new test repeats a member in every core object of every document kind. |
| Three errors in `mutation_audit.py` | Fixed in `aa2fa9a`. |
| Schema tests missed rules made looser or stricter | Fixed: they missed 170 of 313 such edits, now none. |
| Nothing noticed if mandatory extensions stopped blocking newer minor versions, if a catalog mapped one URI twice, or if a warning was lost beside an error | Tests added. The code was right. |
| Four criteria had no planted defect: networking, format migration, an absent `$schema`, build versions | Three added. The fourth is a decision that no test can check. |
| A document with an unresolvable `$ref` in `inputs` passes, against Req 1.3 | Fixed, test first, on the owner's decision. |
| The preflight tests would accept any invented `signal` or `sys` name | Test added. |
| Preflight approvals did not name what the plan requires | Recorded ([record](results/hosted-preflight-2026-12-24.json)). |
| Overstated or stale wording, here and in other documents | Corrected. |

## What the first version got wrong
- It ticked task 10 although the reported position of a repeated member was wrong.
- It said that every criterion had a planted defect. Four had none.
- It said that the schema tests first missed 295 of 729 deletions. That was the
  count after the first new tests; at the baseline it was 305.
- It said that JSON validation ignores the catalog variables. The fixture runs
  structural validation only.
- It said that the owner attested that nothing has been published. The owner's
  recorded words are narrower; see below.

## References inside a contract
The owner's decision of 2026-12-24 was to reject unresolvable references. The
[compatibility policy](../../../docs/compatibility-policy.md#references-in-inputs-and-outputs)
states the rules, and the [evidence](results/req-1.3-references.txt) shows how they were
tested. No dependency, schema or earlier fixture changed. The fixture of batch 3.2.61
shows that the contract fails and that the error names the URI. It cannot show that
nothing else is validated, because the rest of its contract is valid; a Rust test does.

Three points are readings or choices of this run, not the owner's words:

- **What counts as resolvable.** Req 1.2 says "exclusively from the Bundled Schema
  Catalog". Taken literally, that rejects `#/$defs/x` and JSON Schema's own dialects,
  because the catalog index lists neither. Both pass here. Nothing is fetched for either.
- **Targets under unknown keywords fail**, such as OpenAPI's `#/components/schemas/x`.
  Draft 2020-12 calls them undefined or says not to rely on them; the pinned engine
  accepts them. Allowing them later breaks nobody; forbidding them later would. The
  rule holds inside the two fields. In the catalog and the dialects the engine decides.
- **Ambiguous names fail.** If two schemas claim an address or an anchor, a reference to
  it is rejected. Draft 2020-12 says that validators should raise an error then.

Contracts that passed before can fail now, and so can the manifests that refer to them.
After a release that would be a MAJOR change under the compatibility policy. That there
has been none rests on the owner's statement; see
[Consequences and disclosures](#consequences-and-disclosures).

## Hosted preflight
The owner approved two metadata-only runs on 2026-12-24. The first failed on a bug
in the collector and says nothing about KVM. The second found that `/dev/kvm` is
visible on GitHub's `ubuntu-24.04` runner. Nothing opened it, no gate closed, and a
hosted runner stays a poor basis for the supported profile
([details](../../../.kiro/specs/execution-isolation/qualification/isolation-plan.md#runs-on-2026-12-24)).
`master` still has the broken collector.

## Why the other numbered tasks are still open
| Tasks | Reason |
|---|---|
| Spec 1: 9 | "Projection mismatch is rejected" has no check. The other criteria have planted defects that were caught. See decision 1. |
| Spec 1: 21, 22 | 3.2.41 needs a network-disabled run (G-NATIVE), 3.2.46 needs a real Spec 2 backend, and 3.2.47 needs owner approval. |
| Spec 1: 26 | The recorded license scan rejects 20 dependencies under the seven-license policy the owner kept on 2026-10-29. |
| Spec 2: all 21 | UD-1 to UD-5 and BG-01 are open. |
| Spec 3: all 17 | UD-1 to UD-5 and BG-01 to BG-03 are open. |

## Decisions for the owner
1. **Task 9, projection mismatch.** The task says a mismatch is rejected. The
   `tasks.md` overview puts the full `BehavioralResult` implementation out of
   scope, and the traceability table gives the comparison to a later verifier.
   Nothing in Spec 1 fills the projection. Recommendation: move the criterion to
   Spec 2.
2. **TOML 1.1.** The locked `toml_parser` 1.1.5 and `toml_datetime` 0.7.5 accept
   all six forms that TOML 1.1 added, so a manifest can pass here and be
   unreadable to a TOML 1.0 parser. NFR-1.2 says any TOML 1.0 parser can read a
   valid manifest; plan unit 2.7 says not to reject later syntax unless the
   requirement says so. Locking 1.0.5 and 0.7.4 instead rejects all six and passes
   the complete suite ([probe](results/toml-1.1-probe.txt)). It was not applied:
   `G-DEPS` bars silent dependency changes, and earlier evidence binds the
   lockfile hash. Recommendation: pin both in `Cargo.toml`, because consumers do
   not use this lockfile. That form is untested.
3. **Batch 3.2.47.** Approve or reject the runner setup and exact oracle.
4. **Req 6.5, identifier creation.** The framework must assign identifiers, but no
   code creates documents, and only tests use the shipped `uuid` dependency.
   Either approve a small creation function or assign creation to producers.
5. **Req 11.3 and Spec 3 BG-02, uncovered operations.** No method accepts a list of
   the operations the source uses, so `unsupported` cannot be returned for one
   that a pack omits. Task 16 is ticked although its note says this is unfinished.
   Recommendation: reopen it.
6. **Schema version review.** `CLAUDE.md` asks for one after a schema change. The
   five schemas gained one `description` each, which changes no verdict.

## Consequences and disclosures
- The five schema files changed, so the identities the Spec 2 record binds at
  `8ba032e` no longer match. The current catalog digest is
  `63d19c97a4e746cbe8fde66aa46c953f514ebeb677957aabe8e2192fd623cbfa`.
- `format_version` stays 1.0.0 on the owner's statement of 2026-10-22: this is a
  new project and its examples are the first MVP versions. The record calls that
  statement no independent audit of publication. It predates the schemas' merge to
  `master` on 2026-10-23, and nobody has confirmed it since. Task 4's review of
  format migrations rests on the same statement.
- Task 8 is closed without a network-disabled run. That run belongs to task 21.
- The four schemas embedded in `design.md` differ from the delivered ones, which
  are stricter in three places. Identifiers must be lowercase version 4 UUIDs.
  Index entries need a valid version. An obligation with valid evidence fails if it
  also carries a malformed assumption, and one with a valid assumption fails if it
  also carries an empty or wrongly typed `evidence_refs`. The version pattern is
  written differently too, because the design's uses a look-ahead that the locked
  `regex` crate does not support. Apart from the Req 8.5 descriptions, the design
  was not changed.
- Known limits, left as they are and checked by running
  ([output](results/open-points-2026-12-24.txt)). An extension value of `1e400`, a
  lone surrogate such as `"\ud800"`, or more than 126 nested arrays makes the whole
  document `unparseable`. A catalog index with version `1.0.0+build.1` passes
  structural validation, but no snapshot can be built from it. An approval time with
  a lowercase `t` passes. An unlisted `$ref` in a schema that the caller supplies
  fails, but the message leaves the URI out, and an existing test requires that.
- Every error repeats the document's id, so a contract of 106 KB can take 800 MB. This
  is older than this run and was not changed. It matters once untrusted documents are
  validated.
- `cross_validate.py` needs Python 3.11 to 3.14. From 3.15 `tomllib` parses TOML
  1.1, and the check fails there rather than overstate its result.
- `rtk` was not installed, so commands ran without the prefix `CLAUDE.md` asks for.
