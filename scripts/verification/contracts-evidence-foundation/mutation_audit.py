#!/usr/bin/env python3
"""Prove that the tests behind Spec 1 tasks 2-12 and 15, the rules for
manifests on syntax, levels, operation ids, missing lists, empty fields and catalog versions (task 16),
and the rules on what validation may cost (tasks 10, 13, 14 and 17) can fail.

Each case plants one defect against one acceptance criterion in a disposable
copy of the repository and names the test that must notice it, or the test file
that must no longer compile:

  killed    the named test failed, or the named file did not compile
  survived  the named test passed, so the criterion is unproven
  invalid   something else did not build, or the named test did not run

Every target must first pass on the unmodified copy. Two kinds of criteria have
no case: the review of format migrations (task 4) is a decision, not code, and
every build of the copy shows that the crate compiles (tasks 9 and 15).

It then edits the five schemas, one rule at a time. First it deletes every keyword
and list entry. Then it makes rules too generous or too strict: a closed list
gains a value, a bound moves by one, a pattern is loosened or tightened, an
optional field becomes required. An edit that no schema test notices is a gap,
unless it is a deletion that a neighbouring rule already implies.

This repository is never edited. The defects are compiled and run, but none opens a
connection or starts a process. The exit status is 0 only if every defect is
killed and no gap is left.

Usage: mutation_audit.py WORK_DIR [RESULT_JSON]
WORK_DIR must not exist yet and must lie outside the repository. Only files that
git tracks are copied, as they are on disk, so add new test files to git first.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from itertools import permutations
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = "clouddialect-contracts"
CRATE = f"crates/{PACKAGE}"
WORKERS = min(4, os.cpu_count() or 1)
# Optimised dependencies make each test run about five times faster.
CARGO = ["cargo", "--config", 'profile.dev.package."*".opt-level=1']
# These targets read catalog/ when they run, so a schema edit needs no rebuild.
READS_CATALOG = {"behavioral_schema", "evidence_schema", "verification_schema", "catalog_schemas", "catalog_index"}

BC, ER, VR, CI, XR = (
    f"catalog/schemas/{name}/1.0/schema.json"
    for name in ("behavioral-contract", "evidence-record", "verification-result", "catalog-index", "extension-registry")
)
SCHEMA_TESTS = {BC: "behavioral_schema", ER: "evidence_schema", VR: "verification_schema", CI: "catalog_schemas", XR: "catalog_schemas"}
INDEX, SEED = "catalog/index.json", "catalog/extension-registry.json"
STRUCTURAL, REFERENCES, VERSION, RESERVED, MANDATORY, SEMANTIC, COMPLETENESS, SHORTENED, LOOKUPS, MAPPING = (
    f"{CRATE}/src/validator/{name}.rs"
    for name in ("structural", "fragment_references", "version", "extensions", "mandatory_extensions", "semantic", "behavioral", "shortened", "lookups", "fidelity")
)
LOADER, SNAPSHOT, EMBEDDED, CATALOG, ADDRESSES, RESOURCES = (
    f"{CRATE}/src/schema/{name}.rs" for name in ("loader", "snapshot", "embedded", "catalog", "addresses", "resources")
)
VERIFICATION, EVIDENCE, CONTRACT, IDENTITY = (
    f"{CRATE}/src/documents/{name}.rs" for name in ("verification", "evidence", "behavioral_contract", "references")
)
MANIFEST, MANIFEST_VALIDATOR = (f"{CRATE}/src/manifest/{name}.rs" for name in ("types", "validator"))
PHASE = f"{CRATE}/src/errors/phase.rs"

FIDELITY = ("properties", "obligations", "items", "properties", "behavioral_fidelity")
RESOURCE = ("properties", "resource_dependencies", "items")
RETRY = (*RESOURCE, "allOf", 2)
TEST = ("properties", "tests", "items")
FAILURE = ("$defs", "failure")
DETAIL = (*FAILURE, "properties", "detail")


def at(value, path):
    for key in path:
        value = value[key]
    return value


def drop(*path):
    return lambda document: at(document, path[:-1]).pop(path[-1])


def put(new, *path):
    return lambda document: at(document, path[:-1]).__setitem__(path[-1], new)


def unlist(item, *path):
    return lambda document: at(document, path).remove(item)


def enlist(item, *path):
    return lambda document: at(document, path).append(item)


def rename(old, new, *path):
    return lambda document: at(document, path).__setitem__(new, at(document, path).pop(old))


def swap(old, new):
    def edit(text):
        assert text.count(old) == 1, f"{text.count(old)} matches for {old!r}"
        return text.replace(old, new)
    return edit


def forget_extensions(model):
    """Make one typed model drop its extension members when it is written."""
    def edit(text):
        before, after = text.split(f"pub struct {model} {{")
        return f"{before}pub struct {model} {{" + after.replace("#[serde(flatten)]", "#[serde(skip_serializing)]", 1)
    return edit


FROM_PARTS = "        Self::from_parts(INDEX.to_vec(), material())"
READ_CATALOG = """\
        fn read(root: &std::path::Path, dir: &std::path::Path, parts: &mut BTreeMap<String, Vec<u8>>) {
            for entry in std::fs::read_dir(dir).unwrap() {
                let path = entry.unwrap().path();
                if path.is_dir() {
                    read(root, &path, parts);
                } else {
                    let name = path.strip_prefix(root).unwrap().to_str().unwrap().to_owned();
                    parts.insert(name, std::fs::read(&path).unwrap());
                }
            }
        }
        if let Some(root) = std::env::var_os("CLOUDDIALECT_CATALOG_DIR") {
            let (root, mut parts) = (std::path::PathBuf::from(root), BTreeMap::new());
            read(&root, &root, &mut parts);
            return Self::from_parts(parts.remove("index.json").unwrap(), parts);
        }
"""
ACCESSOR = "pub fn get_embedded_schema(uri: &str) -> Option<&'static [u8]> {\n"
READ_SCHEMA = """\
    if let Some(root) = std::env::var_os("CLOUDDIALECT_CATALOG_DIR") {
        let name = uri.strip_prefix("https://schemas.clouddialect.io/")?.replace(".0/schema.json", "/schema.json");
        let bytes = std::fs::read(std::path::Path::new(&root).join("schemas").join(name)).ok()?;
        return Some(Box::leak(bytes.into_boxed_slice()));
    }
"""
CONVERSIONS = "".join(
    f"\nimpl From<{source}> for {result} {{\n    fn from(_: {source}) -> Self {{\n        unreachable!()\n    }}\n}}\n"
    for source, result in permutations(("StructuralResult", "SemanticResult", "crate::BehavioralResult"), 2)
)
BLOCKERS = "        .enumerate()\n        .map(|(index, value)| {"
PAYLOAD_CLEARS = """\
        .enumerate()
        .filter(|(_, prefix)| {
            let claimed = format!("{}:", prefix.as_str().unwrap_or_default());
            !document.as_object().is_some_and(|fields| fields.keys().any(|key| key.starts_with(&claimed)))
        })
        .map(|(index, value)| {"""
MAJOR = "unsupported-major-version {:?}; see {COMPATIBILITY}"
READ_VARIABLE = '        let _ = std::env::var_os("CLOUDDIALECT_CATALOG_DIR");\n'
DUPLICATES = "    if !uris.insert(identity(uri)) || !paths.insert(path) {"
FOUND = "        let schema = if place.is_empty() || place.starts_with('/') {"
SCHEMA_FIELD = '#[serde(rename = "$schema", skip_serializing_if = "Option::is_none")]'

# (test target, test that must fail): [(task, criterion, file, defect)]
# The "doc" entry stands for the six conversion doctests; all of them must fail. "lib" has the
# tests of private functions.
MUST_CATCH = {
    ("behavioral_schema", "minimal_contract_and_explicit_schema_selector_validate"): [
        (2, "$schema is declared", BC, drop("$schema")),
        (2, "$id is declared", BC, drop("$id")),
    ],
    ("behavioral_schema", "every_required_base_field_is_enforced"): [
        (2, "missing required field fails", BC, unlist("side_effects", "required")),
    ],
    ("behavioral_schema", "each_obligation_has_exactly_one_nonempty_support_alternative"): [
        (2, "obligation without support fails", BC, drop("properties", "obligations", "items", "oneOf")),
    ],
    ("behavioral_schema", "fidelity_is_closed_without_promoting_structural_success"): [
        (2, "unknown fidelity fails", BC, drop(*FIDELITY, "enum")),
    ],
    ("behavioral_schema", "every_resource_dimension_must_be_covered_on_that_dependency"): [
        (2, "uncovered dimension fails", BC, drop(*RETRY)),
        (2, "unrelated assumption does not cover", BC, drop(*RETRY, "anyOf", 1, "properties")),
    ],
    ("behavioral_schema", "all_known_unknown_combinations_and_partial_knowledge_are_valid"): [
        (2, "partial knowledge passes", BC, rename("anyOf", "oneOf", *RETRY)),
    ],
    ("behavioral_schema", "known_behavior_declarations_cannot_be_empty_or_wrongly_typed"): [
        (2, "malformed declaration fails", BC, drop(*RESOURCE, "properties", "known_behavior", "properties", "retry", "minLength")),
    ],
    ("behavioral_schema", "community_extensions_are_valid_but_invalid_namespace_spellings_are_not"): [
        (2, "community extension passes", BC, drop("patternProperties")),
    ],
    ("evidence_schema", "required_base_fields_and_classification_are_not_defaulted"): [
        (3, "missing classification fails", ER, unlist("classification", "required")),
    ],
    ("evidence_schema", "inferred_reasoning_cannot_be_empty_or_absent"): [
        (3, "inferred without reasoning fails", ER, drop("else", "then", "properties", "reasoning_chain", "minItems")),
    ],
    ("evidence_schema", "unknown_assumptions_require_nonempty_complete_entries"): [
        (3, "unknown without assumptions fails", ER, drop("else", "else", "required")),
    ],
    ("evidence_schema", "explicit_classifications_require_their_declared_support"): [
        (3, "observed with provenance passes", ER, enlist("reasoning_chain", "then", "required")),
    ],
    ("evidence_schema", "extensions_are_preserved_data_not_implicit_evidence"): [
        (3, "community extension passes", ER, drop("patternProperties")),
    ],
    ("verification_schema", "tests_are_nonempty_with_explicit_identity_outcome_and_obligations"): [
        (4, "empty tests fail", VR, drop("properties", "tests", "minItems")),
        (4, "missing obligation link fails", VR, unlist("obligation_ids", *TEST, "required")),
    ],
    ("verification_schema", "every_nonpass_requires_a_bounded_structured_unicode_failure"): [
        (4, "non-pass without a failure fails", VR, drop(*TEST, "then")),
        (4, "empty failure detail fails", VR, drop(*DETAIL, "minLength")),
        (4, "overlong failure detail fails", VR, put(2001, *DETAIL, "maxLength")),
        (4, "failure given as a string fails", VR, drop(*FAILURE, "type")),
        (4, "unknown failure key fails", VR, put(True, *FAILURE, "unevaluatedProperties")),
    ],
    ("verification_schema", "algorithm_names_and_digest_shapes_are_closed_but_hashes_still_need_verification"): [
        (4, "md5 fails", VR, drop("$defs", "content_hash", "properties", "algorithm", "enum")),
    ],
    ("verification_schema", "approval_requires_all_fields_and_utc_z_but_never_authenticates_an_approver"): [
        (4, "acceptance without approvers fails", VR, unlist("approver_identities", "properties", "acceptance", "required")),
    ],
    ("verification_schema", "valid_community_extensions_do_not_replace_required_core_fields"): [
        (4, "community extension passes", VR, drop("patternProperties")),
    ],
    ("verification_schema", "required_configuration_context_and_artifact_identities_are_enforced"): [
        (4, "missing configuration fails", VR, unlist("configuration", "required")),
        (4, "missing binding fails", VR, unlist("binding", "required")),
    ],
    ("verification_schema", "every_artifact_reference_requires_its_content_hash"): [
        (4, "missing pack or toolchain digest fails", VR, unlist("content_hash", "$defs", "versioned_artifact", "required")),
    ],
    ("verification_schema", "complete_record_has_structure_not_authenticated_authority"): [
        (4, "complete record passes", VR, enlist("reviewed_by", "required")),
    ],
    ("catalog_schemas", "index_requires_nonempty_application_list_and_explicit_resolver_resources"): [
        (5, "index without schemas fails", CI, unlist("schemas", "required")),
    ],
    ("catalog_schemas", "end_of_life_status_requires_a_valid_date"): [
        (5, "end of life without a date fails", CI, drop("properties", "schemas", "items", "then")),
    ],
    ("catalog_schemas", "empty_registry_seed_is_valid_but_not_identity_authentication"): [
        (6, "seed validates", XR, put(1, "properties", "extensions", "minItems")),
        (6, "seed file is present", SEED, None),
    ],
    ("catalog_schemas", "registry_entries_require_all_metadata_and_real_dates"): [
        (6, "missing entry field fails", XR, unlist("owner", "properties", "extensions", "items", "required")),
    ],
    ("catalog_index", "delivered_inventory_contains_all_five_kinds_and_its_own_schema"): [
        (5, "index lists its own schema", INDEX, drop("schemas", 3)),
        (7, "all five schemas are listed", INDEX, drop("schemas", 4)),
        (7, "listed paths exist", INDEX, put("schemas/evidence-record/1.1/schema.json", "schemas", 1, "catalog_path")),
        (7, "every entry is current", INDEX, put("supported", "schemas", 0, "status")),
    ],
    ("catalog_index", "exact_uri_uniqueness_and_path_aliasing_span_both_lists"): [
        (8, "one URI for two files fails", CATALOG, swap(DUPLICATES, "    uris.insert(identity(uri));\n    if !paths.insert(path) {")),
        (8, "two URIs for one file fail", CATALOG, swap(DUPLICATES, "    paths.insert(path);\n    if !uris.insert(identity(uri)) {")),
    ],
    ("catalog_index", "another_spelling_of_an_address_is_no_other_address"): [
        (8, "a respelled URI for another file fails", CATALOG, swap("uris.insert(identity(uri))", "uris.insert(uri.as_bytes().to_vec())")),
    ],
    ("catalog_loading", "normalized_builtin_aliases_and_fragment_resource_identifiers_are_rejected"): [
        (8, "a respelled dialect address fails", CATALOG, swap("dialect_addresses().map(|uri| identity(&uri)).collect()", "BTreeSet::new()")),
    ],
    ("catalog_index", "application_identity_kind_version_and_directory_must_agree"): [
        (8, "schema at another path fails", CATALOG, swap('|| entry.catalog_path != format!("schemas/{kind}/{directory}/schema.json")', "")),
    ],
    ("catalog_index", "noncanonical_paths_and_reserved_index_material_are_rejected"): [
        (8, "path traversal fails", CATALOG, swap(' || part == ".."', "")),
        (8, "NUL in a path fails", CATALOG, swap(", '\\0']", "]")),
    ],
    ("catalog_index", "malformed_and_shape_invalid_index_bytes_are_rejected"): [
        (8, "index error has its position", CATALOG, swap(".min(bytes.len())", ".min(0)")),
    ],
    ("catalog_loading", "pinned_engine_compiles_all_embedded_schemas_and_validates_real_catalog_documents"): [
        (7, "index validates against its schema", INDEX, put("retired", "schemas", 0, "status")),
    ],
    ("catalog_loading", "unknown_uri_errors_include_exact_uri_without_prefix_or_file_fallback"): [
        (8, "error names the exact URI", LOADER, swap('format!("Unresolvable catalog URI: {url}")', '"Unresolvable catalog URI".to_owned()')),
        (8, "only exact URIs resolve", SNAPSHOT, swap("(id == uri).then_some(bytes)", "uri.starts_with(id).then_some(bytes)")),
    ],
    ("catalog_loading", "actual_boon_adapter_returns_only_the_owned_snapshot_values"): [
        (8, "explicit snapshot is used", LOADER, swap(
            "(snapshot: CatalogSnapshot) -> Self {\n        Self { snapshot }",
            "(_: CatalogSnapshot) -> Self {\n        Self { snapshot: CatalogSnapshot::embedded().unwrap() }")),
    ],
    ("conformance", "integration/catalog/snapshot-environment-immunity"): [
        (8, "embedded catalog ignores the environment", EMBEDDED, swap(FROM_PARTS, READ_CATALOG + FROM_PARTS)),
        (8, "static accessor ignores the environment", EMBEDDED, swap(ACCESSOR, ACCESSOR + READ_SCHEMA)),
    ],
    ("catalog_loading", "nested_resource_ids_cannot_shadow_a_dialect_that_the_engine_has_built_in"): [
        (8, "a problem in a named schema counts", RESOURCES, swap(
            "self.walk(schema, Place { kept, ..inner })?;", "let _ = self.walk(schema, Place { kept, ..inner });")),
    ],
    ("catalog_loading", "an_unreadable_or_repeated_name_cannot_hide_a_shadowing_resource_id"): [
        (8, "no other problem hides a shadowing address", RESOURCES, swap("Err((_, problem)) => Some(problem),", "Err(_) => None,")),
    ],
    ("catalog_loading", "no_catalog_file_can_hide_json_in_a_member_that_serde_json_replaces"): [
        (8, "catalog files are read as they are written", CATALOG, swap("let (_, value) = read_json(bytes)", "let value = serde_json::from_slice(bytes)")),
    ],
    ("catalog_loading", "a_catalog_schema_keeps_the_rules_of_a_contract_field"): [
        (8, "a problem with an address is a refusal", CATALOG, swap(".map_err(|problem| invalid(&problem))?;", ".ok();")),
        (8, "no catalog schema takes another spelling of a dialect address", RESOURCES, swap(
            "taken.extend(dialect_addresses()", "taken.extend(dialect_addresses().take(0)")),
        (8, "support schemas are checked", CATALOG, swap(".chain(support.map(", ".chain(support.take(0).map(")),
        (8, "the refusal names the schema", RESOURCES, swap('"Catalog schema {address} has', '"A catalog schema has')),
        (8, "the address of a catalog schema completes relative ones", RESOURCES, swap("Found::new(address, top, &self.taken", 'Found::new("", top, &self.taken')),
    ],
    ("catalog_loading", "a_draft_4_schema_gives_its_addresses_with_id"): [
        (8, "Draft 4 calls it id", RESOURCES, swap('let id = if self.draft == "draft-04" {', "let id = if false {")),
        (8, "a schema can name its draft through another", RESOURCES, swap("|address| self.top(address)?.dialect())", "|_| None)")),
        (8, "a draft can be several schemas away", RESOURCES, swap(".take(MOST_DIALECT_STEPS)", ".take(2)")),
        (8, "a dialect is named without its fragment", RESOURCES, swap("Self::Text(uri) => Some(split_fragment(uri).0),", "Self::Text(uri) => Some(uri),")),
        (8, "the fragment of a dialect does not count", RESOURCES, swap('*keyword != "$schema"\n                && ', "true && ")),
        (8, "the newest draft counts where none is known", RESOURCES, swap(".unwrap_or(NEWEST_DRAFT)", '.unwrap_or("draft-04")')),
        (8, "a dialect has one spelling", RESOURCES, swap("draft_of(address).is_none() && ", "false && ")),
        (8, "Draft 4 cannot repeat $id either", RESOURCES, swap('[id, "$id", ', "[id, ")),
    ],
    ("catalog_loading", "a_catalog_schema_names_its_draft_in_at_most_16_steps"): [
        (8, "17 steps are too many", RESOURCES, swap(".nth(MOST_DIALECT_STEPS)", ".nth(MOST_DIALECT_STEPS + 1)")),
        (8, "16 steps lead to the draft", RESOURCES, swap(".take(MOST_DIALECT_STEPS)", ".take(MOST_DIALECT_STEPS - 1)")),
    ],
    ("catalog_loading", "a_catalog_schema_has_the_address_of_the_index"): [
        (8, "the index gives a catalog schema its address", RESOURCES, swap("if is_id && in_catalog && ", "if false && is_id && in_catalog && ")),
        (8, "no anchor is in that address", RESOURCES, swap("if uri == address && anchor.is_empty() {", "if uri == address {")),
        (8, "an address in the index stays short", RESOURCES, swap("address.len() > LONGEST_ADDRESS", "address.len() > usize::MAX - 1")),
    ],
    ("catalog_loading", "an_anchor_in_a_catalog_schema_has_a_form_that_its_own_draft_knows"): [
        (8, "$anchor came with Draft 2019-09", RESOURCES, swap('"$anchor" => self.draft >= "draft/2019-09",', '"$anchor" => true,')),
        (8, "$dynamicAnchor came with Draft 2020-12", RESOURCES, swap(
            '"$dynamicAnchor" => self.draft >= "draft/2020-12",', '"$dynamicAnchor" => self.draft >= "draft/2019-09",')),
        (8, "from Draft 2019-09 on, $id has no anchor", RESOURCES, swap('self.draft <= "draft-07" || !in_catalog', "true")),
    ],
    ("catalog_loading", "no_value_in_a_catalog_schema_only_looks_like_a_schema_to_a_json_pointer"): [
        (8, "a list does not hold named schemas", RESOURCES, swap("Node::Array(list)) => !list.is_empty(),", "Node::Array(_)) => false,")),
        (8, "an empty list does no harm", RESOURCES, swap("Node::Array(list)) => !list.is_empty(),", "Node::Array(_)) => true,")),
        (8, "a number names no member in items", RESOURCES, swap(
            "(Holds::Listed | Holds::OneOrListed, Node::Object(members)) => {", "(Holds::Listed, Node::Object(members)) => {")),
        (8, "a number names no member in allOf", RESOURCES, swap(
            "(Holds::Listed | Holds::OneOrListed, Node::Object(members)) => {", "(Holds::OneOrListed, Node::Object(members)) => {")),
        (8, "01 is no index", RESOURCES, swap(".any(|name| index(name).is_some())", ".any(|name| name.parse::<usize>().is_ok())")),
        (8, "a repeated member hides no such value", RESOURCES, swap("if misleads(&how, value) {", "if misleads(&how, value) && values.len() == 1 {")),
    ],
    ("catalog_loading", "a_name_in_a_catalog_schema_stands_where_its_own_draft_reads_it"): [
        (8, "an anchor stands where an address does", RESOURCES, swap("if !is_read || !is_known {", "if (is_id && !is_read) || !is_known {")),
        (8, "no address is under a newer keyword", RESOURCES, swap("place.read && first_draft <= self.draft", "place.read")),
        (8, "no address is below a newer keyword", RESOURCES, swap("place.read && first_draft <= self.draft", "first_draft <= self.draft")),
        (8, "up to Draft 7 no address is beside a $ref", RESOURCES, swap(' || !members.contains_key("$ref")', " || true")),
        (8, "later drafts read an address beside a $ref", RESOURCES, swap('self.draft > "draft-07" || ', "")),
        (8, "contains came with Draft 6", RESOURCES, swap('"propertyNames" => (Holds::One, "draft-06")', '"propertyNames" => (Holds::One, "draft-04")')),
        (8, "then came with Draft 7", RESOURCES, swap('"then" => (Holds::One, "draft-07")', '"then" => (Holds::One, "draft-06")')),
        (8, "prefixItems came with Draft 2020-12", RESOURCES, swap('(Holds::Listed, "draft/2020-12")', '(Holds::Listed, "draft/2019-09")')),
    ],
    ("catalog_loading", "a_reference_in_a_catalog_schema_ends_where_a_keyword_puts_a_schema"): [
        (8, "a reference ends at a schema", RESOURCES, swap('&& place.starts_with(b"/")', "&& false")),
        (8, "the place in a reference is decoded", RESOURCES, swap("percent_decode(split_fragment(reference).1)", "split_fragment(reference).1.as_bytes().to_vec()")),
        (8, "128 steps are not too many", RESOURCES, swap("count() <= DEEPEST_PLACE", "count() < DEEPEST_PLACE")),
        (8, "129 steps are too many", RESOURCES, swap("count() <= DEEPEST_PLACE", "count() <= DEEPEST_PLACE + 1")),
    ],
    ("lib", "a_dialect_belongs_to_the_draft_that_the_engine_uses_for_it"): [
        (8, "a part of a dialect has its draft", ADDRESSES, swap('.or(dialect.find("/meta/"))', "")),
    ],
    ("lib", "a_name_is_admitted_where_the_engine_always_finds_it"): [
        (8, "$defs came with Draft 2019-09", RESOURCES, swap('"dependentSchemas" => (Holds::Named, "draft/2019-09")', '"dependentSchemas" => (Holds::Named, "draft-07")')),
        (8, "a wrong admission differs from the engine", RESOURCES, swap("if misleads(&how, value) {", "if false && misleads(&how, value) {")),
        (8, "a wrong refusal differs from the engine", RESOURCES, swap("steps.next_if(|step| index(step).is_some());", "")),
        (8, "only an index follows items", RESOURCES, swap("steps.next_if(|step| index(step).is_some());", "steps.next();")),
        (8, "a name where the draft does not read it differs from the engine", RESOURCES, swap("if !is_read || !is_known {", "if !is_known {")),
    ],
    ("lib", "a_reference_in_an_admitted_catalog_has_one_meaning"): [
        (8, "a reference to other data gets two meanings", RESOURCES, swap('&& place.starts_with(b"/")', "&& false")),
    ],
    ("lib", "the_engine_reads_what_the_rules_have_seen"): [
        (10, "a name that hides JSON makes the two readings differ", RESOURCES, swap(
            "if name == REPLACED_BY_ITS_TEXT {", "if false && name == REPLACED_BY_ITS_TEXT {")),
        (10, "the last copy of a repeated member counts", RESOURCES, swap(".push(map.next_value()?)", ".insert(0, map.next_value()?)")),
    ],
    ("catalog_loading", "library_code_names_no_network_environment_process_or_file_api"): [
        (8, "loader opens no connection", LOADER, swap(
            "        let bytes = self.snapshot", "        let _ = std::net::TcpStream::connect::<&str>;\n        let bytes = self.snapshot")),
        (8, "semantic validation ignores the environment", SEMANTIC, swap(
            "        let structural = self.validate_structural", READ_VARIABLE + "        let structural = self.validate_structural")),
        (8, "manifest validation ignores the environment", MANIFEST_VALIDATOR, swap(
            "        let (local, manifest) = Self::check_local", READ_VARIABLE + "        let (local, manifest) = Self::check_local")),
    ],
    ("catalog_snapshot", "exact_p0_binary_encoding_matches_independent_sha256_vector"): [
        (8, "digest encoding is fixed", SNAPSHOT, swap("hasher.update(length.to_be_bytes());", "let _ = length;")),
    ],
    ("structural_validation", "schema_formats_are_assertions_not_only_annotations"): [
        (8, "formats are asserted", STRUCTURAL, swap("        compiler.enable_format_assertions();\n", "")),
    ],
    ("doc", "Result (line"): [
        (9, "no conversion between phase results", PHASE, lambda text: text + CONVERSIONS),
    ],
    ("phase_results", "structural_result_has_only_its_canonical_diagnostic_fields"): [
        (9, "no accepting structural field (also task 10)", PHASE, swap("    pub warnings:", '    #[serde(rename = "accepted")]\n    pub warnings:')),
    ],
    ("verification_models", "completeness_result_has_only_the_three_non_accepting_outcomes"): [
        (9, "no accepting completeness outcome", VERIFICATION, swap(
            "    Deferred,\n    EvidenceComplete,\n",
            '    Deferred,\n    #[serde(rename = "accepted")]\n    EvidenceComplete,\n')),
    ],
    ("evidence_completeness", "observed_and_inferred_support_can_be_evidence_complete_but_never_verification"): [
        (9, "no verification reference", COMPLETENESS, swap(
            "verification_result: None,",
            "verification_result: Some(crate::DocumentRef { id: String::new(), format_version: String::new() }),")),
        (9, "no projected test results", COMPLETENESS, swap(
            "test_results: Vec::new(),",
            "test_results: vec![crate::TestResult { test_id: String::new(), obligation_ids: Vec::new(), "
            "outcome: crate::TestOutcome::Pass, origin_identity: String::new(), failure_description: None }],")),
    ],
    # This file has no test. Spec 2 uses the library as it does, so it has to compile.
    ("public_api_compatibility", "upstream_signatures.rs"): [
        (9, "consumer signatures stay as agreed", SNAPSHOT, swap(
            "pub fn digest(&self) -> &ContentHash {\n        &self.digest", "pub fn digest(&self) -> ContentHash {\n        self.digest.clone()")),
        (9, "a new completeness outcome needs a review", VERIFICATION, swap("    EvidenceComplete,\n", "    EvidenceComplete,\n    Accepted,\n")),
    ],
    ("document_identifiers", "ten_thousand_identifiers_from_four_processes_are_distinct_and_random"): [
        (9, "identifiers differ between processes", IDENTITY, swap("    uuid::Uuid::new_v4()", """\
    static CREATED: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let number = CREATED.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    uuid::Builder::from_random_bytes(u128::from(number).to_be_bytes()).into_uuid()""")),
        (9, "identifiers have 122 random bits", IDENTITY, swap("    uuid::Uuid::new_v4()", """\
    let (high, _) = uuid::Uuid::new_v4().as_u64_pair();
    uuid::Builder::from_random_bytes((u128::from(high) << 64).to_be_bytes()).into_uuid()""")),
    ],
    ("document_identifiers", "a_new_identifier_is_valid_in_every_kind_of_document_that_has_one"): [
        (9, "identifiers are lowercase", IDENTITY, swap("new_v4().to_string()", "new_v4().to_string().to_uppercase()")),
    ],
    ("structural_validation", "all_five_trusted_kinds_pass_and_round_trip_without_other_phase_claims"): [
        (10, "valid document passes", STRUCTURAL, swap("            StructuralOutcome::Pass\n        };", "            StructuralOutcome::Warn\n        };")),
    ],
    ("structural_validation", "required_errors_have_child_paths_context_and_no_private_input_values"): [
        (10, "missing field fails", STRUCTURAL, swap("!result.errors.is_empty() {\n            StructuralOutcome::Fail", "!result.errors.is_empty() {\n            StructuralOutcome::Warn")),
        (10, "missing field is located", STRUCTURAL, swap('push(property_path(&path, key), "Required field is missing");', 'push(path.clone(), "Required field is missing");')),
    ],
    ("structural_validation", "malformed_json_reports_bounded_approximate_offsets_and_scalars_fail_structurally"): [
        (10, "non-JSON is unparseable", STRUCTURAL, swap("ErrorCategory::Unparseable,", "ErrorCategory::Structural,")),
        (10, "byte offset is given", STRUCTURAL, swap("Some((start + line_start + error.column().saturating_sub(1)).min(bytes.len()));", "Some(0);")),
    ],
    ("conformance", "round-trip/extension-field-preservation/evidence-record"): [
        (10, "round trip keeps the outcome", EVIDENCE, swap("    pub claim: String,", "    #[serde(skip_serializing)]\n    pub claim: String,")),
    ],
    ("source_document_models", "typed_models_keep_every_member_that_the_schemas_accept"): [
        (10, "contract keeps $schema", CONTRACT, swap(SCHEMA_FIELD, '#[serde(rename = "$schema", skip_serializing)]')),
        (10, "evidence keeps $schema", EVIDENCE, swap(SCHEMA_FIELD, '#[serde(rename = "$schema", skip_serializing)]')),
        *((12, f"{model} keeps extensions", CONTRACT, forget_extensions(model))
          for model in ("UnresolvedAssumption", "SideEffect", "ResourceDependency", "BehavioralNote")),
    ],
    ("nested_duplicate_fields", "a_repeated_member_is_reported_where_it_stands_in_the_whole_document"): [
        (10, "repeated member has its position", STRUCTURAL, swap("Some((start + line_start", "Some((line_start")),
        (10, "repeated member of a side effect fails", STRUCTURAL, swap('        ("side_effects", Array(&[])),\n', "")),
        (10, "repeated member of approval evidence fails", STRUCTURAL, swap('                ("approval_evidence", Object(ARTIFACT)),\n', "")),
    ],
    ("structural_validation", "no_document_can_hide_json_in_a_member_that_serde_json_replaces"): [
        (10, "a member that hides JSON fails", RESOURCES, swap("if name == REPLACED_BY_ITS_TEXT {", "if false {")),
        (10, "it fails behind another member too", RESOURCES, swap(
            "if name == REPLACED_BY_ITS_TEXT {", "if name == REPLACED_BY_ITS_TEXT && members.is_empty() {")),
        (10, "the error is at its name", RESOURCES, swap(
            "if name == REPLACED_BY_ITS_TEXT {", "if name == REPLACED_BY_ITS_TEXT && map.next_value::<Node>().is_ok() {")),
        (10, "a longer name is an ordinary one", RESOURCES, swap("if name == REPLACED_BY_ITS_TEXT {", "if String::as_str(&name).starts_with(REPLACED_BY_ITS_TEXT) {")),
        (10, "the case of its letters counts", RESOURCES, swap("if name == REPLACED_BY_ITS_TEXT {", "if String::as_str(&name).eq_ignore_ascii_case(REPLACED_BY_ITS_TEXT) {")),
    ],
    ("structural_validation", "build_metadata_does_not_create_a_new_schema_uri_or_change_reported_version"): [
        (10, "build version is representable", VERSION, swap("if !version.pre.is_empty() {", "if !version.pre.is_empty() || !version.build.is_empty() {")),
    ],
    ("structural_validation", "nothing_else_is_validated_once_the_instance_schema_is_unresolvable"): [
        (10, "no partial validation after an unresolvable $schema", STRUCTURAL, swap(
            '            return fail(\n                result,\n                ErrorCategory::UnresolvableReference,\n                "$schema",',
            '            result = fail(\n                result,\n                ErrorCategory::UnresolvableReference,\n                "$schema",')),
    ],
    ("structural_validation", "instance_schema_is_optional_but_must_equal_the_selected_admitted_uri"): [
        (10, "absent $schema passes", STRUCTURAL, swap('= parsed.get("$schema")\n', '= Some(parsed.get("$schema").unwrap_or(&Value::Null))\n')),
        (10, "mismatched $schema fails", STRUCTURAL, swap("&& uri.as_str() != Some(selected.schema_id.as_str())", "&& uri.as_str().is_none()")),
        (10, "document kind is never inferred", STRUCTURAL, swap(
            ".filter(|e| e.document_type == kind)",
            '.filter(|e| e.document_type == if parsed.get("claim").is_some() { DocumentKind::EvidenceRecord } else { kind })')),
    ],
    ("structural_validation", "missing_or_non_string_versions_never_guess_a_schema"): [
        (10, "missing version is never guessed", STRUCTURAL, swap("= result.format_version.clone() else {", '= result.format_version.clone().or(Some("1.0.0".to_owned())) else {')),
    ],
    ("fragment_references", "a_reference_that_leads_nowhere_is_rejected_by_name"): [
        (10, "$ref is read", RESOURCES, swap('"$ref" | "$dynamicRef"', '"$dynamicRef"')),
        (10, "$dynamicRef is read", RESOURCES, swap(' | "$dynamicRef" | ', " | ")),
        (10, "$recursiveRef is read", RESOURCES, swap('"$recursiveRef" | "$schema"', '"$schema"')),
        (10, "$schema is read", RESOURCES, swap('"$recursiveRef" | "$schema"', '"$recursiveRef"')),
        (10, "a field supplies no dialect", REFERENCES, swap('if keyword == "$schema" {', "if false {")),
        (10, "a field completes no dialect address", REFERENCES, swap(
            '(elsewhere(address, fragment), "")', '(elsewhere(address, fragment) || !address.contains(\':\') && found.resolves(reference, resource, elsewhere), "")')),
        (10, "the target in a field is a schema", RESOURCES, swap("schema.is_some_and(|schema| self.schemas.contains(&ptr::from_ref(schema)))", "schema.is_some()")),
        (10, "the target in a dialect is a schema", RESOURCES, swap("            None => false,\n", "            None => true,\n")),
        (10, "a list in a dialect is no schema", REFERENCES, swap("        !place.starts_with('/') ||", "        true ||")),
        (10, "a place in a dialect has a list index", RESOURCES, swap("steps.next().and_then(index).is_some(),", "steps.next().is_some(),")),
        (10, "a catalog address has one spelling", RESOURCES, swap(
            "let (bytes, parsed) = self.schemas.get(address)?;",
            "let (_, (bytes, parsed)) = self.schemas.iter().find(|(known, _)| identity(known) == identity(address))?;")),
        (10, "a dialect address has one spelling", ADDRESSES, swap(
            "fn is_dialect(address: &str) -> bool {\n", "fn is_dialect(address: &str) -> bool {\n    let address = &address.to_ascii_lowercase();\n")),
        (10, "a dialect address names its version", ADDRESSES, swap('path != "schema" && ', "")),
        (10, "an absolute reference stays as written", ADDRESSES, swap(
            "return Some(reference.to_owned());", 'return Some(format!("{scheme}{authority}{}{query}", remove_dot_segments(path)?));')),
        (10, "a reference is spelled like the address", RESOURCES, swap("self.resources[*target].0 == address && ", "")),
    ],
    ("fragment_references", "a_reference_is_found_wherever_json_schema_puts_a_schema"): [
        (10, "named schemas are searched", RESOURCES, swap('"$defs" | "dependentSchemas"', '"dependentSchemas"')),
        (10, "listed schemas are searched", RESOURCES, swap('        "prefixItems" => (Holds::Listed, "draft/2020-12"),\n', "")),
        (10, "a list of items is searched", RESOURCES, swap('"items" => (Holds::OneOrListed,', '"items" => (Holds::One,')),
        (10, "a single schema is searched", RESOURCES, swap('"contentSchema" | "unevaluatedItems"', '"unevaluatedItems"')),
    ],
    ("fragment_references", "a_reference_that_leads_to_a_known_schema_is_accepted"): [
        (10, "catalog schemas are known", REFERENCES, swap("return found.has(0, fragment);", "return false && found.has(0, fragment);")),
        (10, "dialects are known", REFERENCES, swap("&mut self.compiled).is_err() {", "&mut self.compiled).is_ok() {")),
        (10, "a place in a dialect is decoded", REFERENCES, swap("!is_marked(&place)", "!is_marked(fragment)")),
        (10, "a place in a field is decoded", RESOURCES, swap(FOUND, "        let place = fragment.to_owned();\n" + FOUND)),
        (10, "hexadecimal digits have two cases", ADDRESSES, swap(
            ".and_then(|digit| char::from(*digit).to_digit(16))",
            ".filter(|digit| !digit.is_ascii_lowercase())\n                .and_then(|digit| char::from(*digit).to_digit(16))")),
        (10, "a field can use every form of an anchor", RESOURCES, swap(' || self.draft <= "draft-07" || !in_catalog', ' || self.draft <= "draft-07"')),
        (10, "an address counts from its base", RESOURCES, swap("None => elsewhere(&address, fragment),", "None => elsewhere(uri, fragment),")),
    ],
    ("fragment_references", "a_field_cannot_take_an_address_that_every_schema_can_see"): [
        (10, "no field takes a catalog address", RESOURCES, swap("= schemas.keys().map(", "= schemas.keys().take(0).map(")),
        (10, "no field takes a dialect address", RESOURCES, swap("taken.extend(dialect_addresses()", "taken.extend(dialect_addresses().take(0)")),
        (10, "nor another spelling of one", RESOURCES, swap("let identity = identity(&address);", "let identity = address.clone().into_bytes();")),
    ],
    ("fragment_references", "two_schemas_of_a_field_share_no_name"): [
        (10, "two schemas share no address", RESOURCES, swap("let owner = if self.addresses.contains_key(&identity) {", "let owner = if false {")),
        (10, "the case of a letter makes no other address", ADDRESSES, swap("percent_decode(address).to_ascii_lowercase()", "percent_decode(address)")),
        (10, "percent-encoding makes no other address", ADDRESSES, swap("percent_decode(address).to_ascii_lowercase()", "address.to_ascii_lowercase().into_bytes()")),
        (10, "an empty query makes no other address", ADDRESSES, swap("if matches!(bytes.as_slice(), [path @ .., b'?'] if !path.contains(&b'?')) {", "if false {")),
        (10, "a question mark in a query makes another address", ADDRESSES, swap("[path @ .., b'?'] if !path.contains(&b'?')", "[.., b'?']")),
        (10, "the case of a letter outside A to Z makes another address", ADDRESSES, swap(
            "percent_decode(address).to_ascii_lowercase()", "String::from_utf8_lossy(&percent_decode(address)).to_lowercase().into_bytes()")),
        (10, "an empty anchor is a name", RESOURCES, swap("if is_id && anchor.is_empty() {", "if anchor.is_empty() {")),
        (10, "an empty $id repeats the address around it", RESOURCES, swap("(!uri.is_empty() || anchor.is_empty())", "!uri.is_empty()")),
        (10, "two schemas share no anchor", RESOURCES, swap("if !ptr::eq(*other.get(), schema) =>", "if false && !ptr::eq(*other.get(), schema) =>")),
        (10, "an anchor in an $id is decoded", RESOURCES, swap("let decoded = is_id.then(", "let decoded = (is_id && false).then(")),
    ],
    ("fragment_references", "an_id_gives_an_absolute_address_in_normal_form"): [
        (10, "no base is made up", REFERENCES, swap('Found::new("", field,', 'Found::new("https://contract.invalid/", field,')),
        (10, "a base has a scheme of the web", ADDRESSES, swap('if !matches!(base_scheme, "http:" | "https:") {', "if base_scheme.is_empty() {")),
        (10, "a host alone makes no base", ADDRESSES, swap('if !matches!(base_scheme, "http:" | "https:") {', 'if matches!(base_authority, "" | "//") {')),
        (10, "nothing takes back a drive", ADDRESSES, swap("!kept.pop().unwrap_or_default().bytes().all(is_plain)", "kept.pop().is_some_and(|_| false)")),
        (10, "an embedded address has one spelling", RESOURCES, swap("filter(|normal| **normal != address)", "filter(|normal| false && **normal != address)")),
        (10, "an address is never read", ADDRESSES, swap("compiler.use_loader(Box::new(SchemeUrlLoader::new()));", "let _ = SchemeUrlLoader::new();")),
    ],
    ("fragment_references", "a_member_that_json_schema_does_not_read_as_a_reference_stays_opaque"): [
        (10, "plain data is not searched", RESOURCES, swap('"additionalProperties" | "not"', '"additionalProperties" | "default" | "not"')),
    ],
    ("fragment_references", "repeated_members_cannot_hide_a_reference"): [
        (10, "repeated member hides no reference", RESOURCES, swap(
            "members.entry(name).or_default().push(map.next_value()?);", "members.insert(name, vec![map.next_value()?]);")),
        (10, "every copy of a member is searched", RESOURCES, swap("            for value in values {\n", "            for value in values.last() {\n")),
        (10, "a repeated anchor is ambiguous", RESOURCES, swap(
            'in [id, "$id", "$anchor", "$dynamicAnchor", "$schema"]', 'in [id, "$id", "$schema"]')),
        (10, "a repeated $schema is ambiguous", RESOURCES, swap(
            'in [id, "$id", "$anchor", "$dynamicAnchor", "$schema"]', 'in [id, "$id", "$anchor", "$dynamicAnchor"]')),
        (10, "no target is below a repeated keyword", RESOURCES, swap("let kept = place.kept && values.len() == 1;", "let kept = place.kept || values.is_empty();")),
        (10, "no target is below a repeated name", RESOURCES, swap("kept && schemas.len() == 1", "kept")),
    ],
    ("fragment_references", "nothing_else_is_validated_once_a_reference_fails"): [
        (10, "no partial validation after a bad reference", STRUCTURAL, swap("            if result.outcome == StructuralOutcome::Fail {\n                return result;\n            }\n", "")),
    ],
    ("fragment_references", "the_catalog_in_use_decides_what_a_contract_may_refer_to"): [
        (10, "references use the catalog in use", REFERENCES, swap(
            "    let mut bundled =", '    let embedded = CatalogSnapshot::embedded().expect("it is sound");\n    let snapshot = &embedded;\n    let mut bundled =')),
        (10, "an index has one spelling", RESOURCES, swap("(index.to_string() == step).then_some(index)", "Some(index)")),
    ],
    ("fragment_references", "a_hostile_fragment_costs_neither_the_stack_nor_quadratic_memory"): [
        (10, "embedded addresses stay short", RESOURCES, swap("String::len)) > LONGEST_ADDRESS {", "String::len)) > usize::MAX - 1 {")),
        (10, "normal forms stay short", RESOURCES, swap("address.len().max(normal.as_ref().map_or(0, String::len))", "address.len()")),
        (10, "a long place cannot use up the stack", RESOURCES, swap("place.matches('/').count() <= DEEPEST_PLACE", "true")),
        (10, "a dialect is compiled once", REFERENCES, swap("compile(&reference, &mut self.compiled)", "compile(&reference, &mut Schemas::new())")),
        (10, "a catalog schema is walked once", REFERENCES, swap(
            "        let found = self.found.entry(", "        self.found.clear();\n        let found = self.found.entry(")),
    ],
    ("reference_cases", "the_validator_agrees_with_two_other_implementations"): [
        (10, "a wrong acceptance differs from them", RESOURCES, swap("schema.is_some_and(|schema| self.schemas.contains(&ptr::from_ref(schema)))", "schema.is_some()")),
        (10, "a wrong rejection differs from them", RESOURCES, swap("if place.is_empty() || place.starts_with('/') {", "if place.starts_with('/') {")),
        (10, "another spelling differs from them", RESOURCES, swap("let identity = identity(&address);", "let identity = address.clone().into_bytes();")),
    ],
    ("conformance", "integration/offline-resolution/unresolvable-ref-in-inputs"): [
        (10, "the fixture needs the reference check", STRUCTURAL, swap("(kind == DocumentKind::BehavioralContract).then_some", "false.then_some")),
        (10, "the fixture needs the URI in the message", REFERENCES, swap('"{reference:?} leads to', '"A reference leads to')),
    ],
    ("manifest_semantic", "a_contract_with_an_unresolvable_reference_fails_the_manifest_that_uses_it"): [
        (10, "contract references are checked", STRUCTURAL, swap("(kind == DocumentKind::BehavioralContract).then_some", "false.then_some")),
    ],
    ("version_compatibility", "prereleases_remain_representable_but_are_not_supported"): [
        (10, "prerelease stays unsupported", VERSION, swap("    if !version.pre.is_empty() {\n        return UnsupportedVersion;\n    }\n", "")),
    ],
    ("structural_validation", "newer_minor_projects_only_root_additions_and_warns_with_unambiguous_paths"): [
        (11, "newer MINOR warns", STRUCTURAL, swap("minor_newer {\n            StructuralOutcome::Warn", "minor_newer {\n            StructuralOutcome::Pass")),
        (11, "warning names the version", STRUCTURAL, swap("Newer MINOR {declared:?} checked", "Newer MINOR checked")),
    ],
    ("structural_validation", "every_root_keyword_that_constrains_a_field_keeps_it_for_the_base_check"): [
        (11, "newer MINOR checks if", STRUCTURAL, swap('["if", "then",', '["then",')),
        (11, "newer MINOR checks anyOf", STRUCTURAL, swap('["allOf", "anyOf", "oneOf"]', '["allOf", "oneOf"]')),
        (11, "newer MINOR checks oneOf", STRUCTURAL, swap('["allOf", "anyOf", "oneOf"]', '["allOf", "anyOf"]')),
        (11, "newer MINOR checks dependentSchemas", STRUCTURAL, swap("in children.values() {", "in children.values().take(0) {")),
        (11, "newer MINOR checks propertyNames", STRUCTURAL, swap('            "propertyNames",\n', "")),
        (11, "newer MINOR checks unevaluatedProperties", STRUCTURAL, swap('["additionalProperties", "unevaluatedProperties"]', '["additionalProperties"]')),
        (11, "newer MINOR checks required", STRUCTURAL, swap("in required.iter()", "in required.iter().take(0)")),
        (11, "newer MINOR never guesses a $dynamicRef", STRUCTURAL, swap('schema.get("$dynamicRef").is_some() || ', "")),
    ],
    ("structural_validation", "actual_production_dispatch_enforces_every_version_disposition"): [
        (11, "unsupported MAJOR has its category", STRUCTURAL, swap("ErrorCategory::UnsupportedMajorVersion,", "ErrorCategory::UnsupportedVersion,")),
        (11, "unsupported MAJOR names the version", STRUCTURAL, swap(
            MAJOR + '",\n                        shortened(&declared)', MAJOR + '",\n                        "a version"')),
        (11, "unsupported MAJOR names the category", STRUCTURAL, swap(MAJOR, "{:?}; see {COMPATIBILITY}")),
        (11, "unsupported MAJOR cites the policy", STRUCTURAL, swap(MAJOR, "unsupported-major-version {:?}")),
    ],
    ("extension_validation", "reserved_warnings_coexist_with_minor_warning_without_promoting_failures"): [
        (12, "failure does not hide the warning", STRUCTURAL, swap(
            "        result.warnings.extend(warnings);", "        if result.errors.is_empty() {\n            result.warnings.extend(warnings);\n        }")),
        (11, "no partial output after unsupported MAJOR", STRUCTURAL, swap(
            "            VersionCheckResult::UnsupportedMajor => {\n",
            "            VersionCheckResult::UnsupportedMajor => {\n"
            "                result.warnings = super::extensions::scan_extension_fields(&parsed).0;\n")),
    ],
    ("version_compatibility", "unsupported_major_and_missing_profiles_never_get_a_fallback"): [
        (11, "unsupported MAJOR never falls back", VERSION, swap("        return UnsupportedMajor;", "        return MinorNewer(0);")),
    ],
    ("extension_validation", "reserved_exact_case_and_family_variants_warn_verbatim_without_failing_structure"): [
        (12, "reserved match ignores case", RESERVED, swap("(?i-u)", "(?-u)")),
        (12, "reserved family is covered", RESERVED, swap("|cdc-[a-z0-9-]*)", ")")),
        (12, "reserved family may hold digits", RESERVED, swap("|cdc-[a-z0-9-]*)", "|cdc-[a-z-]*)")),
        (12, "warning keeps the verbatim name", RESERVED, swap("field_name_verbatim: key.clone(),", "field_name_verbatim: key.to_lowercase(),")),
        (12, "warning never fails structure", STRUCTURAL, swap("= if !result.errors.is_empty() {", "= if !result.errors.is_empty() || !result.warnings.is_empty() {")),
    ],
    ("extension_validation", "community_prefixes_and_nonreserved_neighbors_are_allowed_without_warnings"): [
        (12, "community prefix gives no warning", RESERVED, swap(r"\A(core|", r"\A(acme|core|")),
    ],
    ("extension_validation", "optional_payloads_cannot_override_core_fields_or_structural_failures"): [
        (12, "extension cannot override a core field", STRUCTURAL, swap(
            '        result.format_version = parsed\n            .get("format_version")\n',
            '        result.format_version = parsed\n            .get("acme:format_version")\n            .or(parsed.get("format_version"))\n')),
    ],
    ("extension_validation", "malformed_prefixes_fail_on_closed_open_and_minor_projection_roots"): [
        (12, "malformed prefix fails", RESERVED, swap("if !prefix_pattern.is_match(prefix) {", "if prefix.is_empty() {")),
        (12, "prefix error names the document", RESERVED, swap('.get("id")', '.get("absent")')),
        (12, "prefix error names the version", RESERVED, swap('.get("format_version")', '.get("absent")')),
    ],
    ("mandatory_extension_blockers", "registry_membership_payloads_and_ownership_claims_cannot_clear_blockers"): [
        (12, "payload cannot clear a blocker", MANDATORY, swap(BLOCKERS, PAYLOAD_CLEARS)),
    ],
    ("semantic_validation", "unknown_mandatory_extensions_block_all_five_kinds_with_or_without_payloads"): [
        (12, "mandatory extension blocks the document", SEMANTIC, swap("errors.extend(check_mandatory_extensions(&value));", "let _ = &value;")),
        (12, "mandatory extension blocks a newer MINOR", SEMANTIC, swap(
            "            errors.extend(check_mandatory_extensions(&value));",
            "            if structural.outcome != StructuralOutcome::Warn {\n"
            "                errors.extend(check_mandatory_extensions(&value));\n            }")),
    ],
    ("manifest_types", "fidelity_is_closed_and_lowercase"): [
        (15, "fidelity labels are lowercase", MANIFEST, swap('#[serde(rename_all = "lowercase")]\npub enum ManifestFidelity {', "pub enum ManifestFidelity {")),
    ],
    ("manifest_types", "every_unconditional_core_section_is_required"): [
        (15, "missing section fails", MANIFEST, swap("    pub contracts: HashMap<String, ContractRef>,", "    #[serde(default)]\n    pub contracts: HashMap<String, ContractRef>,")),
    ],
    # TOML 1.0 (NFR-1.2) and the limit on levels. Both belong to task 16, whose other
    # criteria are not planted here.
    ("manifest_validation", "toml_1_1_syntax_is_unparseable_where_it_starts"): [
        (16, "no line end in an inline table", MANIFEST_VALIDATOR, swap(r"b'#' | b'\r' | b'\n' =>", "b'#' =>")),
        (16, "no comment in an inline table", MANIFEST_VALIDATOR, swap(r"b'#' | b'\r' | b'\n' =>", r"b'\r' | b'\n' =>")),
        (16, "no comma at the end of an inline table", MANIFEST_VALIDATOR, swap("(table && text", "(!table && text")),
        (16, "no escape for ESC", MANIFEST_VALIDATOR, swap(r'[r"\e", r"\x"]', r'[r"\x"]')),
        (16, "no escape by byte", MANIFEST_VALIDATOR, swap(r'[r"\e", r"\x"]', r'[r"\e"]')),
        (16, "no time without seconds", MANIFEST_VALIDATOR, swap("token.len() == 5", "token.len() == 4")),
        (16, "a string may end in quotes", MANIFEST_VALIDATOR, swap('*?"""+|', '*?"""|')),
        (16, "a literal string may end in quotes", MANIFEST_VALIDATOR, swap(".*?'''+|", ".*?'''|")),
        (16, "the offset is that of the syntax", MANIFEST_VALIDATOR, swap("start + escape.start()", "start")),
    ],
    ("manifest_validation", "toml_1_0_syntax_that_resembles_toml_1_1_passes"): [
        (16, "arrays may hold line ends anywhere", MANIFEST_VALIDATOR, swap("open.last() == Some(&b'{')", "open.contains(&b'{')")),
        (16, "arrays may end in a comma", MANIFEST_VALIDATOR, swap("(table && text", "((table || true) && text")),
        (16, "an escaped backslash starts no escape", MANIFEST_VALIDATOR, swap(r'r"(?s)\\."', r'r"\\[ex]"')),
        (16, "a time offset has no seconds", MANIFEST_VALIDATOR, swap("[+-]?[0-9]{2}:", "[0-9]{2}:")),
        (16, "comments are not syntax", MANIFEST_VALIDATOR, swap(r"|#[^\n]*|", "|#|")),
    ],
    ("manifest_validation", "random_toml_gets_the_verdict_of_an_independent_toml_1_0_reader"): [
        (16, "TOML 1.1 is refused", MANIFEST_VALIDATOR, swap("= toml_1_1_syntax(text)", "= toml_1_1_syntax(text).filter(|_| false)")),
    ],
    ("manifest_validation", "values_more_than_128_levels_deep_are_unparseable"): [
        (16, "129 levels are too many", MANIFEST_VALIDATOR, swap("depth == 129", "depth == 130")),
        (16, "128 levels are not too many", MANIFEST_VALIDATOR, swap("depth == 129", "depth == 128")),
        (16, "arrays count as levels", MANIFEST_VALIDATOR, swap("DeValue::Array(array) => array.into_iter().collect(),\n", "")),
        (16, "the offset is that of the first deep value", MANIFEST_VALIDATOR, swap("value.span().start).min()", "value.span().start).max()")),
    ],
    ("manifest_validation", "every_operation_lists_its_assumptions_and_limitations_even_if_there_are_none"): [
        (16, "missing assumptions fail", MANIFEST_VALIDATOR, swap("if list.is_none() {", 'if list.is_none() && field != "assumptions" {')),
        (16, "missing limitations fail", MANIFEST_VALIDATOR, swap("if list.is_none() {", 'if list.is_none() && field != "limitations" {')),
        (16, "an empty list passes", MANIFEST_VALIDATOR, swap("if list.is_none() {", "if list.as_ref().is_none_or(Vec::is_empty) {")),
        (16, "an unsupported operation needs both lists", MANIFEST_VALIDATOR, swap(
            "if list.is_none() {", "if list.is_none() && operation.behavioral_fidelity != ManifestFidelity::Unsupported {")),
        (16, "every operation needs both lists", MANIFEST_VALIDATOR, swap("if list.is_none() {", "if list.is_none() && index > 0 {")),
        (16, "every missing list is reported", MANIFEST_VALIDATOR, swap("if list.is_none() {", "if list.is_none() && index < 2 {")),
    ],
    ("manifest_validation", "every_empty_field_of_pack_source_and_target_is_reported"): [
        (16, "an empty pack.name fails", MANIFEST_VALIDATOR, swap('            ("pack.name", &manifest.pack.name),\n', "")),
        (16, "an empty pack.description fails", MANIFEST_VALIDATOR, swap('            ("pack.description", &manifest.pack.description),\n', "")),
        (16, "an empty source.cloud fails", MANIFEST_VALIDATOR, swap('            ("source.cloud", &manifest.source.cloud),\n', "")),
        (16, "an empty source.service fails", MANIFEST_VALIDATOR, swap('            ("source.service", &manifest.source.service),\n', "")),
        (16, "an empty source.language fails", MANIFEST_VALIDATOR, swap('            ("source.language", &manifest.source.language),\n', "")),
        (16, "an empty target.cloud fails", MANIFEST_VALIDATOR, swap('            ("target.cloud", &manifest.target.cloud),\n', "")),
        (16, "an empty target.service fails", MANIFEST_VALIDATOR, swap('            ("target.service", &manifest.target.service),\n', "")),
        (16, "a space is not empty", MANIFEST_VALIDATOR, swap("if value.is_empty() {\n                report(\n                    path,", "if value.trim().is_empty() {\n                report(\n                    path,")),
    ],
    ("manifest_validation", "every_toolchain_dependency_needs_a_name_whatever_the_operations_are"): [
        (16, "a nameless tool fails", MANIFEST_VALIDATOR, swap("if dependency.name.is_empty() {", "if false {")),
        (16, "every nameless tool is reported", MANIFEST_VALIDATOR, swap("if dependency.name.is_empty() {", "if dependency.name.is_empty() && index < 3 {")),
        (16, "the first tool needs a name too", MANIFEST_VALIDATOR, swap("if dependency.name.is_empty() {", "if dependency.name.is_empty() && index > 0 {")),
        (16, "a space is a name", MANIFEST_VALIDATOR, swap("if dependency.name.is_empty() {", "if dependency.name.trim().is_empty() {")),
    ],
    ("manifest_validation", "the_minimum_catalog_version_is_not_above_the_maximum"): [
        (16, "a minimum above the maximum fails", MANIFEST_VALIDATOR, swap("min.cmp_precedence(&max).is_gt()", "min.cmp_precedence(&max).is_gt() && false")),
        (16, "equal versions pass", MANIFEST_VALIDATOR, swap("min.cmp_precedence(&max).is_gt()", "min.cmp_precedence(&max).is_ge()")),
        (16, "build metadata does not count", MANIFEST_VALIDATOR, swap("min.cmp_precedence(&max).is_gt()", "min > max")),
        (16, "versions are not compared as text", MANIFEST_VALIDATOR, swap("min.cmp_precedence(&max).is_gt()", "min.to_string() > max.to_string()")),
        (16, "the patch number counts", MANIFEST_VALIDATOR, swap("min.cmp_precedence(&max).is_gt()", "min.cmp_precedence(&max).is_gt() && (min.major, min.minor, max.pre.is_empty()) != (max.major, max.minor, min.pre.is_empty())")),
        (16, "prereleases are not compared as text", MANIFEST_VALIDATOR, swap("min.cmp_precedence(&max).is_gt()", "(min.major, min.minor, min.patch, min.pre.is_empty(), min.pre.as_str()) > (max.major, max.minor, max.patch, max.pre.is_empty(), max.pre.as_str())")),
    ],
    ("manifest_validation", "every_empty_operation_id_is_reported_where_it_stands"): [
        (16, "an empty operation id fails", MANIFEST_VALIDATOR, swap("if operation.id.is_empty() {", "if false {")),
        (16, "an unsupported operation needs an id too", MANIFEST_VALIDATOR, swap(
            "if operation.id.is_empty() {", "if operation.id.is_empty() && operation.behavioral_fidelity != ManifestFidelity::Unsupported {")),
        (16, "every empty operation id is reported", MANIFEST_VALIDATOR, swap(
            "if operation.id.is_empty() {", "if operation.id.is_empty() && !operation_ids.contains(&operation.id) {")),
    ],
    ("manifest_validation", "every_repeated_operation_id_is_reported_where_it_stands"): [
        (16, "a repeated operation id fails", MANIFEST_VALIDATOR, swap("if !operation_ids.insert(&operation.id) {", "if !operation_ids.insert(&operation.id) && false {")),
        (16, "equal entries repeat an id too", MANIFEST_VALIDATOR, swap(
            "if !operation_ids.insert(&operation.id) {",
            "if !operation_ids.insert(&operation.id) && !manifest.operations[..index].contains(operation) {")),
        (16, "operation ids differ in case", MANIFEST_VALIDATOR, swap("operation_ids.insert(&operation.id)", "operation_ids.insert(operation.id.to_lowercase())")),
        (16, "the repetition is reported where it stands", MANIFEST_VALIDATOR, swap(
            'operations[{index}].id"),\n                    ErrorCategory::Semantic,\n                    "Operation identifier must be unique"',
            'operations[{}].id", index - 1),\n                    ErrorCategory::Semantic,\n                    "Operation identifier must be unique"')),
    ],
    ("manifest_semantic", "a_repeated_or_empty_operation_id_fails_before_the_store_is_asked"): [
        (16, "a repeated operation id fails locally", MANIFEST_VALIDATOR, swap("if local.outcome == ManifestOutcome::Fail {", "if false {")),
    ],
    ("validation_cost", "an_error_holds_a_short_identifier_and_the_result_the_whole_one"): [
        (10, "long identifiers are shortened", SHORTENED, swap("if value.len() <= LONGEST {", "if true {")),
        (10, "128 bytes stay exact", SHORTENED, swap("if value.len() <= LONGEST {", "if value.len() < LONGEST {")),
        (10, "129 bytes are shortened", SHORTENED, swap("if value.len() <= LONGEST {", "if value.len() <= LONGEST + 1 {")),
        (10, "the full length is given", SHORTENED, swap("start}… [{} bytes]\", value.len()", "start}… [{} bytes]\", start.len()")),
    ],
    ("validation_cost", "a_long_unsupported_version_is_quoted_in_short_also_in_gaps"): [
        (10, "an unsupported MAJOR is quoted in short", STRUCTURAL, swap(
            '"unsupported-major-version {:?}; see {COMPATIBILITY}",\n                        shortened(&declared)',
            '"unsupported-major-version {:?}; see {COMPATIBILITY}",\n                        declared')),
        (10, "an unsupported version is quoted in short", STRUCTURAL, swap(
            '"unsupported-version {:?}; see {COMPATIBILITY}",\n                        shortened(&declared)',
            '"unsupported-version {:?}; see {COMPATIBILITY}",\n                        declared')),
    ],
    ("validation_cost", "a_field_path_is_never_shortened"): [
        (17, "field paths stay whole", MAPPING, swap("field_path: Some(path),", "field_path: Some(shortened(&path).into_owned()),")),
    ],
    ("validation_cost", "a_shortened_identifier_never_splits_a_character"): [
        (10, "no character is split", SHORTENED, swap("value.floor_char_boundary(KEPT)", "KEPT")),
    ],
    ("validation_cost", "a_long_pack_identifier_is_short_in_errors_and_whole_in_the_semantic_result"): [
        (10, "a long pack.id is shortened", MANIFEST_VALIDATOR, swap("Some(shortened(&manifest.pack.id).into_owned())", "Some(manifest.pack.id.clone())")),
        (17, "a long pack.id is shortened in fidelity errors", MAPPING, swap("Some(shortened(&manifest.pack.id).into_owned())", "Some(manifest.pack.id.clone())")),
    ],
    ("validation_cost", "descriptions_quote_long_identifiers_in_short"): [
        (13, "a description quotes evidence in short", SEMANTIC, swap("                    shortened(id)\n", "                    id\n")),
        (14, "a gap quotes evidence in short", COMPLETENESS, swap("let name = shortened(id);", "let name = id;")),
        (17, "a description quotes an obligation in short", MAPPING, swap("shortened(&operation.id), shortened(obligation)", "shortened(&operation.id), obligation")),
        (17, "a shortened obligation keeps its place", MAPPING, swap('format!(" (obligations[{place}])")', "{ let _ = place; String::new() }")),
    ],
    ("validation_cost", "each_operation_is_compared_on_its_own_with_a_contract_that_is_read_once"): [
        (17, "a contract is read once", LOOKUPS, swap("if !self.contracts.contains_key(&question) {", "if true {")),
        (17, "every operation is compared", MAPPING, swap(
            "for (index, operation) in manifest.operations.iter().enumerate() {", "for (index, operation) in manifest.operations.iter().enumerate().take(1) {")),
    ],
    ("validation_cost", "errors_inside_shared_evidence_appear_once_and_still_fail_every_contract"): [
        (13, "located errors appear once", LOOKUPS, swap("mem::replace(errors, every_time)", "{ let _: Vec<ValidatorError> = every_time; let _ = mem::size_of::<u8>(); errors.clone() }")),
        (13, "a known failure still fails", SEMANTIC, swap("if failed { Err(errors) }", "if failed && !errors.is_empty() { Err(errors) }")),
    ],
    ("validation_cost", "a_missing_document_is_asked_for_once_and_reported_at_every_reference"): [
        (13, "an error without a place is repeated", LOOKUPS, swap("error.field_path.is_none()", "error.field_path.is_none() && false")),
    ],
    ("validation_cost", "another_version_and_another_kind_are_other_questions"): [
        (13, "a version is part of the question", LOOKUPS, swap("(id.to_owned(), version.to_owned())", '(id.to_owned(), if true { String::new() } else { version.to_owned() })')),
    ],
    ("validation_cost", "completeness_asks_once_and_reports_every_gap_of_every_obligation"): [
        (14, "evidence is asked for once", COMPLETENESS, swap(".entry(reference)", ".entry((reference, id))")),
        (14, "every obligation gets its gaps", COMPLETENESS, swap("for text in texts {", "for text in texts.drain(..) {")),
    ],
}


def dump(value):
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


@contextmanager
def planted(path, defect):
    """Apply one defect (None deletes the file), then restore the exact text."""
    original = path.read_text(encoding="utf-8")
    try:
        if defect is None:
            path.unlink()
        else:
            if path.suffix == ".json":
                document = json.loads(original)
                defect(document)
                changed = dump(document)
            else:
                changed = defect(original)
            assert changed != original, path
            path.write_text(changed, encoding="utf-8")
        yield
    finally:
        path.write_text(original, encoding="utf-8")


def environment(copy):
    """Every copy needs its own build, whatever Cargo's settings say about shared directories."""
    own = str(copy / CRATE / "target")
    return {
        **os.environ, "CARGO_INCREMENTAL": "1", "CARGO_PROFILE_DEV_DEBUG": "0",
        "CARGO_TARGET_DIR": own, "CARGO_BUILD_BUILD_DIR": own,
    }


def copy_sources(source, target):
    """Copy the files that git tracks. Private ones, such as .env, stay behind."""
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=source, check=True, text=True, capture_output=True)
    names = [name for name in filter(None, listed.stdout.split("\0")) if not name.startswith(".workflow/")]

    def refuse_links_out_of(folder):
        """An edit would be written through such a link, to another copy too."""
        for name in names:
            if not (folder / name).resolve().is_relative_to(folder.resolve()):
                sys.exit(f"{name}: a link leads out of the repository")

    refuse_links_out_of(source)
    for name in names:
        if os.path.lexists(source / name):
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / name, target / name, follow_symlinks=False)
    refuse_links_out_of(target)


def run(copy, target, test="", binary=None):
    """Return ({test name: "ok" or "FAILED"}, output) for one test target."""
    command = [binary] if binary else [*CARGO, "test", "--offline", "--locked"]
    if not binary:
        command += {"doc": ["--doc"], "lib": ["--lib"]}.get(target, ["--test", target])
    if target == "conformance" and test:
        command += ["--", test]  # its runner takes a fixture path and prints no test lines
    done = subprocess.run(
        command, cwd=copy / CRATE, env=environment(copy), timeout=600, text=True, errors="replace", capture_output=True,
    )
    output = done.stdout + done.stderr  # as one stream, the two could split each other's lines
    if target == "conformance":
        started = "Running tests/conformance.rs" in output
        return ({test: "FAILED" if done.returncode else "ok"} if started else {}), output
    results = dict(re.findall(r"^test (.+?) \.\.\. (ok|FAILED)$", output, re.M))
    # This ends the whole process, so the test itself reports nothing.
    overflowed = re.findall(r"^thread '(.+?)' .*has overflowed its stack$", output, re.M)
    return {**results, **dict.fromkeys(overflowed, "FAILED")}, output


def judge(copy, case, binary):
    target, test, task, criterion, file, defect = case
    with planted(copy / file, defect):
        results, output = run(copy, target, test, binary)
    output = output.replace(f"{copy}/", "")
    states = [state for name, state in results.items() if test in name]
    if test.endswith(".rs"):  # a file with no test of its own notices a defect by not compiling
        broken = re.search(rf"^ +--> \S*\b{re.escape(test)}:\d", output, re.M)
        states = ["ok"] if results else ["FAILED"] if broken else []
    row = {"task": task, "criterion": criterion, "file": file, "target": target, "test": test}
    if not states:
        return {**row, "status": "invalid", "detail": output[-1500:]}
    if "ok" in states:
        return {**row, "status": "survived"}
    name = re.escape(test)
    found = re.search(rf"{name}'[^\n]* (?:panicked at (.+\n.*)|has (overflowed its stack))|{name}: (.+)|(Test compiled successfully.*)|^(error\[.+)", output, re.M)
    reason = " ".join(next(filter(None, found.groups())).split())[:300] if found else ""
    return {**row, "status": "killed", "reason": reason}


def evaluate(cases, copies):
    copy = copies.get()
    try:
        target, binary = cases[0][0], None
        results, output = run(copy, target)
        assert results and "FAILED" not in results.values(), f"{target} must pass unmodified:\n{output[-3000:]}"
        if target in READS_CATALOG and all(case[4].startswith("catalog/") for case in cases):
            binary = copy / CRATE / re.search(r"Running \S+ \((.+?)\)", output)[1]
        return [judge(copy, case, binary) for case in cases]
    finally:
        copies.put(copy)


def keywords(node, path=(), names=False):
    """Yield the path of every keyword and list entry in a schema, descriptions aside."""
    for key, value in node.items():
        here = (*path, key)
        if names or key != "description":
            yield here
        if isinstance(value, dict):
            yield from keywords(value, here, not names and key in {"properties", "patternProperties", "$defs"})
        elif isinstance(value, list):
            for index, item in enumerate(value):
                yield (*here, index)
                if isinstance(item, dict):
                    yield from keywords(item, (*here, index))


def implied(schema, path):
    """Whether a neighbouring rule already enforces this one, so no test can notice its loss."""
    path = path[:-1] if isinstance(path[-1], int) else path
    *parents, key = path
    node = at(schema, parents)
    return bool(
        # A closed list has only strings; `not` rejects everything its inner rule ignores.
        (key == "type" and node.keys() & {"enum", "not", "oneOf"})
        # Rust's `$` never matches before a newline, so an anchored pattern covers the
        # whitespace guard beside it. The UUID pattern is stricter than the format.
        or (key == "not" and "pattern" in node)
        or (key == "format" and node[key] == "uuid" and "pattern" in node)
        # These test for a field that the object itself already requires.
        or (key == "required" and parents[-1:] in (["contains"], ["if"]))
    )


def subschemas(node, path=()):
    """Yield (path, schema) for every declaration. Conditions (if, contains, not) declare nothing."""
    yield path, node
    for key, value in node.items():
        if key in {"properties", "patternProperties", "$defs"}:
            children = value.items()
        elif key in {"allOf", "anyOf", "oneOf"}:
            children = enumerate(value)
        elif key in {"items", "then", "else"}:
            yield from subschemas(value, (*path, key))
            continue
        else:
            continue
        for name, child in children:
            yield from subschemas(child, (*path, key, name))


def variants(pattern):
    """Return the pattern made too generous or too strict in every way that fits it."""
    edits = [
        ("[89ab]", "[0-9a-f]"), ("[89ab]", "[89a]"), ("-4[", "-[0-9a-f]["),  # UUID variant and version
        ("0-9a-f", "0-9a-fA-F"), ("0-9a-f", "0-9a-e"),  # hexadecimal digits
        ("0|[1-9][0-9]*", "[0-9]+"), ("(?:-", "(?:_"), ("(?:\\+", "(?:_"),  # leading zeros, pre-release, build
        ("^[A-Za-z]", "^[A-Za-z0-9]"), ("^[a-zA-Z]", "^[a-zA-Z0-9]"),  # a prefix starts with a letter
        ("A-Za-z", "a-z"), ("a-zA-Z", "a-z"), ("a-zA-Z0-9", "a-zA-Z"), ("A-Za-z0-9", "A-Za-z"),
        ("0-9-]", "0-9]"), ("0-9\\-]", "0-9]"), ("]+$", "]*$"), ("]+:", "]*:"),
        ("Z$", "[Zz]$"), ("Z$", "(Z|\\+00:00)$"),
    ]
    return {pattern.replace(old, new) for old, new in edits if old in pattern}


def changes(schema):
    """Yield (description, edit) for every rule that can be made too generous or too strict."""
    for path, node in subschemas(schema):
        where = "/".join(map(str, path))
        fields, kind = node.get("properties", {}), node.get("type")
        if "enum" in node:
            yield f"{where}/enum gains a value", enlist("unlisted", *path, "enum")
        for key in sorted(node.keys() & {"minLength", "maxLength", "minItems"}):
            for bound in (node[key] - 1, node[key] + 1):
                yield f"{where}/{key} becomes {bound}", put(bound, *path, key)
        for name in fields.keys() - {*node.get("required", [])}:
            if kind == "object":
                yield f"{where} requires {name}", put([*node.get("required", []), name], *path, "required")
        limits = {}
        if kind == "array":
            limits = {"maxItems": 1, "uniqueItems": True}
        elif kind == "string" and not node.keys() & {"enum", "format", "pattern"}:
            limits = {"minLength": 2, "maxLength": 4000}
        for key, limit in limits.items():
            if key not in node:
                yield f"{where} gains {key}", put(limit, *path, key)
        if "pattern" in node:
            assert variants(node["pattern"]), f"no variant for {node['pattern']}"
            for pattern in sorted(variants(node["pattern"])):
                yield f"{where}/pattern becomes {pattern}", put(pattern, *path, "pattern")
        for key in node.get("patternProperties", {}):
            for pattern in sorted(variants(key)):
                yield f"{where}/patternProperties become {pattern}", rename(key, pattern, *path, "patternProperties")
            yield f"{where}/patternProperties bar null", put({"not": {"type": "null"}}, *path, "patternProperties", key)


def sweep(copy, edits):
    """Return the (file, label) of the edits that neither the schema's own tests nor catalog_schemas notice."""
    binaries = {}
    for target in {*SCHEMA_TESTS.values()}:
        built = subprocess.run(
            [*CARGO, "test", "--offline", "--locked", "--no-run", "--test", target],
            cwd=copy / CRATE, env=environment(copy), check=True, text=True, capture_output=True,
        )
        binaries[target] = copy / CRATE / re.search(r"Executable .+ \((.+?)\)", built.stderr)[1]
    missed = []
    for file, label, edit in edits:
        with planted(copy / file, edit):
            targets = dict.fromkeys((SCHEMA_TESTS[file], "catalog_schemas"))
            if not any("FAILED" in run(copy, target, binary=binaries[target])[0].values() for target in targets):
                missed.append((file, label))
    return missed


def main():
    work = Path(sys.argv[1]).resolve()
    assert not work.is_relative_to(ROOT), "WORK_DIR must lie outside the repository"
    work.mkdir(parents=True)
    first = work / "0"
    copy_sources(ROOT, first)
    cases = [(*key, *row) for key, rows in MUST_CATCH.items() for row in rows]
    # Reformat the JSON files as the edits do, so formatting alone kills nothing.
    for path in {first / case[4] for case in cases if case[4].endswith(".json")}:
        path.write_text(dump(json.loads(path.read_text(encoding="utf-8"))), encoding="utf-8")
    for case in cases:  # find a stale edit before any build
        with planted(first / case[4], case[5]):
            pass
    run(first, "phase_results")  # builds the dependencies once
    copies = queue.Queue()
    copies.put(first)
    for number in range(1, WORKERS):
        copy = work / str(number)
        shutil.copytree(first, copy, symlinks=True)
        # Without this, Cargo reuses the crate as built with the first copy's catalog.
        subprocess.run(["cargo", "clean", "--offline", "--locked", "-p", PACKAGE], cwd=copy / CRATE, env=environment(copy), check=True, capture_output=True)
        copies.put(copy)
    groups = []
    kind = lambda case: (case[0], case[4].startswith("catalog/"))  # one binary judges all catalog edits
    for each in dict.fromkeys(map(kind, cases)):
        rows = [case for case in cases if kind(case) == each]
        groups += [rows[start:start + 8] for start in range(0, len(rows), 8)]
    groups.sort(key=len, reverse=True)
    schemas = {file: json.loads((first / file).read_text(encoding="utf-8")) for file in SCHEMA_TESTS}
    deletions = [(file, path, drop(*path)) for file, schema in schemas.items() for path in keywords(schema)]
    changed = [(file, label, edit) for file, schema in schemas.items() for label, edit in changes(schema)]
    edits = deletions + changed
    with ThreadPoolExecutor(WORKERS) as pool:
        rows = [row for group in pool.map(lambda group: evaluate(group, copies), groups) for row in group]
        shares = [edits[start::WORKERS] for start in range(WORKERS)]
        missed = [each for share in pool.map(sweep, sorted(copies.queue), shares) for each in share]
    rows.sort(key=lambda row: row["task"])
    for row in rows:
        print(f"{row['status']:8} task {row['task']:>2}  {row['criterion']}  [{row['test']}]")
        if "detail" in row:
            print(row["detail"])
    summary = {status: sum(row["status"] == status for row in rows) for status in ("killed", "survived", "invalid")}
    print(json.dumps(summary))
    kept = [(file, path) for file, path in missed if isinstance(path, tuple)]
    gaps = [f"{file} {'/'.join(map(str, path))}" for file, path in kept if not implied(schemas[file], path)]
    loose = [f"{file} {label}" for file, label in missed if isinstance(label, str)]
    sweeping = {
        "deletions": {"made": len(deletions), "noticed": len(deletions) - len(kept), "implied": len(kept) - len(gaps), "gaps": gaps},
        "changes": {"made": len(changed), "noticed": len(changed) - len(loose), "gaps": loose},
    }
    gaps += loose
    print(json.dumps(sweeping, indent=2))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(dump({"summary": summary, "schema_edits": sweeping, "cases": rows}), encoding="utf-8")
    return 0 if summary["killed"] == len(rows) and not gaps else 1


if __name__ == "__main__":
    sys.exit(main())
