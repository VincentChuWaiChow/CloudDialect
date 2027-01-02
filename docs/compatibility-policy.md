# CloudDialect format compatibility policy

## Initial MVP and evidence boundary

The maintainer attests that this is a new project and approves document/catalog
**1.0.0** and crate API **0.1.0** as the first MVP versions. This is an owner
publication-history statement, not an independent registry audit or a release
receipt. No publication, successor or end-of-life date is invented here.

**A tagged release publishes a format; standing on `master` does not.** The schemas have
stood on `master` as 1.0.0 since 2026-10-23, and the repository is public. But nothing has
been released, and the owner said on 2026-12-27 that 1.0.0 is not published yet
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
  the TOML library in use can read it. So is a value more than 128 levels deep, because
  reading it could overflow the stack. In `x.a.b = 1`, `b` stands on level 3.
- A pack manifest fails if an operation has an empty `id`, or if two operations have the same
  one, even if the entries are equal. It also fails if an operation
  lacks `assumptions` or `limitations` (write `[]` for none), if a tool has an empty name, if a field of
  `pack`, `source` or `target` is empty, or if `catalog_min` is above `catalog_max`.
- A document is `unparseable` if it repeats a member in one of its core objects, because
  readers keep different copies. So is a document, catalog index or catalog schema with a
  member named `$serde_json::private::RawValue` anywhere. The JSON library in use would read
  the text of such a member as JSON and put that in place of the object around it.
- An explicit admitted schema URI must match the trusted kind/version selection.
  There is no environment, filesystem or network fallback. Unknown mandatory
  extension semantics block separately, even after structural success.
- A reference in a contract's `inputs` or `outputs` must lead to exactly one schema that
  the validator knows ([rules](#references-in-inputs-and-outputs)).

Full SemVer syntax remains representable in documents and manifests; grammar
validity is not a support promise. Structural/semantic success and
EvidenceComplete/Deferred are all non-accepting.

### Documents from outside

Validate manifests and documents that you do not trust in a process of their own, with
limits on memory and time. The bundled catalog does not protect you from these problems:

- Validation reports every error it finds, and there is no limit on their number. A contract
  of 300 KB with 100,000 incomplete entries has 500,000 errors, which take 840 MB.
- Some checks compare lists with each other, so the number of errors grows with the product
  of their lengths. A manifest of 180 KB with 1,000 operations and a contract of 130 KB with
  1,000 obligations can have a million errors, which take 450 MB. Blocking gaps grow in the
  same way, and each holds the full obligation identifier and the full text of the
  assumption. Documents of 400 KB with one long identifier can take 1 GB.

These are measurements of single cases, not upper limits ([table](../.workflow/ultracode/bg01-closure-2026-12-31/results/validation-cost.json);
a reviewer measured the last one [separately](../.workflow/ultracode/bg01-closure-2026-12-31/report.md#what-stays-dangerous)). Two worse problems were repaired on 2026-12-31: long
identifiers are shortened in errors, and one call reads each referenced document once.

Your project's own `Cargo.lock` decides which TOML parser it uses. Keep `toml_parser` at
1.1.6 or later: with 1.1.5, a manifest of 7 KB can overflow a stack of 2 MB, the usual size
for a thread in Rust, which ends the process. In a debug build, an invalid manifest of 14 KB
can do that even with 1.1.7.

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

- An `$id` must give an absolute address. The nearest `$id` around it completes a relative
  one as in RFC 3986, section 5.2.2, if it is an `http` or `https` address itself. Nothing
  else could complete `"$id": "address.json"`: the field has no address, and
  implementations differ in what they assume instead.
- In a relative address, `..` can only take back a part made of the letters A to Z, digits
  and ``-._~!$&'()*+,;=@``. Implementations differ on others, such as `C:` and `%2E`.
- An `$id` address must be in the normal form of the [URL Standard](https://url.spec.whatwg.org/):
  `https://example.com/a`, not `HTTPS://example.com/a`. The error shows the form to use.
  The limit is 512 bytes.
- Two schemas in a field cannot have the same address. Nor can a schema take an address
  of the catalog in use or of a built-in dialect, even as an exact copy.
- Addresses that differ only in the case of the letters A to Z, in percent-encoding or in
  an empty query count as the same. Implementations disagree on whether
  `https://example.com/a` and `https://example.com/%61` are one address, and the normal
  form keeps both.
- Two schemas under one address cannot have the same anchor. An anchor is an `$anchor` or
  `$dynamicAnchor`, even an empty one, or, as up to Draft 7, what follows `#` in an `$id`,
  percent-decoded.
- A schema cannot have two members named `$id`, `$anchor`, `$dynamicAnchor` or `$schema`.

`inputs` and `outputs` are separate documents. Both may use an address, and nothing checks
that it then names the same schema.

Use addresses on a host that you control. A later catalog can take any address under
`https://schemas.clouddialect.io/`, and a contract that already uses it would then fail.

**A reference must lead to a schema.** For `$ref`, `$dynamicRef` and `$recursiveRef` it
stands in one of these places. A field cannot supply its own dialect, so for `$schema`
only the last two count.

- The same field, by JSON Pointer, anchor or `$id`.
- The catalog in use. An `$id` inside one of its schemas counts only in that schema. Where
  such a schema refers to is not checked here; an error there only shows when a value is
  validated against it.
- A JSON Schema dialect that the validator has built in: Draft 4, 6, 7, 2019-09 or
  2020-12. Each is known under `http` and `https`. The address without a version,
  `https://json-schema.org/schema`, is reserved but leads nowhere: it means whichever
  draft is the newest.

The reference is read like this:

- A relative one is completed like a relative `$id`. An absolute one stays as written, and
  a `$schema` must be absolute. The result must equal the address character for character.
- A JSON Pointer must end at a schema as defined above, in the catalog and the dialects
  too: `#/$defs/Address` passes and `#/components/schemas/Address` fails. It can lead
  into a schema that has its own `$id`. Draft 2020-12 lets implementations refuse that
  (section 9.2.1), so a reference to that `$id` is safer.
- Nothing below a repeated member is a target, not even by its anchor or `$id`. Readers
  keep different copies of such a member.
- `id`, the Draft 4 form of `$id`, gives no address and no anchor.

**Nothing else is checked.** A contract can pass although its `inputs` is not a valid JSON
Schema.

**The catalog keeps the same rules.** It is refused as a whole if two of its schemas have
the same address, if one has the address of a built-in dialect, or if one breaks a rule on
addresses and anchors above. For a catalog schema they are read like this:

- Its address comes from the index and completes relative ones. An `$id` at its top must be
  exactly that address, whatever its draft. In Draft 4 so must an `id`, but it can end in `#`.
- The draft that the `$schema` at its top names decides, directly or through other catalog
  schemas, and otherwise Draft 2020-12. In Draft 4, `id` takes the place of `$id`.
- That draft must be at most 16 steps away. A circle of `$schema` leads to none.
- The `$schema` at its top must be in the normal form.
- An address or anchor must stand where that draft reads it: not below a keyword that a
  later draft added and, up to Draft 7, not beside a `$ref`.
- An anchor must stand in a keyword that the draft reads it from: up to Draft 7 in `$id`,
  after `#`, from Draft 2019-09 on in `$anchor` and from Draft 2020-12 on in
  `$dynamicAnchor` too.
- A JSON Pointer in a reference must end at a place where a keyword puts a schema. An
  OpenAPI document that uses `#/components/schemas/Address` cannot stand in the catalog.
- The value of a keyword that holds schemas by name, such as `$defs`, cannot be a list,
  unless it is empty. If the value of a keyword that can hold a list of schemas, such as
  `allOf` or `items`, is an object, none of its members can have an index as its name, such
  as `0`. A JSON Pointer could otherwise take a value there for a schema.

The JSON Schema engine follows references in random order and takes whatever they lead to
for a schema, with its addresses and anchors. These rules make sure that a reference means
the same in every order. `src/schema/resources/tests.rs` in the contracts crate compares
them with the engine.

They do no more than that. Whether a reference leads anywhere is not checked here either,
nor whether a catalog schema is valid.

**A catalog of your own can crash or stall the validator.** The engine calls itself for
every reference that it follows, every keyword that holds a schema and every level of the
document. If a schema refers to itself, as one for a tree does, a deeply nested document can
overflow the stack, which ends the process. If it does so twice at one place, the time doubles
with every level. A chain of a few hundred `$ref` can overflow the stack too. The bundled
schemas never refer to themselves. So only use a catalog that you trust. If a schema in it
refers to itself, this is one more reason to keep [documents from outside](#documents-from-outside)
in a process of their own.

The rules on addresses, anchors and targets come from sections 8.1.1, 8.2.1, 8.2.2, 9.1.2
and 9.4.2 of the [Draft 2020-12 core specification](https://json-schema.org/draft/2020-12/json-schema-core).
It requires absolute addresses, recommends an error if schemas compete for one, and leaves
repeated anchors and targets that are no schemas undefined.

The rules date from 2026-12-24 to 26, when the repository had no tag and no release. Once
1.0.0 is published, making them stricter is a breaking change; making them more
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
