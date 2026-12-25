# Spec 1 closure run: final report

**Status: partial.** Twelve Spec 1 tasks are closed: 2–12 and 15. Four stay open there
(16, 21, 22 and 26), and so does every task in Specs 2 and 3.

| Date | Step |
|---|---|
| 2026-12-22 to 23 | The run, its first review and one repair pass. |
| 2026-12-24 | A second review found a bug behind task 10's tick and claims in this report that went too far. The owner decided that unresolvable references inside a contract must fail. |
| 2026-12-25 | The owner approved batch 3.2.61 and then sent a third review, with [four findings](#third-review-2026-12-25) and [six rulings](#rulings-of-2026-12-25). This version covers both. |

## Delivered
| Item | Result |
|---|---|
| Req 1.3, references inside a contract | A contract fails if a reference in its `inputs` or `outputs` leads to no schema that the validator knows, or if an address or anchor there is ambiguous. See [below](#references-inside-a-contract). |
| Req 6.5, identifiers | `new_document_id()` returns a version 4 UUID. A test creates 10,000 documents in four processes, and no two share an identifier. |
| Req 8.5 | Every document schema now states that a structurally valid document never, by itself, establishes migration correctness. |
| Req 11.1, error positions | When a document repeats a member, `byte_offset` now gives its place in the whole document. It used to count from the start of the object inside, so it was wrong for nested objects and after leading whitespace. |
| NFR-1.2, TOML 1.0 | A manifest with syntax that only TOML 1.1 has is refused, whichever parser version is locked. |
| Req 1.1, NFR-1 (partly) | `cross_validate.py` compares the recorded fixture verdicts with Python `jsonschema` (81 JSON fixtures) and `tomllib` (22 TOML files, syntax only). Eleven verdicts differ, each listed with its reason. |
| Batch 3.2.47 | One fixture shows that structural validation of one evidence record, the embedded catalog and the static schema accessor ignore hostile catalog variables ([record](results/batch-3.2.47.json)). |
| Batch 3.2.61 | One fixture shows that a contract with an unknown `$ref` fails and that the error names the URI ([record](results/batch-3.2.61.json)). |
| Catalog admission | A catalog is refused if a schema nested in one of its schemas takes the address of a built-in JSON Schema dialect. |
| No network, environment, process or file access | A test checks that the library's source names no such API. This covers what the fixture does not: the loader, semantic validation and manifest validation. Dependencies were only read. |
| Tasks 2–12 and 15 | `mutation_audit.py` planted 174 defects, 15 of them in the TOML 1.0 rule and the others against the criteria of these tasks. Each was caught by the test named for it ([results](results/planted-defects.json)). One criterion has none: task 4's review of format migrations is a decision, not code. |
| The five schemas | The same script deleted all 729 rules and list entries one at a time. Tests noticed 674; the other 55 are implied by a neighbouring rule. It also made 313 edits that turn a rule too generous or too strict, and tests noticed every one. |
| Schema tests | At the baseline the schemas' own test files missed 305 of the 729 deletions, and before 2026-12-24 also 170 of the 313 looser or stricter edits. New tests damage every field of a complete document of each kind, and try values at the edge of every string rule and closed list. |
| Comparisons that stay | `reference_cases.py` and `toml_cases.py` write random cases with the answers of other implementations. 400 of each run with the tests, and one command writes more. |
| Coverage | 95.6% of the lines of production code run in the tests, 92.3% of its functions. One file is below 80%: `mandatory_extensions.rs`, at 76.7%. The lines it misses guard against declarations that structural validation has already refused ([results](results/coverage-2026-12-25.json)) |

Every fix was made test first. Most of the other new tests passed at once, because the code
was already right where they look. The planted defects show that they can fail.

## Eval contract outcome
| Criterion | Outcome |
|---|---|
| Existing behavior preserved | Met. The library on `master` and this one give the same result for all 101 fixtures of `master`. The intended changes are the corrected error position and the stricter checks; the [version review](version-review.md) says whom they affect. |
| Req 8.5 delivered | Met. |
| 3.2.47 delivered honestly | Met for what the fixture runs. Variants of the library that read the variables there fail it ([evidence](results/batch-3.2.47-runner.txt)). |
| Two independent validators | Met for the fixture corpus only. |
| A planted defect per task criterion | Met for every criterion of tasks 2–12 and 15 that code can break. |
| No false gate closure | Met. In Spec 1, twelve boxes and unit 2.6 of the implementation plan were closed, two fixture batches were admitted, and task 16 was reopened. No box changed in Specs 2 and 3. |

## Rulings of 2026-12-25
The owner sent a review of [pull request 6](https://github.com/VincentChuWaiChow/CloudDialect/pull/6)
that rules on the six decisions this report had left open. It calls the rulings
recommendations. This run took them as the owner's decisions, because the owner sent them
as the answer to those questions.

| Ruling | What was done |
|---|---|
| D1: move the comparison of a filled projection to Spec 2 | Task 15 of Spec 2 has it now and stays open. Req 8.6 and both task lists changed together (`62d03ce`). Every Spec 1 outcome is still non-accepting. Task 9 is closed. |
| D2: enforce TOML 1.0; try the older parsers | The parsers were tried and not adopted: a manifest of about 19 KB crashes them, and the locked ones survive it. The validator now refuses TOML 1.1 syntax itself (`e6fda8d`, [evidence](results/toml-1.0-enforcement.txt)). |
| D3: approve batch 3.2.47 once the runner's time limit and paths are right | Both were wrong. The fixture's setup ran outside the limit and could hang forever, and on Windows the fixture always failed. A copied checkout could also be tested against the first one's files. All three are fixed (`48f9bc4`), and the batch is admitted (`474fc98`). It claims nothing about native isolation. |
| D4: create identifiers in the core | `new_document_id()` uses the existing `uuid` dependency (`a7c7f43`). It only adds to the public API, so the unpublished crate stays at 0.1.0. |
| D5: reopen task 16 | Done, with the missing part of Req 11.3 among its criteria (`50ba4ee`). |
| D6: approve the five descriptions; keep 1.0.0 only if no earlier format was published; review the stricter checks | The descriptions are approved. GitHub shows no earlier release, but the owner still has to confirm the rest. The [version review](version-review.md) also covers the stricter checks (`4220962`). |

## Checks on the final tree
| Check | Result |
|---|---|
| Rust suite, `--locked --offline` | 331 tests passed, including doctests; 103 fixtures, all admitted |
| `cargo fmt --check`, `cargo clippy --all-targets -- -D warnings` | Clean |
| Python: `tests/`, release tooling, offline proposals, hosted preflight, example workload | 32, 7, 3, 25 and 17 tests passed |
| `cross_validate.py`; embedded-schema test of `verify-p0.py` | Passed |
| `mutation_audit.py` | 174 of 174 defects caught; 0 of 1042 schema edits left a gap |

Not run: `cargo-deny`, Spec 3's `check_docs.py` (it already failed at the baseline), and
any native or network-disabled probe. The runner, its tests and all fixtures also passed
as a Windows build under Wine; nothing ran on Windows itself.

## Independent reviews
### First review, 2026-12-22 to 23
One read-only reviewer examined the uncommitted tree. It confirmed the Req 8.5 and 3.2.47
results and refuted part of the second-validator claim. One repair pass followed.

| Finding | Disposition |
|---|---|
| The TOML comparison never read the oracles; four recorded verdicts contradict `tomllib` | Fixed, test first. The four are now listed. |
| Two listed divergences were not divergences; the script's date check was too lenient | Fixed, test first. |
| The comparison notices few schema regressions (the reviewer measured 51 of 302 single-keyword deletions) | Claim narrowed. It is not a schema regression suite; the Rust schema tests now are. |
| The static accessor and `ManifestValidator` could read the variables unnoticed | Both are now checked, the first by the fixture and the second by the source test. |
| The Spec 2 upstream record, fixture inventory and traceability wording were stale | Corrected. No approval status was changed. |
| `content_hash.value` has no whitespace guard, so Python accepts a trailing newline that Boon rejects | Left as is: a schema rule change needs a version decision. |

### Second review, 2026-12-24
At the owner's request, three reviewers looked at the eleven ticks of 2026-12-23 and at
everything written about them: one read the changes for bugs, one compared each written
claim with its evidence, and one tried to refute the ticks by planting its own defects. They
found no gate closed without cause and no approval that was made up.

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

### Third review, 2026-12-25
The owner sent this review of `cb9131c`. It asked to hold the merge. The reviewer had no Rust
toolchain and worked from the source and from separate comparisons. An automated Codex review
of the same commit had reported nothing. All four findings were reproduced before they were
fixed.

| Finding | Disposition |
|---|---|
| High: an `$id` inside a contract could take the address of a catalog schema unnoticed | Fixed, test first (`b639ead`). The built-in dialects had the same gap. |
| Medium: different relative paths could mean the same schema, because they were completed from an invented address | Fixed, test first (`b639ead`). A relative `$id` now fails unless another `$id` completes it. |
| Medium: one planted defect opened a real loopback connection | Fixed, test first (`2870667`). No planted defect may call a network or process interface. |
| Low: the Python comparison accepted time offsets such as `+01:99` | Fixed, test first (`add138e`). |
| The comparison programs were thrown away | New ones stay in the repository (`c7083ee`). |
| The reference check is a lot of code to maintain | Still true. It has grown from 361 to 441 lines since, because it checks more. |

Four more problems came to light on the way:

| Problem | Disposition |
|---|---|
| A JSON Pointer of many thousand steps into the catalog overflowed the stack and ended the process. This run had introduced that. | Fixed, test first (`b639ead`). |
| A schema inside a catalog schema could take the address of a built-in dialect. Older than this run. | Fixed, test first (`bdf3e05`). |
| A manifest of 7 KB can end the process in the locked TOML parser. `master` has this too. | **Not fixed.** The fix changes a dependency; see [decision 1](#decisions-for-the-owner). |
| `serde` 1.0.229, which the crate requires exactly, was withdrawn from crates.io on 2026-12-08. This repository still builds, but a new project cannot depend on the crate. `master` has this too. | **Not fixed**, for the same reason. |

## What earlier versions of this report got wrong
- Task 10 was ticked although the reported position of a repeated member was wrong.
- They said that every criterion had a planted defect. Four had none.
- They said that the schema tests first missed 295 of 729 deletions. That was the count
  after the first new tests; at the baseline it was 305.
- They said that JSON validation ignores the catalog variables. The fixture runs
  structural validation only.
- They said that the owner attested that nothing has been published. The owner's recorded
  words are narrower: this is a new project, and 1.0.0 is its first version.
- The evidence for the reference check said that 24,000 random schemas showed no difference
  from two other implementations. That comparison shared the check's mistakes. Its
  successor finds 8,713 wrong results among 24,000 for the same check, and none for the
  corrected one ([evidence](results/req-1.3-references.txt)).
- They recommended two older TOML crates. Only the syntax that those read had been tested,
  not whether they survive hostile input. They do not.

## References inside a contract
The owner decided on 2026-12-24 that unresolvable references fail, and the third review
asked for one policy that also rejects ambiguous addresses. That policy is the section
[References in inputs and outputs](../../../docs/compatibility-policy.md#references-in-inputs-and-outputs)
of the compatibility policy. The [evidence](results/req-1.3-references.txt) shows how it
was tested. No dependency, schema or earlier fixture changed for it.

Four points are readings or choices of this run, not the owner's words:

- **What counts as resolvable.** Req 1.2 says "exclusively from the Bundled Schema
  Catalog". Taken literally, that rejects `#/$defs/x` and JSON Schema's own dialects,
  because the catalog index lists neither. Both pass here. Nothing is fetched for either.
- **A target under an unknown keyword fails**, such as OpenAPI's `#/components/schemas/x`.
  Draft 2020-12 calls such targets undefined; the pinned engine accepts them. Four of 713
  public schemas use one. Allowing them later breaks nobody; forbidding them later would.
- **A relative `$id` fails** unless an `$id` around it has a host. A contract gives its
  `inputs` no address, and implementations differ in what they assume instead.
- **An address has one spelling.** `https://example.com` must be written
  `https://example.com/`. The error shows the form to use.

The `url` crate, which the engine already brings along, could replace about 70 of the 441
lines. It would become a direct dependency and accept a few more spellings. This run would
leave it for now.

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
| Spec 1: 16 | Nothing returns `unsupported` for a source operation that a manifest leaves out (Req 11.3). How a caller names the source's operations depends on the open gate BG-02. |
| Spec 1: 21, 22 | 3.2.41 needs a network-disabled run (G-NATIVE), and 3.2.46 needs a real Spec 2 backend. |
| Spec 1: 26 | The recorded license scan rejects 20 dependencies under the seven-license policy the owner kept on 2026-10-29. |
| Spec 2: all 21 | UD-1 to UD-5 and BG-01 are open. |
| Spec 3: all 17 | UD-1 to UD-5 and BG-01 to BG-03 are open. |

## Decisions for the owner
1. **Update two dependencies: `serde` from 1.0.229 to 1.0.230, and `toml_parser` from 1.1.5
   to 1.1.7.** Without the first, no new project can use this crate. Without the second, a
   manifest of 7 KB can end the process. Together they change one line of `Cargo.toml` and
   eight of `Cargo.lock`. A copy with both passed the complete suite, refused the manifests
   that crashed it before, and worked from a new project
   ([evidence](results/dependency-updates-2026-12-25.txt)). `G-DEPS` asks for approval first.
   Recommendation: approve.
2. **Confirm that nobody was given version 1.0.0.** The
   [version review](version-review.md#was-100-published-before) lists what this run could
   not check. If someone was given it, the stricter checks need version 2.0.0.
3. **Fixtures for the new rules.** The corpus has one for references and none for
   competing addresses or TOML 1.1, so another implementation could pass it and still
   accept them. Recommendation: approve batches for them (from 3.2.62) before a second
   implementation starts.
4. **Exact versions in `Cargo.toml`.** Cargo's documentation
   [advises libraries against them](https://doc.rust-lang.org/cargo/reference/resolver.html#recommendations):
   they clash with other packages, and here one withdrawal shut out every new user.
   `Cargo.lock` already fixes the versions that this repository tests. Recommendation: allow
   compatible versions, such as `serde = "1.0.230"`, before Spec 2 starts to use the crate.

## Consequences and disclosures
- **Do not validate manifests from untrusted sources before decision 1.** With Rust's
  default stack for threads, 7,204 bytes end a release build; with 8 MB it takes 29,026.
- Every error repeats the document's id, so a contract of 106 KB can take 800 MB. This is
  older than this run and was not changed. It matters once untrusted documents are
  validated.
- The five schema files changed, so the identities the Spec 2 record binds at `8ba032e` no
  longer match. The current catalog digest is
  `63d19c97a4e746cbe8fde66aa46c953f514ebeb677957aabe8e2192fd623cbfa`.
- Task 4's review of format migrations rests on the owner's statement of 2026-10-22 that
  1.0.0 is the first version.
- Task 8 is closed without a network-disabled run. That run belongs to task 21.
- The four schemas embedded in `design.md` differ from the delivered ones, which are
  stricter in three places. Identifiers must be lowercase version 4 UUIDs. Index entries
  need a valid version. An obligation with valid evidence fails if it also carries a
  malformed assumption, and one with a valid assumption fails if it also carries an empty
  or wrongly typed `evidence_refs`. The version pattern is written differently too, because
  the design's uses a look-ahead that the locked `regex` crate does not support. Apart from
  the Req 8.5 descriptions, those schemas were not changed.
- Known limits, left as they are and checked by running
  ([output](results/open-points-2026-12-24.txt)). An extension value of `1e400`, a lone
  surrogate such as `"\ud800"`, or more than 126 nested arrays makes the whole document
  `unparseable`. A catalog index with version `1.0.0+build.1` passes structural validation,
  but no snapshot can be built from it. An approval time with a lowercase `t` passes. An
  unlisted `$ref` in a schema that the caller supplies fails, but the message leaves the URI
  out, and an existing test requires that.
- `cross_validate.py` needs Python 3.11 to 3.14. From 3.15 `tomllib` parses TOML 1.1, and
  the check fails there rather than overstate its result.
- `rtk` was not installed, so commands ran without the prefix `CLAUDE.md` asks for.
