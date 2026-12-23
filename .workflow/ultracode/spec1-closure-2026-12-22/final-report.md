# Spec 1 closure run: final report

**Status: partial.** One untracked requirement gap is closed, a second is
narrowed, and one fixture batch is implemented but not admitted. No numbered task
was closed in any spec.

## Delivered
| Item | Result |
|---|---|
| Req 8.5 | Every document schema now states that a structurally valid document never, by itself, establishes migration correctness. The test failed first, then passed. |
| Req 1.1, NFR-1 (partly) | `cross_validate.py` compares the recorded fixture verdicts with Python `jsonschema` (80 JSON fixtures) and `tomllib` (22 TOML files, syntax only). Ten verdicts differ, each listed with its reason. |
| Batch 3.2.47 | One fixture shows that JSON validation and the static schema accessor ignore hostile catalog variables. It is an unadmitted candidate: the inventory requires owner approval. |
| Tasks 4, 10, 15 | Four loose tests are tighter. Each required `content_hash` is removed in turn, a reported parse offset must be within one byte of the failure (a constant 0 used to pass), a document without a version must give no second error that a guessed schema would add, and fidelity labels are read from TOML values. The code was already correct, so there was no failing run first. |

## Eval contract outcome
| Criterion | Outcome |
|---|---|
| Existing behavior preserved | Met. See the checks below. |
| Req 8.5 delivered | Met. |
| 3.2.47 delivered honestly | Met for JSON validation. Four environment-reading variants failed the fixture; two outside that path did not ([variants](results/batch-3.2.47-variants.txt)). |
| Two independent validators | Met for the fixture corpus only. |
| A planted defect per task criterion | **Not met: this check has not been run.** Tasks 2–12 and 15 therefore stay open. |
| No false gate closure | Met. No numbered checkbox changed in any spec. |

## Checks on the final tree
| Check | Result |
|---|---|
| Rust suite, `--locked --offline` | 294 tests passed, including doctests; 102 fixtures (101 admitted, 1 candidate) |
| `cargo fmt --check`, `cargo clippy --all-targets -- -D warnings` | Clean |
| Python: `tests/`, release tooling, offline proposals, hosted preflight, example workload | 23, 7, 3, 24 and 17 tests passed |
| `cross_validate.py`; embedded-schema test of `verify-p0.py` | Passed |

Not run: the planted-defect check, coverage, `cargo-deny`, Spec 3's
`check_docs.py` (it already failed at the baseline), and any native or
network-disabled probe.

## Independent review
One read-only reviewer examined the uncommitted tree. It confirmed the Req 8.5
and 3.2.47 results and refuted part of the second-validator claim. After its
report, one repair pass followed, plus a guard against TOML 1.1 parsers. No
second review was made.

| Finding | Disposition |
|---|---|
| The TOML comparison never read the oracles; four recorded verdicts contradict `tomllib` | Fixed, test first. The four are now listed. |
| Two listed divergences were not divergences; the script's date check was too lenient | Fixed, test first. |
| The comparison notices few schema regressions (the reviewer measured 51 of 302 single-keyword deletions) | Claim narrowed. It is not a schema regression suite. |
| The static accessor and `ManifestValidator` could read the variables unnoticed | Accessor now checked. Manifests stay uncovered, and the claim says so. |
| The Spec 2 upstream record, fixture inventory and traceability wording were stale | Corrected. No approval status was changed. |
| `content_hash.value` has no whitespace guard, so Python accepts a trailing newline that Boon rejects | Left as is: a schema rule change needs a version decision. |

## Why each numbered task is still open
| Tasks | Reason |
|---|---|
| Spec 1: 2–8, 10–12, 15 | Each criterion was read against a passing test, but the planted-defect check has not been run. |
| Spec 1: 9 | As above, and "projection mismatch is rejected" has no check. See decision 1. |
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

## Consequences and disclosures
- The five schema files changed, so the identities the Spec 2 record binds at
  `8ba032e` no longer match. The current catalog digest is
  `63d19c97a4e746cbe8fde66aa46c953f514ebeb677957aabe8e2192fd623cbfa`.
- `format_version` stays 1.0.0 because the owner attested that nothing has been
  published. A `description` is an annotation and changes no verdict.
- `cross_validate.py` needs Python 3.11 to 3.14. From 3.15 `tomllib` parses TOML
  1.1, and the check fails there rather than overstate its result.
- `rtk` was not installed, so commands ran without the prefix `CLAUDE.md` asks for.
