# CloudDialect format compatibility policy

## Initial MVP and evidence boundary

The maintainer attests that this is a new project and approves document/catalog
**1.0.0** and crate API **0.1.0** as the first MVP versions. This is an owner
publication-history statement, not an independent registry audit or a release
receipt. No publication, successor or end-of-life date is invented here. The schemas
have stood on the public `master` branch as 1.0.0 since 2026-10-23, the day after that
statement. Whether this counts as publication is still open
([version review](../.workflow/ultracode/spec1-closure-2026-12-22/version-review.md#was-100-published-before)).

The source-tested format profile is deliberately narrow:

| Validator crate API | JSON document format | Catalog format | Pack-manifest fixture version |
|---|---|---|---|
| `=0.1.0` | `=1.0.0` | `=1.0.0` | `=0.1.0-rc.1` |

These are SemVer comparator constraints, not a promise about unbuilt future
versions. The pack column describes the actual local-validation example
`0.1.0-rc.1+build.1`; it qualifies declaration-format handling only. No deployed
transformation pack, worker, behavioral equivalence or Spec 2 compatibility
handoff is certified. Other syntactically valid pack versions are not rejected
merely for being absent from this evidence table, but are not thereby qualified.

## Three distinct version spaces

1. **JSON Schema dialect:** schema documents declare Draft 2020-12 in their
   `$schema` field. A document instance's optional `$schema` instead selects its
   exact admitted CloudDialect schema URI; it is not its document-format version.
2. **Document-format version:** JSON instances carry `format_version`. Schema
   catalog entries also identify that format explicitly. Catalog format and
   typed capability-declaration format have their own named version fields;
   neither is inferred from a pack release.
3. **Transformation pack version:** manifests carry `pack.version`; verification
   records carry the tested pack's `pack.version`. Neither selects a schema
   dialect nor establishes artifact identity. Pack toolchains/language ranges
   use the approved Cargo comparator and prerelease rules.

The Rust crate API version is separately recorded in Cargo.toml. It is not an
additional spelling of any of these three document/pack version spaces.

## Change classification and migration

- **MAJOR / breaking:** a change to required fields, field types, permitted enum
  values or validation semantics that makes a previously valid document invalid,
  or reinterprets a security/behavioral claim incompatibly. Do not hide it in a
  MINOR/PATCH release. Removing enum alternatives can break existing documents.
- **MINOR / backward-compatible:** optional additions or broadened optional enum
  choices that keep prior valid documents valid without changing their meaning.
  Backward schema compatibility is not unlimited forward-reader compatibility:
  an old closed enum may still reject a newly introduced value.
- **PATCH:** non-normative corrections such as descriptions/typos, not changes to
  required data or validation behavior.

Every MAJOR release must include a migration guide from the prior format,
identifying changed fields/semantics, examples and positive/negative migration
fixtures. No universal automatic migrator is promised. P0 capability, binding,
configuration and structured-failure requirements define this initial MVP; if
applied to a previously distributed older format they require MAJOR/migration
review. Legacy records missing them fail current validation, never acquire
acceptance through a warning or an optional extension.

## Validator 0.1.0 admission profile

- Exact admitted stable document versions are supported by precedence; build
  metadata is ignored for precedence, not for exact DocumentRef identity.
- A newer stable MINOR may use an actually admitted MAJOR.0.0 base. Only unknown
  root additions are projected for that check, with exact-path warnings; original
  bytes/version remain intact. Unsupported nested additions are rejected, while
  existing freeform/open base-schema data remains valid. Opaque projection
  scopes fail closed rather than guessing.
- Unindexed same-MINOR PATCH versions, prereleases and valid core integers above
  u64 are `unsupported-version`. Malformed SemVer is a version-format error;
  an unsupported MAJOR is `unsupported-major-version`.
- A pack manifest is TOML 1.0. Syntax that only TOML 1.1 has is `unparseable`, even if
  the TOML library in use can read it.
- An explicit admitted schema URI must match the trusted kind/version selection.
  There is no environment, filesystem or network fallback. Unknown mandatory
  extension semantics block separately, even after structural success.
- A reference in a contract's `inputs` or `outputs` must lead to exactly one schema that
  the validator knows ([rules](#references-in-inputs-and-outputs)).

Full SemVer syntax remains representable in documents and manifests; grammar
validity is not a support promise. Structural/semantic success and
EvidenceComplete/Deferred are all non-accepting.

### References in inputs and outputs

Both fields of a behavioral contract hold a JSON Schema. The validator reads each one as
a schema document of its own that has no address. This section alone defines which schema
a reference in it means. It follows JSON Schema Draft 2020-12 and applies whatever
`$schema` the field names.

A contract that breaks one of these rules fails with `unresolvable-reference` and is not
validated any further. The error names one problem per field and where it stands. A
manifest that refers to such a contract fails semantic validation. Nothing is fetched.

**What counts as a schema.** The field itself, and every value that a keyword of Draft 4
to 2020-12 puts in a schema's place, such as those below `properties`, `$defs`, `allOf`
and `items`. All other values are plain data, for example in `const`, `enum`, `default`,
`examples` and unknown keywords, as in extension payloads and in `configuration`. A
`$id`, `$ref` or `$schema` means nothing there.

**An address or anchor names one schema.** This holds even if nothing refers to it.

- An `$id` must give an absolute address, by itself or together with an `$id` around it
  that has a host. Nothing else could complete `"$id": "address.json"`: the field has no
  address, and implementations differ in what they assume instead.
- An `$id` address must be in the normal form of the [URL Standard](https://url.spec.whatwg.org/):
  `https://example.com/a`, not `HTTPS://example.com/a`. The error shows the form to use.
  The limit is 512 bytes.
- Two schemas in a field cannot have the same address. Nor can a schema take an address
  of the catalog in use or of a built-in dialect, even as an exact copy.
- Addresses that differ only in letter case, percent-encoding or an empty query count as
  the same. Implementations disagree on whether `https://example.com/a` and
  `https://example.com/%61` are one address, and the normal form keeps both. A catalog
  that has two such addresses, or one of a built-in dialect, is refused.
- Two schemas under one address cannot have the same anchor. An anchor is an `$anchor`, a
  `$dynamicAnchor` or, as up to Draft 7, what follows `#` in an `$id`, percent-decoded.
- A schema cannot have two members named `$id`, `$anchor` or `$dynamicAnchor`.

`inputs` and `outputs` are separate documents. Both may use an address, and nothing checks
that it then names the same schema.

Use addresses on a host that you control. A later catalog can take any address under
`https://schemas.clouddialect.io/`, and a contract that already uses it would then fail.

**A reference must lead to a schema.** For `$ref`, `$dynamicRef` and `$recursiveRef` it
stands in one of these places. A field cannot supply its own dialect, so for `$schema`
only the last two count.

- The same field, by JSON Pointer, anchor or `$id`.
- The catalog in use. An `$id` inside one of its schemas counts only in that schema, and
  a schema that breaks one of these rules cannot be referred to.
- A JSON Schema dialect that the validator has built in: Draft 4, 6, 7, 2019-09 or
  2020-12. Each is known under `http` and `https`. The address without a version,
  `https://json-schema.org/schema`, is reserved but leads nowhere: it means whichever
  draft is the newest.

The reference is read like this:

- A relative one is completed from the nearest `$id` around it (RFC 3986, section 5.2.2).
  An absolute one stays as written, and a `$schema` must be absolute. The result must
  equal the address character for character.
- A JSON Pointer must end at a schema as defined above, in the catalog and the dialects
  too: `#/$defs/Address` passes and `#/components/schemas/Address` fails.
- Nothing below a repeated member is a target, not even by its anchor or `$id`. Readers
  keep different copies of such a member.
- `id`, the Draft 4 form of `$id`, gives no address and no anchor.

**Nothing else is checked.** A contract can pass although its `inputs` is not a valid JSON
Schema.

The rules on addresses, anchors and targets come from sections 8.1.1, 8.2.1, 8.2.2, 9.1.2
and 9.4.2 of the [Draft 2020-12 core specification](https://json-schema.org/draft/2020-12/json-schema-core).
It requires absolute addresses, recommends an error if schemas compete for one, and leaves
repeated anchors and targets that are no schemas undefined.

The rules date from 2026-12-24 and 25, when the repository had no tag and no release. Once
1.0.0 counts as published, making them stricter is a breaking change; making them more
lenient is not.

## Support window and end of life

Retain each published document-format version and its original stable catalog
paths for **at least 12 calendar months from the publication date of its successor
version**. This is a calendar-month rule, not a fixed 365-day substitution. Keep
the predecessor supported longer if another recorded policy requires it.

To declare EOL, update its catalog/index.json entry's `status` to
`end-of-life-declared`, set `end_of_life_date` no earlier than that minimum window,
and announce the successor, dates and migration guide in the changelog. Record
the actual successor publication evidence before calculating eligibility; a Git
commit date or an absent local tag is not publication proof. Missing dates or
evidence block EOL rather than inventing them. Do not remove retained schema
material prematurely. No initial-MVP EOL has been declared by this document.

Normative scope: [requirements 6–7 and NFR-3](../.kiro/specs/contracts-evidence-foundation/requirements.md),
[approved prerequisite delivery profile](../.kiro/specs/contracts-evidence-foundation/implementation-plan.md).
