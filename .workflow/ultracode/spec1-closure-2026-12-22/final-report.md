# Spec 1 closure run: final report

**Status: partial.** This run closed twelve Spec 1 tasks (2–12 and 15) and reopened task 16.
In all, 22 of the 26 are closed. Tasks 16, 21, 22 and 26 are open, and so is every task in
Specs 2 and 3.

**No person has reviewed this code, as far as this run knows.** GitHub runs no tests for the
repository, so every result below is from this run's own checks. The reviewers named below
are AI agents, except in the third review, whose author this run does not know.

**Four [decisions](#decisions-for-the-owner) wait for the owner**, numbers 3 to 6. Number 5
concerns everybody who validates documents from outside.

Below, `master` means the state before this work was merged, `6a70dd5`.

| Date | Step |
|---|---|
| 2026-12-22 to 23 | The run, its first review and one repair pass. |
| 2026-12-24 | A second review found a bug behind task 10's tick and claims in this report that went too far. The owner decided that unresolvable references inside a contract must fail. |
| 2026-12-25 | The owner approved batch 3.2.61 and then sent a third review, with [four findings](#third-review-2026-12-25) and [six rulings](#rulings-of-2026-12-25). It also asked to review the repairs again. The [fourth review](#fourth-review-2026-12-25) did, and found more; the [fifth](#fifth-review-2026-12-25) looked at the repairs of those. |
| 2026-12-26 | The fifth review had led to a rewrite of the rules for catalogs. The [sixth](#sixth-review-2026-12-26) found a gap in it, which led to one more repair. Then the owner asked for [several agents](#six-more-agents-2026-12-26-and-27). The last of them found another gap, which is closed too. |
| 2026-12-27 | One more of these agents looked for security problems in the branch. It found nothing of high or medium severity. Of its three small points, two are corrected and one is reduced. The owner then approved decision 1, chose Rust 1.101 and asked for several parallel agents. [They found](#the-approved-update-2026-12-27) a second way to crash the validator with a small manifest, which is closed too. Then the owner settled decision 2 and asked for the merge. |

## Delivered
| Item | Result |
|---|---|
| Req 1.3, references inside a contract | A contract fails if a reference in its `inputs` or `outputs` leads to no schema that the validator knows, or if an address or anchor there is ambiguous. See [below](#references-inside-a-contract). |
| Req 6.5, identifiers | `new_document_id()` returns a version 4 UUID. A test creates 10,000 identifiers in four processes, and all of them differ. |
| Req 8.5 | Every document schema now states that a structurally valid document never, by itself, establishes migration correctness. |
| Req 11.1, error positions | When a document repeats a member, `byte_offset` now gives its place in the whole document. It used to count from the start of the object inside, so it was wrong for nested objects and after leading whitespace. |
| JSON that hides JSON | A document, catalog index or catalog schema with a member named `$serde_json::private::RawValue` is refused. The JSON library would read the text of that member as JSON and put that in place of the object around it. `master` accepts such documents. |
| NFR-1.2, TOML 1.0 | A manifest with syntax that only TOML 1.1 has is refused, whichever parser version is locked. |
| Nested manifests | Two kinds of small manifest could overflow the stack, which ends the process, on `master` too. `toml_parser` 1.1.7 stops one kind, and a new limit of 128 levels the other. |
| Req 1.1, NFR-1 (partly) | `cross_validate.py` compares the recorded fixture verdicts with Python `jsonschema` (81 JSON fixtures) and `tomllib` (22 TOML files, syntax only). Eleven verdicts differ, each listed with its reason. |
| Batch 3.2.47 | One fixture shows that structural validation of one evidence record, the embedded catalog and the static schema accessor ignore hostile catalog variables ([record](results/batch-3.2.47.json)). |
| Batch 3.2.61 | One fixture shows that a contract with an unknown `$ref` fails and that the error names the URI ([record](results/batch-3.2.61.json)). |
| Catalog admission | The schemas of a catalog now keep the same rules as a contract, so that a reference in an admitted catalog always means the same. On `master`, chance could decide what one meant and whether some catalogs were admitted at all. No test has found this with the current rules. |
| No network, environment, process or file access | A test checks that the library's source names no such API. This covers what the fixture does not: the loader, semantic validation and manifest validation. Dependencies were only read. |
| Tasks 2–12 and 15 | `mutation_audit.py` planted 262 defects, 15 of them in the TOML 1.0 rule, 4 in the limit on levels and the others against the criteria of these tasks. Each was caught by the test named for it ([results](results/planted-defects.json)). Two kinds of criteria have none: task 4's review of format migrations is a decision, and every build shows that the crate compiles (tasks 9 and 15). |
| The five schemas | The same script deleted all 729 rules and list entries one at a time. Tests noticed 674; the other 55 are implied by a neighbouring rule. It also made 313 edits that turn a rule too generous or too strict, and tests noticed every one. |
| Schema tests | At the baseline the schemas' own test files missed 305 of the 729 deletions, and before 2026-12-24 also 170 of the 313 looser or stricter edits. Both were counted once, by programs that were not kept. New tests damage every field of a complete document of each kind, and try values at the edge of every string rule and closed list. |
| Comparisons that stay | `reference_cases.py` and `toml_cases.py` write random cases with the expected answers. These come from other implementations and, for rules that only this project has, from a second version of the rules in Python. 400 cases of each kind run with the tests, and one command writes more. Unit tests compare the rules for a catalog with the JSON Schema engine itself. `survey_schemas.py` shows which real schemas the validator would refuse. |
| Coverage | 96.0% of the lines of production code run in the tests, 94.5% of its functions. It was 96.4% of the lines with Rust 1.97.0, which counts them differently. One file is below 80%: `mandatory_extensions.rs`, at 75.0%. The lines it misses guard against declarations that structural validation has already refused ([results](results/coverage-2026-12-27.json)). |

Every fix to the library was made test first. Most of the other new tests passed at once,
because the code was already right where they look. The planted defects show that they can
fail.

## Eval contract outcome
| Criterion | Outcome |
|---|---|
| Existing behavior preserved | Met for the fixtures: the library on `master` and this one give the same result for all 101 fixtures of `master`. The intended changes are the corrected error position and the stricter checks. Those refuse contracts that passed before: `master` accepts all of 713 public schemas inside a contract, this library 638 ([version review](version-review.md#the-stricter-checks)). |
| Req 8.5 delivered | Met. |
| 3.2.47 delivered honestly | Met for what the fixture runs. Variants of the library that read the variables there fail it ([evidence](results/batch-3.2.47-runner.txt)). |
| Two independent validators | Met for the fixture corpus only. |
| A planted defect per task criterion | Met since 2026-12-25 for every criterion of tasks 2–12 and 15 that code can break. |
| No false gate closure | Met, after corrections. In Spec 1, twelve boxes and unit 2.6 of the implementation plan were closed, two fixture batches were admitted, and task 16 and unit 2.7 were reopened. No box changed in Specs 2 and 3. |

## Rulings of 2026-12-25
The owner pasted a review of [pull request 6](https://github.com/VincentChuWaiChow/CloudDialect/pull/6),
without words of their own, and later wrote "Go". The review rules on the six decisions that
this report had left open, and it calls its rulings recommendations. That they are the
owner's decisions is how this run reads this.

| Ruling | What was done |
|---|---|
| D1: move the comparison of a filled projection to Spec 2 | Task 15 of Spec 2 has it now and stays open. Req 8.6 and both task lists changed together (`62d03ce`). Every Spec 1 outcome is still non-accepting. Task 9 is closed. |
| D2: enforce TOML 1.0; try the older parsers | The parsers were tried and not adopted, because hostile manifests end the process even sooner with them: from 4,507 bytes, against 7,108 with the ones locked then, in a release build with a stack of 2 MB. The validator now refuses TOML 1.1 syntax itself (`e6fda8d`, [evidence](results/toml-1.0-enforcement.txt)). |
| D3: approve batch 3.2.47 once the runner's time limit and paths are right | Both were wrong. The fixture's setup ran outside the limit and could hang forever, and on Windows the fixture always failed. A copied checkout could also be tested against the first one's files. All three are fixed (`48f9bc4`), and the batch is admitted (`474fc98`). It claims nothing about native isolation. |
| D4: create identifiers in the core | `new_document_id()` uses the existing `uuid` dependency (`a7c7f43`). It only adds to the public API, so the unpublished crate stays at 0.1.0. |
| D5: reopen task 16 | Done, with the missing part of Req 11.3 among its criteria (`50ba4ee`). Unit 2.7 of the implementation plan covers the same work and is open again too. |
| D6: approve the five descriptions; keep 1.0.0 only if no earlier format was published; review the stricter checks | The descriptions are approved. No earlier format was released, and 1.0.0 is not published yet, the owner said on 2026-12-27. So it stays ([decision 2](#decisions-for-the-owner)). The [version review](version-review.md) also covers the stricter checks (`4220962`). |

## Checks on the final tree
| Check | Result |
|---|---|
| Rust suite, `--locked --offline`, Rust 1.101.0 | 352 tests passed, including doctests; 103 fixtures, all admitted |
| `cargo fmt --check`, `cargo clippy --all-targets -- -D warnings` | Clean |
| Python: `tests/`, release tooling, offline proposals, hosted preflight, example workload | 38, 7, 3, 25 and 17 tests passed |
| `cross_validate.py`; embedded-schema test of `verify-p0.py` | Passed |
| `mutation_audit.py` | 262 of 262 defects caught; 0 of 1042 schema edits left a gap |

Not run: `cargo-deny`, Spec 3's `check_docs.py` (it already failed at the baseline), and
any native or network-disabled probe. The runner, its tests and all fixtures also passed
as a Windows build under Wine, with the code of `aabc813`
([record](results/batch-3.2.47-runner.txt)); nothing ran on Windows itself.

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
The owner sent this review of `cb9131c`. It asked to hold the merge, fix the four findings in
the same pull request, reconcile the specifications, rerun the checks and review again. The
reviewer had no Rust toolchain and worked from the source and from separate comparisons. An
automated Codex review of the same commit had reported nothing. All four findings were
reproduced before they were fixed.

| Finding | Disposition |
|---|---|
| High: an `$id` inside a contract could take the address of a catalog schema unnoticed | Fixed, test first (`b639ead`). The built-in dialects had the same gap. |
| Medium: different relative paths could mean the same schema, because they were completed from an invented address | Fixed, test first (`b639ead`). A relative `$id` now fails unless another `$id` completes it. |
| Medium: one planted defect opened a real loopback connection | Fixed, test first (`2870667`). No planted defect may call a network or process interface. |
| Low: the Python comparison accepted time offsets such as `+01:99` | Fixed, test first (`add138e`). |
| The comparison programs were thrown away | New ones stay in the repository (`c7083ee`). |
| The reference check is a lot of code to maintain | Still true, and more so. The check had 361 lines then, and `catalog.rs`, which it shares its rules on addresses with, had 318. Now the two and the two files split off from them have 959. In return, contracts and catalogs keep one set of rules instead of two. Blank lines, comments and tests are not counted. |

Four more problems came to light on the way:

| Problem | Disposition |
|---|---|
| A JSON Pointer of many thousand steps into the catalog overflowed the stack and ended the process. This run had introduced that. | Fixed, test first (`b639ead`). |
| A schema inside a catalog schema could take the address of a built-in dialect. Older than this run. | Fixed, test first (`bdf3e05`). |
| A manifest of 7 KB could end the process in the TOML parser that was locked, 1.1.5. `master` has this too. | Fixed on 2026-12-27, test first (`a3b5ab7`). The fix changes a dependency, so it waited for [decision 1](#decisions-for-the-owner). |
| `serde` 1.0.229, which the crate required exactly, was withdrawn from crates.io on 2026-12-08. This repository still built, but a new project could not depend on the crate. `master` has this too. | Fixed in the same way. |

### Fourth review, 2026-12-25
Two read-only agents examined the repairs at `5f62d4c`, one the code and one the written
claims. They found no gate closed without cause, no crash and no hang. A Codex comment on the
same commit named one problem, which the code reviewer had found too.

| Finding | Disposition |
|---|---|
| Medium: two spellings of one address, such as `https://example.com/a` and `https://example.com/%61`, passed as two schemas. This was a rest of the high finding of the third review. | Fixed, test first (`3f94e5c`). This run then found the same gap in catalogs and closed it (`db11653`). |
| Medium: chance could decide whether a catalog with a conflict was admitted. Older than this run. | The repair `9f699ed` did not hold; see the next two reviews. |
| Medium: a reference passed although its target stood below a repeated member, which other readers may drop | Fixed, test first (`3f94e5c`). |
| Six smaller faults of the reference check, its messages and its policy, among them the one that Codex named | Fixed, test first (`3f94e5c`). |
| The runner read `expected.json` outside its time limit, and no test would have noticed if it ignored every result | The first is fixed, test first, and tests were added for the second (`10ae98e`). |
| `cross_validate.py` refused leap seconds; the guard on planted defects was easy to get around; a comparison test in a second checkout read the first one's cases if both shared a build | Fixed (`ee965e3`, `5328657`). The last was then tried with two checkouts: the old test passed on the wrong cases, the new one does not. |
| Seven harmful defects that the reviewer planted went unnoticed | Tests added. `mutation_audit.py` now plants the five in the library. The two in the runner were planted by hand, and its tests caught them. |
| Claims in this report that were wrong or went too far | Corrected, see [below](#what-earlier-versions-of-this-report-got-wrong). |
| Two results rested on programs that had been thrown away | `survey_schemas.py` and a new mode of `toml_cases.py` replace them (`98de45b`). What still cannot be repeated is marked as such in the evidence. |

### Fifth review, 2026-12-25
A read-only agent examined the repairs of the fourth review, up to `5328657`. It found no way
for a wrong verdict to pass the fixture runner.

| Finding | Disposition |
|---|---|
| High: chance could still decide whether a catalog was admitted. Of 100 attempts with one catalog, 43 succeeded. | The check had asked the JSON Schema engine, which follows references in random order. It was rewritten, test first (`f6c02fd`): one walk with fixed rules now reads contracts and catalogs. This did not hold for every schema either; see the next review. |
| Medium: a catalog could repeat a dialect's address inside a schema, in another spelling | Fixed by the same rewrite. |
| Medium: a contract may refer to a catalog schema whose own references lead nowhere, although the policy said otherwise | The policy now says that this is not checked (`cc76850`). |
| Medium: two rules of the policy had no test that a defect would fail | Tests and planted defects added. |
| Four smaller faults of the reference check and its messages | Fixed, test first (`f6c02fd`), or the policy corrected (`cc76850`). |
| The runner skipped a misspelt fixture file without a word and read files of any size | Fixed, test first (`0664700`). It now reads up to 4 MiB (`cee3f3f`). |
| Three scripts failed on rare but valid input: the year 0, a file that is not UTF-8, a row of an array in TOML | Fixed, test first (`0bf4001`). |
| Admission of 800 catalog schemas took 37 s in a debug build. Older than this run. | Gone with the rewrite: a release build took 3.4 s and now takes 0.02 s. |

### Sixth review, 2026-12-26
Another read-only agent examined the rewrite, at `0bf4001`. A Codex comment on the same commit
named one problem, the first in this table.

| Finding | Disposition |
|---|---|
| High: in a catalog schema of an odd shape, such as `{"items": {"0": …}}`, a reference could still mean something else by chance. The same document then passed or failed at random. | Fixed, test first (`e12aba2`). |
| Medium: a chain of several thousand `$schema` in a catalog ended the process, and the time to check it grew with its square | Fixed, test first (`e12aba2`). At most 16 steps are allowed. |
| Medium: an anchor that the draft of a catalog schema does not know counted as a target | Fixed, test first (`e12aba2`). |
| Low: two gaps in the rules on long addresses and empty anchors | Fixed, test first (`e12aba2`). |
| Low: some Draft 4 schemas are refused in a catalog although the engine could use them | Kept, and the policy now says so. |
| Low: 8 of 23 defects that the reviewer planted went unnoticed | Tests and planted defects added. |

So three repairs of the same rules in a row had looked complete and were not. Chosen examples
and random catalogs had not shown it. The last repair therefore came with a different test: it
takes the engine itself as the judge and tries every keyword that holds schemas, in every draft
and in many shapes. Of its 16,100 catalogs, `master` admits 12,814 that it should not, the
rewrite 2,538, and the current rules none ([evidence](results/req-1.3-references.txt), section
3). In 2,679 of the 12,814 and 259 of the 2,538, chance decides what a reference means. In the
others, the engine never finds the name, always finds it twice or finds another schema's.

### Follow-up, 2026-12-26
The same agent then examined that repair. It found no catalog in which chance decides: of
17,000 random ones, 7,404 were admitted, and every reference in them had one meaning. It also
wrote a second program from the policy alone, and the two gave the same verdict on 6,000
catalogs. Both searches find mistakes in `0bf4001`.

| Finding | Disposition |
|---|---|
| Medium: if a schema in a caller's catalog refers to itself, a nested document can end the process or keep it busy. `master` has this too. | Not changed: the engine is made like this, the bundled schemas never do it, and the requirements call a catalog trusted. The policy now warns of it ([evidence](results/limits-2026-12-26.txt)). |
| Low: a shorter chain of `$ref` than the policy said can end a debug build, and some patterns make one panic | The policy and the evidence are corrected. |
| Low: the policy was stricter than the code in two places | One sentence removed. For the other, a Draft 4 schema in a catalog can no longer repeat `$id`, test first (`31c9199`). |
| Low: the test with the engine as its judge missed four rules when they were taken out. Other tests noticed. | It now notices each one, and rules that become too strict as well (`405c5bf`). |

### Six more agents, 2026-12-26 and 27
The owner then asked for several agents, each suited to its task. Each one worked in a copy of
its own, without network access and with a time limit. This run repeated their main results.

| Task | Result |
|---|---|
| Measure what can crash or stall the validator | With the bundled schemas, no nested document can end the process. But an invalid one of 200 KB can take 4.8 GB of memory, on `master` too. This is [decision 5](#decisions-for-the-owner). |
| Strengthen the test with the engine as its judge | Nine more lines, 16,100 catalogs in place of 9,200. |
| Look for a smaller design of the reference check | Two loaders were not needed, so 21 lines are gone (`eab0767`). A much simpler rule for catalogs is [decision 6](#decisions-for-the-owner). |
| Compare the records of this run with the data | Nine statements were wrong, out of date or went too far, five of them in this report. A second check, of what had changed since, found four more. All are corrected. |
| Look for bugs in everything since the sixth review | One of high severity, described below. The policy also went too far in one sentence and left something out in another. Both are corrected. A private name of the TOML library is now a [known limit](#consequences-and-disclosures). |
| Look for security problems in the branch. The third review had found no result of such a review. The agent did not look at `tests/` and most older records, and only read four of the scripts. | None of high or medium severity, and three small points, described below. |

The bug: `serde_json`, the JSON library, treats a member with the name
`$serde_json::private::RawValue` in a special way. It reads the text of that member as JSON and
puts the result in place of the object around it. The rules saw the text and the engine the
result. So a contract could still take an address of the catalog, which was the high finding of
the third review, or refer to nothing, and any schema of a catalog could do so since the
rewrite. Now such a file is refused, test first (`557f8e9`). Another new test compares what
the rules and the engine see, for 10,000 random texts
([evidence](results/req-1.3-references.txt), section 3).

The same agent then tried to refute this repair and could not. It named three small points, all
corrected in `cade5c8`: no test would have noticed if similar names were refused too, and one
sentence each in the policy and in `design.md` promised slightly too much.

The security review named these three points:

- A contract with one long `$id` and many short ones below it took up to 1.7 s per MB, on
  `master` 0.1 s. After a change of one line it takes up to 0.9 s
  ([evidence](results/limits-2026-12-26.txt)).
- The policy warned of crashes only with a caller's own catalog. It now says that
  [documents from outside](../../../docs/compatibility-policy.md#documents-from-outside) need a
  process of their own with the bundled catalog too, and the crate's front page points there.
- `mutation_audit.py` would have written through a link in the repository that leads out of its
  working copy. It now refuses such a link, test first.

Then the agent looked at these repairs. Apart from some inaccurate sentences, it found:

- The guard against links let one pass that leads into another working copy. It now checks the
  repository as well as the copy, test first.
- The errors of a document are collected again for every reference to it, so three documents of
  24 KB together can take 1.9 GB. This run had only measured what that costs in time. Both are
  older than this run and now part of [decision 5](#decisions-for-the-owner).

After that, `mutation_audit.py` once called a defect invalid that a test had caught. The line of
another test had split the message about a stack overflow. The script now reads the two streams
of output apart, test first. The mistake could never have made a missed defect look caught.
Another agent read these last two changes of the script on 2026-12-27. It found no way in which
they could make a missed defect look caught, and two small flaws, both repaired, test first. If
the script refused a repository because of a link, the file outside it had already been copied to
the working directory. And an invalid case could leave out the reason that Cargo gives.

### The approved update, 2026-12-27
The owner approved [decision 1](#decisions-for-the-owner) and asked for several parallel agents.
Three of them checked the update (`a3b5ab7`,
[evidence](results/dependency-updates-2026-12-25.txt)). A fourth compared the records with the
data.

| Task | Result |
|---|---|
| Read every changed line of the four packages | Nothing that an update should not contain, and the archives are the published ones. But the agent suspected a second way to overflow the stack. |
| Try to crash the validator, and compare the old parser with the new one | The suspicion was right: a complete manifest of 4,855 bytes ended the process, with the old parser too. Fixed, test first (`aabc813`, [evidence](results/toml-1.0-enforcement.txt), section 5). The two parsers gave the same verdict on 144,256 texts. An invalid manifest of 1 MB can take more than 6 GB of memory, which is now part of [decision 5](#decisions-for-the-owner). |
| Find out what requiring Rust 1.101 means | It is a choice and not a need: told to ignore the declared version, Rust 1.89 passes all 352 tests. |
| Compare the records with the data | Nine passages were wrong, out of date or inexact. All are corrected. |

The second way: the parser allows 80 nested brackets and 80 parts in each key, so together about
6,500 levels. The update does not change that. The limit of 128 levels goes beyond what the owner
approved, and the number is a choice of this run. Without it, the update would have reached only
half of its purpose.

One of the two agents that had found it then attacked the repair. Of 6,000 new random texts, the
validator refused exactly the 2,226 that are deeper as Python's `tomllib` reads them. The 144,256
texts kept their verdicts, and nothing crashed a release build. One comment was inexact and is
corrected.

## What earlier versions of this report got wrong
- Task 10 was ticked although the reported position of a repeated member was wrong.
- They said that every criterion had a planted defect. Four had none. Even after that
  correction, the rule on consumer signatures in task 9 had none.
- They said that the schema tests first missed 295 of 729 deletions. That was the count
  after the first new tests; at the baseline it was 305.
- They said that JSON validation ignores the catalog variables. The fixture runs
  structural validation only.
- They said that the owner attested that nothing has been published. The owner's recorded
  words are narrower: this is a new project, and 1.0.0 is its first version.
- The evidence for the reference check said that 24,000 random schemas showed no difference
  from two other implementations. That comparison shared the check's mistakes. By today's
  rules, the same check judges 10,252 of 24,000 wrongly
  ([evidence](results/req-1.3-references.txt)). Many of these rules were written only later,
  so this shows how much stricter the check is now, not how many bugs it had.
- The first new comparison had a blind spot too. It wrote no address in two spellings, so it
  missed what the fourth review found.
- They recommended two older TOML crates. Only the syntax that those read had been tested,
  not whether they survive hostile input. They do not.
- They compared crash sizes at different stack sizes: 19 KB for those crates at 8 MB, but
  7 KB for the locked ones at 2 MB. At equal sizes the older crates are the weaker ones.
- They said that GitHub shows no earlier release of 1.0.0, but not that it has stood on
  `master` since 2026-10-23 and that the repository is public.
- They said that chance no longer decides about a catalog. It still did after `9f699ed`, and
  for schemas of an odd shape after `f6c02fd`. The message of `f6c02fd`, "the engine finds
  exactly the addresses that were checked", was wrong too.
- They said that a contract fails if a reference leads nowhere or an address is ambiguous, and
  that a reference in an admitted catalog always means the same. Until `557f8e9` neither held
  for JSON in the text of a member named `$serde_json::private::RawValue`.
- The coverage counted the unit tests inside `src/` as production code, and some lines twice.
- They said that a newer `toml_parser` would keep a small manifest from ending the process. There
  was a second way, which it does not close.
- They called this run's reading of the owner's message the owner's decision.
- They reopened task 16 for Req 11.3 but took the requirement off unit 2.7 of the
  implementation plan, whose box stayed ticked. It is listed there again, and the unit is open.

## References inside a contract
The owner decided on 2026-12-24 that unresolvable references fail, and the third review
asked for one policy that also rejects ambiguous addresses. That policy is the section
[References in inputs and outputs](../../../docs/compatibility-policy.md#references-in-inputs-and-outputs)
of the compatibility policy. The [evidence](results/req-1.3-references.txt) shows how it
was tested. No dependency, schema or earlier fixture changed for it.

Five points are readings or choices of this run, not the owner's words:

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
- **Two spellings of one address are a conflict.** Implementations disagree on whether
  `https://example.com/a` and `https://example.com/%61` are the same, so a contract that has
  both is refused.

The new checks refuse 75 of 713 public schemas that `master` accepts inside a contract, 71 of
them because they refer to another document
([survey](version-review.md#how-many-real-schemas-would-fail)).

The `url` crate, which the engine already brings along, could replace 44 of the 959 lines in
the four files. It would become a direct dependency, always in the version that the engine
uses. This run would leave it for now.

## Hosted preflight
The owner approved two metadata-only runs on 2026-12-24. The first failed on a bug
in the collector and says nothing about KVM. The second found that `/dev/kvm` is
visible on GitHub's `ubuntu-24.04` runner. Nothing opened it, no gate closed, and a
hosted runner stays a poor basis for the supported profile
([details](../../../.kiro/specs/execution-isolation/qualification/isolation-plan.md#runs-on-2026-12-24)).
`master` has the broken collector; this work repairs it.

## Why the other numbered tasks are still open
| Tasks | Reason |
|---|---|
| Spec 1: 16 | Nothing returns `unsupported` for a source operation that a manifest leaves out (Req 11.3). How a caller names the source's operations depends on the open gate BG-02. |
| Spec 1: 21, 22 | 3.2.41 needs a network-disabled run (G-NATIVE), and 3.2.46 needs a real Spec 2 backend. |
| Spec 1: 26 | The recorded license scan rejects 20 dependencies under the seven-license policy the owner kept on 2026-10-29. |
| Spec 2: all 21 | UD-1 to UD-5 and BG-01 are open. |
| Spec 3: all 17 | UD-1 to UD-5 and BG-01 to BG-03 are open. |

## Decisions for the owner
1. **Done on 2026-12-27: `serde` 1.0.230, `toml_parser` 1.1.7 and Rust 1.101**
   ([evidence](results/dependency-updates-2026-12-25.txt)). Before, no new project could use this
   crate, a manifest of 7 KB could end the process, and `Cargo.toml` declared Rust 1.88, although
   the locked `uuid` 1.28.0 needs 1.89. This run had proposed to declare 1.89. The owner chose
   1.101, the latest. `master` has all three problems.
2. **Settled on 2026-12-27: 1.0.0 is not published yet.** The owner said so, although it has
   stood on the public `master` since 2026-10-23
   ([version review](version-review.md#was-100-published-before)). So the stricter checks fit
   into it. The compatibility policy now says that a tagged release publishes a format and
   standing on `master` does not. That sentence is this run's proposal.
3. **Fixtures for the new rules.** The corpus has one for references and none for
   competing addresses or TOML 1.1, so another implementation could pass it and still
   accept them. Recommendation: approve batches for them (from 3.2.62) before a second
   implementation starts.
4. **Exact versions in `Cargo.toml`.** Cargo's documentation
   [advises libraries against them](https://doc.rust-lang.org/cargo/reference/resolver.html#recommendations):
   they clash with other packages, and here one withdrawal shut out every new user.
   `Cargo.lock` already fixes the versions that this repository tests. Recommendation: allow
   compatible versions, such as `serde = "1.0.230"`, before Spec 2 starts to use the crate.
5. **Limit what a document from outside can cost.** `master` has these problems too
   ([evidence](results/limits-2026-12-26.txt)).
   - Long identifiers: every error holds a copy of the document's `id` and `format_version`,
     however long they are. An invalid document of 200 KB can take 4.8 GB, and if the memory runs
     out, the process ends. For a manifest it is `pack.id`, and 1 MB can take more than 6 GB.
     Leaving overlong ones out of the errors would remove this.
   - Many references: semantic validation validates a document again for every reference to it,
     and collects its errors again. A valid manifest of 9 KB with a contract of 20 KB takes 32 s,
     and three documents of 24 KB together can take 1.9 GB. Validating each document once and
     reporting its errors once would remove this.
   - Many errors: even with short identifiers, an invalid document of 4 MB can take 4 GB. A
     limit on the errors of the whole result would remove this, but task 10 says to collect all
     of them.

   Recommendation: do all three, in a pull request of its own, before anybody validates
   documents from outside.
6. **Make the rules for catalogs simpler?** They took three repairs, because following a
   reference can teach the engine new names. If a schema in a catalog could have no name but
   its own address, there would be nothing to teach. In a trial, 93 of 956 lines were gone
   and no reference in 50,000 random catalogs had two meanings
   ([evidence](results/smaller-rules-2026-12-26.txt)). But a catalog could then hold no schema
   with anchors, with other schemas that have an `$id`, or with a `$schema` from the same
   catalog, and a test on `master` says that some of these remain supported. Allowing them
   later breaks nobody; forbidding them later would. Recommendation: do it before the first
   release, in a pull request of its own.

## Consequences and disclosures
- **The crate requires Rust 1.101**, which came out on 2026-12-24. Cargo refuses older versions;
  `rustup update stable` installs it.
- **A project that uses this crate has its own `Cargo.lock`.** If that names `toml_parser` 1.1.5, a
  manifest of 7 KB can still end the process. `cargo update -p toml_parser` repairs it.
- **Do not validate documents from untrusted sources before decision 5**, manifests included,
  unless the validator runs in a process of its own with limits on memory and time.
- **Only use a catalog that you trust.** If one of its schemas refers to itself, a nested
  document can end the process or keep it busy for hours. The bundled schemas never do.
  `master` has this too ([evidence](results/limits-2026-12-26.txt)).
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
  but no snapshot can be built from it. An approval time with a lowercase `t` passes.
- In a debug build, an invalid manifest of 14 KB can still overflow a stack of 2 MB, because the
  TOML parser itself drops the nested values that it has read. A release build survives it.
- A manifest with the key `$__toml_private_datetime` in its free table `[x]` can be refused,
  although it is valid TOML. The TOML library keeps that name for dates. `master` has this too.
- The checks were tested with the features of `serde_json` that this crate turns on. If another
  crate in the same program turns on `arbitrary_precision`, the rules see numbers in another
  form. A reference to a number such as `5.5` then passes, and so does the value `1e400`. One
  unit test fails in such a build.
- Validation fails if a schema of the caller's catalog has a `$ref` that leads nowhere, but
  the message leaves the address out. A test on `master` requires that.
- `cross_validate.py` needs Python 3.11 to 3.14. From 3.15 `tomllib` parses TOML 1.1, and
  the check fails there rather than overstate its result.
- `rtk` was not installed, so commands ran without the prefix `CLAUDE.md` asks for.
