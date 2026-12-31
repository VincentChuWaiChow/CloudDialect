# Identity and checks of the Spec 1 dependency: TASK-006

Status: **INCOMPLETE**. What is missing is listed in [BG-01](../decisions/BG-01-upstream.md#needed-to-close).

## Identity

**Outdated by the repair of 2026-12-31**, which changes the crate but not `Cargo.toml`, `Cargo.lock`, the
schemas or the public API ([evidence](../../../../.workflow/ultracode/bg01-closure-2026-12-31/report.md)). It isn't merged. Once it is, record the
merged commit and the crate's new tree here.

Commit `460f317735aadec4dad9e5922ba094c0b6c20ce2`, crate `clouddialect-contracts` 0.1.0, documents and
catalog 1.0.0. The digests show that bytes are the same, not that anybody approved them.

| What | SHA-256 |
|---|---|
| `behavioral-contract` schema | `f5521d7022d87883b3c686fa0f840a15ffb82f07b21546d1f07174b796bbf5b7` |
| `evidence-record` schema | `a91fca00fd5b02240a68633ef6c45a17ca852108d7ee065a56f796db960efbec` |
| `verification-result` schema | `20093f043a8ae711a2ff582fcf91a428c68c5ee0f91c4ae6570bf14084b0e6b9` |
| `catalog-index` schema | `e970de20474e61820975dad8e2f79c4fa96d7c202760f24c656a6ab3d4fd52f0` |
| `extension-registry` schema | `4c0bc6db060f12a235fa999db1a6b5b21ee9f421add6174bc85d49d866e17dae` |
| `catalog/index.json` | `695e026957c83c31f0e03b0b05428bccf5097df02c1b4d7f7fe04c4b8f3298ce` |
| Crate's `Cargo.toml` | `e7eafcf6017aa4e96e3359b7258c6da73bde322fbf05431633c19628342b76bd` |
| Crate's `Cargo.lock` | `30bea7f2d0ce983f8d451ee2984641b54eff412742a29394cbd35141504a7f3f` |
| Whole catalog, as the crate computes it | `63d19c97a4e746cbe8fde66aa46c953f514ebeb677957aabe8e2192fd623cbfa` |

Git trees: `catalog` is `8d27391f6d3f44a460f6fdd50793c2ebeda73d94`, the crate is
`07419ef741752284876d93e697a0cb46c6b7f820`.

## Checks

```bash
cargo test --locked --offline --manifest-path crates/clouddialect-contracts/Cargo.toml
```

It runs the consumer probe, the forbidden conversions, the snapshot tests and the conformance fixtures.
Two copies of the repository must not share a `target` directory; the second one would silently test
the catalog of the first.

Still to do once the engine's crate exists: compile it against the recorded commit, run these tests
again, and check that a changed, missing or replaced catalog blocks without a network request.

Superseded: the [identities and probes of October 2026](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/qualification/upstream-compatibility.md).
