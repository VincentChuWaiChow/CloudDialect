# Custom verification scripts

Group executable source by responsibility and business domain. Keep generated
reports, baselines and receipts in their recorded `.workflow/` runs, not here.

```text
scripts/
  verification/
    contracts-evidence-foundation/
      cross_validate.py
      measure-domain-coverage.py
      mutation_audit.py
      reference_cases.py
      survey_schemas.py
      toml_cases.py
      verify-p0.py
      verify-planning.py
    execution-isolation/
      check_spec.py
      test_check_spec.py
      test_offline_proposals.py
      ipc_prototype.py
      test_ipc_prototype.py
      storage_prototype.py
      test_storage_prototype.py
      test_storage_repairs.py
      storage_defects.py
      gvisor_experiment.py
      test_gvisor_experiment.py
      reproduce-document-checks.sh
    python-oss-to-s3-pack/
      check_docs.py
```

Each script has one canonical implementation. Previous `.workflow/` command
paths are relative compatibility symlinks. Do not edit or duplicate a link's
implementation; change its canonical file. Tests remain under `tests/`, except
the historical checker sensitivity suite kept beside its checker.

## Run from the repository root

```sh
rtk proxy python3 -m unittest discover -s tests -v
rtk proxy python3 scripts/verification/contracts-evidence-foundation/cross_validate.py
rtk proxy python3 scripts/verification/contracts-evidence-foundation/mutation_audit.py /tmp/mutation-audit
rtk proxy python3 scripts/verification/contracts-evidence-foundation/verify-p0.py P0DocumentationTests.test_full_embedded_schemas_and_toml_parse
rtk proxy python3 scripts/verification/contracts-evidence-foundation/measure-domain-coverage.py
```

`cross_validate.py` needs Python 3.11 to 3.14, because `tomllib` parses TOML 1.1
from 3.15, and the already-installed developer tool `jsonschema`; without
`jsonschema` its unit tests are skipped. It compares fixture verdicts only and is
not a schema regression suite.
`reference_cases.py` writes random JSON Schemas with the expected answer to Req 1.3.
Python's `referencing` (installed with `jsonschema`) decides where a reference leads.
The script has its own copy of the rules that only our
[policy](../docs/compatibility-policy.md#references-in-inputs-and-outputs) has, such
as which addresses are ambiguous. For those rules the cases show that two programs
agree, not that the policy is right. After changing the script or the catalog, run it
without arguments. That rewrites the cases that `cargo test --test reference_cases`
compares with the validator and with Boon. For a larger run, write other cases to a
file and name it in `REFERENCE_CASES`:

```sh
rtk proxy python3 scripts/verification/contracts-evidence-foundation/reference_cases.py /tmp/cases.jsonl 6000 21
cd crates/clouddialect-contracts
REFERENCE_CASES=/tmp/cases.jsonl rtk proxy cargo test --locked --offline --test reference_cases
```

The rules for the schemas of a catalog have another judge, the JSON Schema engine that reads
them. `crates/clouddialect-contracts/src/schema/resources/tests.rs` asks it about 16,100 small
catalogs and some random ones, as part of `cargo test`. For a larger run, raise
`RANDOM_CATALOGS` there.

`toml_cases.py` does for NFR-1.2 what `reference_cases.py` does for Req 1.3. It writes
random TOML with the verdict of Python's `tomllib`, so it needs Python 3.11 to 3.14 too.
`cargo test --test manifest_validation` reads the cases, and `TOML_CASES` names a larger
file. With a directory in place of a count and a seed, it turns the `.toml` files there
into cases, for example those of the official TOML test suite.

`survey_schemas.py DIRECTORY` shows which JSON Schemas in a directory the validator would
refuse inside a contract, and why. Run it on real schemas before you change a rule of
Req 1.3. It fetches nothing.

`mutation_audit.py` is the check that the tests themselves can fail. It plants
defects against the criteria of Spec 1 tasks 2–12 and 15, against the TOML 1.0 rule
(NFR-1.2), and against the rules for manifests on levels, operation ids, missing
lists, empty fields and catalog versions; its docstring names the two kinds of criteria that have none. Then it
edits the five schemas one rule at a time: it deletes every rule, and it makes rules
too generous or too strict. It works in copies of the git-tracked files under the given
directory, which must not exist yet and is not removed afterwards. A run takes
about five minutes on four cores and needs the crate's dependencies in the local
Cargo cache. `tests/test_mutation_audit.py` tests the script itself.
The coverage script requires the documented compiler-matched LLVM tools and
isolated Cargo cache under `/tmp`; it does not install dependencies or tools.
The shell reproduction helper also expects the repository root as its working
directory. Python tools derive the repository root from their canonical path.

**Historical graders are not current implementation acceptance checks.** Their
full default runs retain original draft/branch/hash/scope assertions and may
fail after later authorized implementation. The sensitivity suite and shell
adapter inherit those checks. Preserve the failures and explain their scope;
do not weaken assertions or refresh baselines merely to make a moved tool green.
Focused P0 content cases, current Rust/Python tests and explicit current scope
audits are separate evidence. No script here qualifies native isolation or
authorizes acceptance, deployment, release or security-gate closure.
