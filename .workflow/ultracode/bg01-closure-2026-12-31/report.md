# BG-01: repair of Spec 1 and transfer of criteria, 2026-12-31

**BG-01 stays open.** This records the work on the owner's [decisions](decisions.md). It approves nothing.
The repair starts from commit `7c358cf6bdc0e58d3d8d311ccc4831375c1a5847`. It was merged on 2026-12-31 with
`b16ef3ab843f9753664f87f5adbc6ecbf7bbb1cf`.

## What changed in the validator

Specified first in Req 11.1 and Req 8.7, then tested ([before the repair](results/red.txt), 11 of 12
new tests fail; two more came after the final review), then repaired.

| Defect | Rule now |
|---|---|
| Every error held a full copy of the document's identifiers, however long | An identifier or version above 128 bytes is shortened in errors, with its full length. Results keep the full value. |
| A referenced document was read and validated again at every reference | One call asks the store once per kind, identifier and version. Nothing is kept after the call. |
| Errors inside a shared document were reported again for every reference | They are reported once per call. An error without a place in that document, such as a missing one, appears at every reference. |

Unchanged: public API, `Cargo.toml`, `Cargo.lock`, schemas, catalog, error categories and paths.

Changed for callers, although no type changes:

- An error's `document_id` and `format_version` may be shortened, so they aren't keys. The result's are.
- Fewer duplicates of the same located error.
- If a store changes its answer during a call, the first answer counts.
- Three existing tests counted store calls. They now expect 1 instead of 2 or 3, because Req 8.7 now
  says once. No other existing assertion was changed.

## Results

| Check | Result |
|---|---|
| `cargo test --locked --offline --no-fail-fast` | exit 0; 366 Rust tests and 103 fixtures pass (352 and 103 before) |
| `cargo clippy --locked --all-targets -- -D warnings` | exit 0 |
| `mutation_audit.py` | exit 0; all 284 planted defects noticed, 22 of them in the new rules; no gap in 1,042 schema edits ([result](results/mutation-audit.json)) |
| License scan | exit 4: 20 packages rejected, and the crate's own license isn't recognized ([scan](results/license-scan.txt)) |
| Cost before and after | [validation-cost.json](results/validation-cost.json), made by `measure_validation_cost.py` |

## Cost

Commit `7c358cf` against commit `ddf1c4c`, whose crate is the proposed one. Release builds, Rust 1.101, same
machine and probe. The work runs in one thread, so wall-clock and CPU time are the same within 0.05 s; both are in the file. Every run that finished exited with 0, and with the same outcome before and after. Median of five runs, or one run if it took over 3 s.

| Workload | CPU before | CPU after | Peak before | Peak after | Diagnostics before | after | Store calls before | after |
|---|---|---|---|---|---|---|---|---|
| 200 ordinary contracts | 1.33 s | 0.32 s | 11 MiB | 11 MiB | 0 | 0 | 2,000 | 200 |
| 50 ordinary manifests | 1.24 s | 0.30 s | 11 MiB | 10 MiB | 0 | 0 | 1,500 | 300 |
| Invalid, 200 KB, long `id` | 2.22 s | 0.06 s | 4,801 MiB | 42 MiB | 50,003 | 50,003 | 0 | 0 |
| Invalid, 200 KB, long version | 2.08 s | 0.05 s | 4,802 MiB | 43 MiB | 50,001 | 50,001 | 0 | 0 |
| Invalid manifest, 406 KB, long `pack.id` | 0.29 s | 0.02 s | 963 MiB | 16 MiB | 5,000 | 5,000 | 0 | 0 |
| Valid, 18 KB manifest and 20 KB contract | 27.45 s | 0.01 s | 10 MiB | 10 MiB | 0 | 0 | 50,100 | 2 |
| The same shape with invalid evidence | 12.30 s | 0.01 s | 1,843 MiB | 10 MiB | 5,010,000 | 501 | 10,020 | 2 |
| 500,000 independent errors, 300 KB | 1.97 s | 1.95 s | 840 MiB | 840 MiB | 500,000 | 500,000 | 0 | 0 |
| 1,000 operations × 1,000 obligations | over 60 s, stopped | 0.98 s | not finished | 454 MiB | not finished | 1,000,000 | not finished | 2 |
| 2,000 obligations × 501 gaps | 2.25 s | 0.21 s | 327 MiB | 249 MiB | 1,002,000 | 1,002,000 | 2,000 | 1 |

## What stays dangerous

The last three rows. The number of errors has no limit, and in two of the rows it grows with the product
of two lists. Blocking gaps also hold full obligation identifiers and assumption texts, as Req 11.4 asks:
395 KB with one long identifier took 963 MiB, measured by a reviewer. No error is cut off silently, as the owner decided, so the limited process of UD-5 is what
protects the core. On 2027-01-01 the owner decided against a limit on the number of errors.

## Independent reviews

Three reviewers who hadn't written the repair, all read-only.

| Finding | What was done |
|---|---|
| A long unsupported version was still quoted in full, once per blocking gap | Repaired, with a test that failed before |
| Nothing tested that field paths stay whole | Test added |
| Blocking gaps multiply long obligation identifiers and assumption texts | Not repaired: Req 11.4 wants them in full. Documented; owner decision |
| Documents said that 3.2.41 is a case of the experiment already | Corrected on 2026-12-31: the case was in a separate change then |
| Notes under Spec 1's tasks were imprecise; the release guide cited only the October scan | Corrected |
| 11 findings on the cases 3.2.41 and LIM-08 | Sent to their author, who repaired all of them |

One reviewer compared the old and the new crate on 4,000 random sets of documents: no different outcome and
no lost error, only fewer copies. Another repeated the license scan with the same result.

## The five questions of October

A reviewer found each of them answered in the code. That is a technical finding, **not an owner's approval**.
Paths are below `crates/clouddialect-contracts/`.

| Question | Where |
|---|---|
| Result fields and outcomes | `src/documents/verification.rs`, `src/errors/phase.rs` |
| Capabilities | `src/manifest/types.rs`, `src/manifest/validator.rs` |
| Verification configuration | `src/documents/verification.rs` |
| Catalog override | `src/schema/snapshot.rs`, `src/schema/loader.rs`, `tests/catalog_loading.rs` |
| Export locations | `src/lib.rs`, `tests/public_api_compatibility.rs` |

The consumer probe doesn't cover `check_fidelity_mapping`, `verify_artifact_hash` and the two traits.

## On the merged commit, 2027-01-02

Repeated at `26274ad12647746e56fb316ecce710de12218914`, whose crate is the one measured above (Git tree
`6a0271906b0398af9b1d809039b74094c7f5f1d4`).

| Check | Result |
|---|---|
| Tests, Clippy, rustfmt | exit 0; 366 Rust tests and 103 fixtures ([output](results/tests-26274ad.txt)) |
| License scan | exit 4, the same 20 packages and the crate's own license ([output](results/license-scan-26274ad.txt)) |
| [gVisor run 53241722633](https://github.com/VincentChuWaiChow/CloudDialect/actions/runs/53241722633) | all 644 checks as wanted, among them 3.2.41 and LIM-08 |

| LIM-08, host's counters | Peak memory | CPU time | Stopped by |
|---|---|---|---|
| Hostile document at admission | 1,024 MiB | 1.9 s | Memory limit |
| Hostile document from a worker | 1,024 MiB | 2.7 s, worker included | Memory limit |
| Ordinary document | 13 MiB | 20.0 s | CPU time |

The report, `run-53241722633.json`, was compared with the log of the run; both hold the same data. Its SHA-256 is
`888fa9dc54063f7d1e7be263c228001d504834d648f9541a83b949f50152628e`. 3.2.41 and LIM-08 run the validator
beside gVisor, as UD-5 demands, so they say nothing about isolation by gVisor.

## After the new rules for manifests, 2027-01-02

Repeated at `43b2b5f1161e94a0cec45488189e62813634fbe0`, because the [new rules](decisions.md) changed the crate (Git
tree `c94119ac37e68c364f82d8e6d3e91ed6dc063501`). The schemas, the catalog and `Cargo.lock` are the same as before.

| Check | Result |
|---|---|
| Tests, Clippy, rustfmt | exit 0; 373 Rust tests and 103 fixtures ([output](results/tests-43b2b5f.txt)) |
| License scan | exit 4, the same 20 packages and the crate's own license ([output](results/license-scan-43b2b5f.txt)) |
| [gVisor run 53255216339](https://github.com/VincentChuWaiChow/CloudDialect/actions/runs/53255216339) | all 29 cases and 644 checks passed ([report](../../gvisor-experiment/run-53255216339.json)) |

| LIM-08, host's counters | Peak memory | CPU time | Stopped by |
|---|---|---|---|
| Hostile document at admission | 1,024 MiB | 2.5 s | Memory limit |
| Hostile document from a worker | 1,024 MiB | 3.2 s, worker included | Memory limit |
| Ordinary document | 9 MiB | 20.0 s | CPU time |

The run made the same checks as the one before, on a runner with another kernel (Linux 7.0.0-1018-aws instead of
7.0.0-1020-azure). Its programs never read a manifest, so it says nothing about the new rules; the Rust tests do.
