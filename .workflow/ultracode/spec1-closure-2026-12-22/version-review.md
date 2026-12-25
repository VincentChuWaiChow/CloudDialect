# Version review, 2026-12-25

[Ruling D6](final-report.md#rulings-of-2026-12-25) approves the five schema descriptions,
keeps version 1.0.0 only if no earlier format was published, and asks for a separate
review of the stricter reference checks as a possible breaking change. This is that
review. It also covers the TOML 1.0 rule for manifests, which was added on the same day.

## Outcome
| Question | Answer |
|---|---|
| The five descriptions | Approved. They change no rule and no verdict. |
| Version 1.0.0 | Kept for now. GitHub shows no earlier release, but not every place was checked. **The owner still has to confirm that nobody was given 1.0.0.** |
| The stricter checks | Breaking, as the compatibility policy defines it. They fit into 1.0.0 only if it has not been released. Otherwise they need 2.0.0. |

## Was 1.0.0 published before?
The repository on GitHub shows no sign of it. It has no release, tag, deployment, stored
build artifact, Pages site or fork. The only workflow ever committed, on any branch,
collects metadata about its runner. Every committed `Cargo.toml` of the crate says
`publish = false`.

Not checked:

- GitHub Packages, because this session may read only the repository.
- crates.io and `schemas.clouddialect.io`, the host in the schemas' addresses. Asking
  them would have sent the project's name to outside services.
- Copies given to someone directly. The repository is public, so anyone can read or copy
  the schemas on `master`.

## The five descriptions
Each schema gained one `description`. Nothing else in `catalog/` changed. The digest of
the catalog changed all the same, from `58db9c1e…` on `master` to `63d19c97…`, so a record
that names the old one no longer matches. After a release, such a change needs a new
PATCH version.

## The stricter checks
On `master`, `inputs` and `outputs` only had to be JSON objects, and a manifest could use
TOML 1.1. The [compatibility policy](../../../docs/compatibility-policy.md#references-in-inputs-and-outputs)
has the new rules. All 101 fixtures of `master` give the same result with both libraries.

| Refused now | Repair |
|---|---|
| A reference to another document, such as `address.json` | Embed that document under `$defs`, with the full address as its `$id`, and refer to it by that address. |
| A reference into a group, such as `#/definitions/common/Task` | Move the definition directly below `definitions` or `$defs`. |
| A `$schema` that names another dialect, such as OpenAPI's or Draft 3 | Name Draft 4, 6, 7, 2019-09 or 2020-12, or leave `$schema` out. |
| An `$id` such as `address.json` or `/schemas/address`, with no full address around it | Write the full address, or leave `$id` out. |
| An `$id` in another spelling, such as `https://example.com` | Use the form that the error shows. |
| Two schemas with one address or one anchor, or an address of the catalog or a dialect | Rename or remove one. |
| A manifest with syntax that only TOML 1.1 has | Write it in TOML 1.0. |
| A catalog, supplied by the caller, in which a schema has a dialect's address | Give that schema its own address. |

A manifest that refers to a refused contract fails semantic validation too.

### How many real schemas would fail
SchemaStore serves 713 schemas from its own host. Each was used as the `inputs` of a valid
contract. The library on `master` accepts all of them, and the current one refuses 75:

- 71 refer to another document, 51 by a relative address and 20 by an absolute one. The
  owner decided on 2026-12-24 that such contracts must fail. For 34 of them the other
  documents were at hand; embedded as described above, all 34 pass.
- 4 refer to a definition inside a group. Draft 2020-12 leaves the meaning of that
  undefined. Refusing it was this run's choice. Allowing it later would break nobody.

The 638 accepted schemas hold 20,190 references. A check that shares no code with the
validator found that each leads somewhere.

This says little about the rules on addresses, because 708 of the 713 have an absolute
`$id` at the top. How often other authors write a relative one is not known.

### Classification
The policy calls a change breaking if it makes a valid document invalid. Req 1.3 and
NFR-1.2 asked for most of these checks from the start; the rules on competing addresses go
further than the words of Req 1.3. Neither helps someone whose contract stops passing.

- **If 1.0.0 has not been released,** the checks belong to it, and the crate stays at 0.1.0.
- **If it has,** the contract format needs 2.0.0 with a migration guide and fixtures. If the
  crate was given out as well, it needs 0.2.0.

### Other changes since `master`
- For a repeated member, `byte_offset` now counts from the start of the document.
- `new_document_id` is new. No public item was removed or renamed.

## What can still cause trouble
- **A growing catalog.** A contract fails from the day on which the catalog takes an address
  that the contract already uses. The policy advises addresses on a host of one's own.
- **Other tools.** The checks are in this validator, not in the five schemas. A tool that
  applies only the schemas accepts contracts that this validator refuses.
- **Other implementations.** The conformance corpus has one fixture for these checks, batch
  3.2.61. Another validator could pass the whole corpus and still accept competing
  addresses or TOML 1.1. New fixtures need the owner's approval.
