# Version review, 2026-12-25 to 27

[Ruling D6](final-report.md#rulings-of-2026-12-25) approves the five schema descriptions,
keeps version 1.0.0 only if no earlier format was published, and asks for a separate
review of the stricter reference checks as a possible breaking change. This is that
review. It also covers three later changes: the TOML 1.0 rule and the limit on nesting for
manifests, and the rules for the catalog. `master` means the state before this work was
merged, `6a70dd5`.

## Outcome
| Question | Answer |
|---|---|
| The five descriptions | Approved. They change no rule and no verdict. |
| Version 1.0.0 | Kept. It was never released, and the owner said on 2026-12-27 that it is not published yet. |
| The stricter checks | Breaking, as the compatibility policy defines it. They fit into 1.0.0, because it is not published. |

## Was 1.0.0 published before?
**It was not released.** GitHub shows no release, tag, deployment, stored build artifact,
Pages site or fork. The only workflow ever committed, on any branch, collects metadata
about its runner. Every committed `Cargo.toml` of the crate says `publish = false`.

**But others may have it.** Merge `619cf63` put the five schemas on `master` as 1.0.0 on
2026-10-23, and the index calls each of them `current`. The repository is public; GitHub
does not show since when. Its clone statistics, which only the owner can see, show how
often it was copied in the last 14 days, but not by whom. The owner's statement that 1.0.0
is the first version is from 2026-10-22, the day before that merge.

So nobody can confirm that no one else has 1.0.0. What the owner could decide is whether
that makes it a published format. On 2026-12-27 the owner said that it is not published yet.
As this run had proposed, the compatibility policy now says that a tagged release publishes a
format and standing on `master` does not. Otherwise every change of a schema on `master`
would need a new version at once.

Not checked:

- GitHub Packages, because this session may read only the repository.
- crates.io and `schemas.clouddialect.io`, the host in the schemas' addresses. Asking
  them would have sent the project's name to outside services.

## The five descriptions
Each schema gained one `description`. Nothing else in `catalog/` changed. The digest of
the catalog changed all the same, from `58db9c1e…` on `master` to `63d19c97…`, so a record
that names the old one no longer matches. Once 1.0.0 is published, such a change
needs a new PATCH version.

## The stricter checks
On `master`, `inputs` and `outputs` only had to be JSON objects, and a manifest could use
TOML 1.1. The [compatibility policy](../../../docs/compatibility-policy.md#references-in-inputs-and-outputs)
has the new rules. All 101 fixtures of `master` give the same result with both libraries.

| Refused in `inputs` and `outputs` | Repair |
|---|---|
| A reference to another document, such as `address.json` | Embed that document under `$defs`, with the full address as its `$id`, and refer to it by that address. |
| A reference to a definition that does not exist | Add the definition or correct the reference. |
| A reference into a group, such as `#/definitions/common/Task` | Move the definition directly below `definitions` or `$defs`. |
| A reference to an address that only a Draft 4 `id` gives | Refer to it by JSON Pointer, or use a newer draft and `$id`. |
| A reference that spells the address of its target differently | Copy the address exactly. |
| A `$schema` that names another dialect, such as OpenAPI's or Draft 3, or no version, or that is relative | Name Draft 4, 6, 7, 2019-09 or 2020-12 by its full address, or leave `$schema` out. |
| An `$id` such as `address.json` or `/schemas/address`, with no full address around it, or one without a host | Write the full address, or leave `$id` out. |
| An `$id` in another spelling, such as `https://example.com` | Use the form that the error shows. |
| An `$id` that gives an address of more than 512 bytes | Shorten it. |
| Two schemas with one address, even if they spell it differently, or with one anchor | Rename or remove one. |
| An `$id` that takes an address of the catalog or a dialect, in any spelling | Choose another address. |
| A schema with two members named `$id`, `$anchor`, `$dynamicAnchor` or `$schema`, or a reference to something below any repeated member | Leave only one of them. |

Every refusal in this table, and every repair, was tried with the current library. A
manifest that refers to a refused contract fails semantic validation too. So does a manifest
with syntax that only TOML 1.1 has; it must be written in TOML 1.0. Since 2026-12-27, so
does one with a value more than 128 levels deep. `master` reads about 1,800 levels in a
release build with a stack of 2 MB, and crashes at about 1,900.

A document of any kind now fails if it has a member named `$serde_json::private::RawValue`.
The JSON library would replace the object around it, so two readers would see different
documents. Another name for the member repairs that. None of the 713 schemas below has one.

The caller of the library can also supply a catalog of its own. It must now keep the same
rules, and a few more, because the JSON Schema engine reads these schemas:

| Refused in such a catalog | Repair |
|---|---|
| A schema with the address of a dialect or of another schema, even in another spelling | Give each schema its own address. |
| An address in another spelling than the normal one, one that cannot be read, a relative one that nothing completes, or one of more than 512 bytes | Write the form that the error shows, or a shorter address. |
| Two schemas under one address with the same anchor | Rename one. |
| An address or anchor that the draft of the schema does not read, because of where it stands or because of the keyword that holds the anchor | Move it, use a keyword of that draft, or name another draft in `$schema`. |
| A Draft 4 `id` at the top that is not the address in the index | Write that address, or leave `id` out. |
| Two members named `$id`, `$anchor`, `$dynamicAnchor` or `$schema` in one schema | Leave only one. |
| A `$schema` in another spelling than the normal one, in a circle, or more than 16 steps away from a draft | Name the draft itself. |
| A JSON Pointer to a place where no keyword puts a schema, such as `#/components/schemas/Address` or `#/$defs` | Move the definition directly below `$defs`. |
| A list of schemas as the value of `$defs` or `properties`, or a member named like an index, such as `0`, in the object below `items` or `allOf` | Give each schema a name, or put it in a list. |
| A member named `$serde_json::private::RawValue` in a schema or in the index | Use another name. |

39 small catalogs that each break one of these rules were tried with both libraries. The
current one refuses all of them. The one on `master` refuses 5 and admits 34, and the
engine could use the schemas of 26 of these. In the other 8 cases it reported an error as
soon as the schema was used.

A schema that nobody can use may still be admitted, because its validity is not checked. One
example is a Draft 7 schema with the anchor `"$id": "#%FF"`, which stands for no text. Both
libraries admit it, and the engine reports an error whenever it is used.

### How many real schemas would fail
SchemaStore serves 713 schemas from its own hosts. Each was used as the `inputs` of a valid
contract. The library on `master` accepts all of them, and the current one refuses 75
([source, program and names](results/schemastore-survey-2026-12-25.txt)):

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

- **If 1.0.0 does not count as published,** the checks belong to it, and the crate stays at
  0.1.0.
- **If it does,** the contract format needs 2.0.0 with a migration guide and fixtures, and
  the crate needs 0.2.0.

The rules for the catalog change no format. They break only a program that supplies a
catalog of its own, so they concern the version of the crate alone.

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
