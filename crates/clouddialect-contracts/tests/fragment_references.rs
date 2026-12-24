//! Req 1.3 inside a contract's `inputs` and `outputs`: a reference that leads to no schema in the
//! field itself, in the catalog or in a built-in JSON Schema dialect rejects the contract by name.

use std::collections::BTreeMap;

use clouddialect_contracts::*;
use serde_json::{Value, json};

#[path = "support/documents.rs"]
mod documents;

const UNLISTED: &str = "https://unlisted.invalid/schema.json";
const EVIDENCE: &str = "https://schemas.clouddialect.io/evidence-record/1.0.0/schema.json";

/// A contract that fails on its references must be rejected before any document is looked up.
struct NeverAsked;

impl DocumentStore for NeverAsked {
    fn get(&self, _: &str, _: Option<&str>) -> Result<Option<StoredDocument>, ValidatorError> {
        panic!("no document may be looked up")
    }
}

fn embedded() -> Validator {
    Validator::new(CatalogSnapshot::embedded().unwrap())
}

/// Takes the fragment as text, because `Value` cannot hold a repeated member.
fn contract(field: &str, fragment: &str) -> String {
    let text = documents::minimal_documents()[0].1.to_string();
    let empty = format!("\"{field}\":{{}}");
    assert!(text.contains(&empty));
    text.replace(&empty, &format!("\"{field}\":{fragment}"))
}

fn structural(validator: &Validator, document: &str) -> StructuralResult {
    validator.validate_structural(DocumentKind::BehavioralContract, document.as_bytes())
}

fn assert_rejected(validator: &Validator, fragment: &str, path: &str, named: &str) {
    for field in ["inputs", "outputs"] {
        let document = contract(field, fragment);
        let result = structural(validator, &document);
        assert_eq!(result.outcome, StructuralOutcome::Fail, "{fragment}");
        assert!(result.warnings.is_empty(), "{fragment}");
        assert_eq!(result.errors.len(), 1, "{fragment}: {:?}", result.errors);
        let error = &result.errors[0];
        assert_eq!(error.category, ErrorCategory::UnresolvableReference);
        assert_eq!(error.field_path, Some(format!("{field}{path}")));
        assert!(error.description.contains(named), "{fragment}: {error:?}");
        assert_eq!(error.document_id, result.document_id);
        assert!(error.document_id.is_some());
        assert_eq!(error.format_version.as_deref(), Some("1.0.0"));
        let semantic = validator.validate_semantic(
            DocumentKind::BehavioralContract,
            document.as_bytes(),
            &NeverAsked,
        );
        assert_eq!(semantic.outcome, SemanticOutcome::Fail);
        assert_eq!(json!(semantic.errors), json!(result.errors));
    }
}

fn assert_accepted(validator: &Validator, fragment: &str) {
    for field in ["inputs", "outputs"] {
        let result = structural(validator, &contract(field, fragment));
        assert_eq!(
            result.outcome,
            StructuralOutcome::Pass,
            "{fragment}: {:?}",
            result.errors
        );
    }
}

#[test]
fn a_reference_that_leads_nowhere_is_rejected_by_name() {
    let validator = embedded();
    let file = "../../catalog/schemas/evidence-record/1.0/schema.json";
    assert!(std::path::Path::new(file).exists());
    let file_uri = format!("file://{}/{file}", env!("CARGO_MANIFEST_DIR"));
    let missing_in_catalog = format!("{EVIDENCE}#/properties/no-such-field");
    let named = |id: &str| json!({"$defs": {"a": {"$id": id}}});
    let with = |mut schema: Value, reference: &str| {
        schema["$ref"] = json!(reference);
        schema
    };
    for (fragment, path, reference) in [
        (json!({"$ref": UNLISTED}), ".$ref", UNLISTED),
        (json!({"$dynamicRef": UNLISTED}), ".$dynamicRef", UNLISTED),
        (
            json!({"$recursiveRef": UNLISTED}),
            ".$recursiveRef",
            UNLISTED,
        ),
        (json!({"$schema": UNLISTED}), ".$schema", UNLISTED),
        // Nothing is read from disk, not even a file that holds a valid schema.
        (json!({"$ref": file_uri}), ".$ref", file_uri.as_str()),
        (json!({"$ref": file}), ".$ref", file),
        (json!({"$schema": file_uri}), ".$schema", file_uri.as_str()),
        (json!({"$schema": file}), ".$schema", file),
        // What follows `#` must lead to a schema too.
        (
            json!({"$ref": "#/$defs/missing"}),
            ".$ref",
            "#/$defs/missing",
        ),
        (json!({"$ref": "#missing"}), ".$ref", "#missing"),
        (
            json!({"$ref": "#/allOf/1", "allOf": [{}]}),
            ".$ref",
            "#/allOf/1",
        ),
        (
            json!({"$ref": "#/allOf/00", "allOf": [{}]}),
            ".$ref",
            "#/allOf/00",
        ),
        (
            json!({"$ref": "#/allOf/+0", "allOf": [{}]}),
            ".$ref",
            "#/allOf/+0",
        ),
        (
            json!({"$ref": "#/$defs/a~b", "$defs": {"a~b": {}}}),
            ".$ref",
            "#/$defs/a~b",
        ),
        (
            json!({"$ref": "#/$defs/%FF", "$defs": {"\u{fffd}": {}}}),
            ".$ref",
            "#/$defs/%FF",
        ),
        (
            json!({"$ref": missing_in_catalog}),
            ".$ref",
            missing_in_catalog.as_str(),
        ),
        (
            json!({"$ref": format!("{EVIDENCE}#missing")}),
            ".$ref",
            "schema.json#missing",
        ),
        (
            json!({"$ref": EVIDENCE.replace("1.0.0", "1.0")}),
            ".$ref",
            "/1.0/schema.json",
        ),
        // JSON Schema vouches for no target where none of its keywords puts a schema.
        (
            json!({"$ref": "#/components/a", "components": {"a": {}}}),
            ".$ref",
            "#/components/a",
        ),
        (
            json!({"$ref": "#/properties", "properties": {}}),
            ".$ref",
            "#/properties",
        ),
        (
            json!({"$ref": "#/default", "default": {}}),
            ".$ref",
            "#/default",
        ),
        (
            json!({"$ref": "#/title", "title": "text"}),
            ".$ref",
            "#/title",
        ),
        (
            json!({"$ref": "#/dependencies/a", "dependencies": {"a": ["b"]}}),
            ".$ref",
            "#/dependencies/a",
        ),
        (
            json!({"$ref": "#a", "x-note": {"$anchor": "a"}}),
            ".$ref",
            "#a",
        ),
        (
            json!({"$ref": "a.json", "x-note": {"$id": "a.json"}}),
            ".$ref",
            "a.json",
        ),
        // The Draft 4 spelling of `$id` is not read.
        (
            json!({"$ref": "a.json", "definitions": {"a": {"id": "a.json"}}}),
            ".$ref",
            "a.json",
        ),
        // An anchor counts from the schema with the nearest `$id`.
        (
            json!({"$defs": {"a": {"$id": "https://example.com/a", "$ref": "#b"}, "b": {"$anchor": "b"}}}),
            ".$defs.a.$ref",
            "#b",
        ),
        (
            json!({"$ref": "#b", "$defs": {"a": {"$id": "https://example.com/a", "$anchor": "b"}}}),
            ".$ref",
            "#b",
        ),
        // A relative address counts from the nearest `$id`, and without one it stays relative.
        (
            with(named("https://example.com/a.json"), "a.json"),
            ".$ref",
            "a.json",
        ),
        (
            json!({"$id": "https://example.com/a/", "$ref": "b", "$defs": {"b": {"$id": "/b"}}}),
            ".$ref",
            "\"b\"",
        ),
        (json!({"$ref": "."}), ".$ref", "\".\""),
        (
            with(named("HTTPS://example.com/a"), "https://example.com/a"),
            ".$ref",
            "https://example.com/a",
        ),
        (with(named("a.json"), "/a.json"), ".$ref", "/a.json"),
        (with(named("a.json"), "../a.json"), ".$ref", "../a.json"),
        (with(named("/a.json"), "../a.json"), ".$ref", "../a.json"),
        (with(named("a.json"), "//a.json"), ".$ref", "//a.json"),
        (
            with(named("a.json"), "a.json#/$defs/b"),
            ".$ref",
            "a.json#/$defs/b",
        ),
        // Two schemas with one address or one anchor leave open which one is meant.
        (
            json!({"$ref": "a.json", "$defs": {"a": {"$id": "a.json"}, "b": {"$id": "a.json"}}}),
            ".$ref",
            "a.json",
        ),
        (
            json!({"$defs": {"a": {"$id": "a.json", "$ref": "#"}, "b": {"$id": "./a.json"}}}),
            ".$defs.a.$ref",
            "\"#\"",
        ),
        (
            json!({"$ref": "#a", "$defs": {"a": {"$anchor": "a"}, "b": {"$dynamicAnchor": "a"}}}),
            ".$ref",
            "\"#a\"",
        ),
        (
            json!({"$ref": "#a", "$defs": {"a": {"$id": "#a"}, "b": {"$id": "#a"}, "c": {"$id": "#a"}}}),
            ".$ref",
            "\"#a\"",
        ),
        // The validator must know a dialect already, so the document cannot supply it.
        (
            json!({"$schema": "https://example.com/own", "$defs": {"own": {"$id": "https://example.com/own"}}}),
            ".$schema",
            "https://example.com/own",
        ),
        (
            json!({"$schema": "https://json-schema.org/draft/next/schema"}),
            ".$schema",
            "/next/schema",
        ),
        (json!({"$ref": 5}), ".$ref", "$ref must be a string"),
        (
            json!({"$schema": null}),
            ".$schema",
            "$schema must be a string",
        ),
    ] {
        assert_rejected(&validator, &fragment.to_string(), path, reference);
    }
}

#[test]
fn a_reference_is_found_wherever_json_schema_puts_a_schema() {
    let validator = embedded();
    let bad = json!({"$ref": UNLISTED});
    for keyword in [
        "additionalItems",
        "additionalProperties",
        "contains",
        "contentSchema",
        "else",
        "if",
        "items",
        "not",
        "propertyNames",
        "then",
        "unevaluatedItems",
        "unevaluatedProperties",
    ] {
        let fragment = json!({keyword: bad}).to_string();
        assert_rejected(&validator, &fragment, &format!(".{keyword}.$ref"), UNLISTED);
    }
    for keyword in ["allOf", "anyOf", "items", "oneOf", "prefixItems"] {
        let fragment = json!({keyword: [true, bad]}).to_string();
        let path = format!(".{keyword}[1].$ref");
        assert_rejected(&validator, &fragment, &path, UNLISTED);
    }
    for keyword in [
        "$defs",
        "definitions",
        "dependencies",
        "dependentSchemas",
        "patternProperties",
        "properties",
    ] {
        let fragment = json!({keyword: {"a b": bad}}).to_string();
        let path = format!(".{keyword}[\"a b\"].$ref");
        assert_rejected(&validator, &fragment, &path, UNLISTED);
    }
}

#[test]
fn a_reference_that_leads_to_a_known_schema_is_accepted() {
    let validator = embedded();
    for fragment in [
        json!({"$ref": "#"}),
        json!({"$ref": ""}),
        json!({"$ref": "#/$defs/a", "$defs": {"a": {"$ref": "#/$defs/b"}, "b": {"$ref": "#/$defs/a"}}}),
        json!({"allOf": [{"$ref": "#/$defs/any"}, {"$ref": "#/allOf/0"}], "$defs": {"any": true}}),
        json!({
            "$defs": {"a/b": {}, "c~d": {}, "e f": {}, "g%h": {}, "100%": {}, "é": {}, "~1": {}},
            "allOf": [
                {"$ref": "#/$defs/a~1b"}, {"$ref": "#/$defs/c~0d"}, {"$ref": "#/$defs/e%20f"},
                {"$ref": "#/$defs/g%25h"}, {"$ref": "#/$defs/100%"}, {"$ref": "#/%24defs/%C3%A9"},
                {"$ref": "#/$defs/~01"},
            ],
        }),
        json!({"$ref": "#name", "$defs": {"a": {"$anchor": "name"}}}),
        json!({"$dynamicRef": "#name", "$defs": {"a": {"$dynamicAnchor": "name"}}}),
        json!({"$ref": "#name", "definitions": {"a": {"$id": "#name"}}}),
        json!({"$ref": "#/definitions/a", "definitions": {"a": {"$id": "#name"}}}),
        // One schema may use a name twice, and another resource may use it again.
        json!({"$ref": "#name", "$anchor": "name", "$dynamicAnchor": "name"}),
        json!({"$ref": "#name", "$anchor": "name", "$defs": {"a": {"$id": "a.json", "$anchor": "name"}}}),
        json!({"$recursiveRef": "#", "$recursiveAnchor": true}),
        json!({"$ref": EVIDENCE}),
        json!({"$ref": format!("{EVIDENCE}#/properties/claim")}),
        json!({"$id": EVIDENCE.replace("schema.json", "own.json"), "$ref": "schema.json#/properties/claim"}),
        json!({"$ref": "https://json-schema.org/draft/2020-12/schema"}),
        json!({"$ref": "https://json-schema.org/draft/2020-12/schema#meta"}),
        // Outside the field the engine decides. It takes every value that is a valid schema.
        json!({"$ref": format!("{EVIDENCE}#/patternProperties")}),
        json!({"$ref": "https://json-schema.org/draft/2020-12/meta/core#/$defs"}),
        json!({"$schema": EVIDENCE}),
        // Addresses inside the field, absolute and relative.
        json!({"$id": "https://example.com/a", "$ref": "https://example.com/a#/$defs/b", "$defs": {"b": {}}}),
        json!({"$ref": "./b.json#/properties/c", "$defs": {"b": {"$id": "b.json", "properties": {"c": {}}}}}),
        json!({"$ref": "#/$defs/b/items", "$defs": {"b": {"$id": "b.json", "items": {}}}}),
        json!({"$ref": "https://example.com/b#name", "$defs": {"b": {"$id": "https://example.com/b", "$anchor": "name"}}}),
        json!({"$id": "https://example.com/a/b/c", "$ref": "../d", "$defs": {"d": {"$id": "https://example.com/a/d"}}}),
        json!({"$id": "https://example.com/a/", "$ref": "b/c", "$defs": {"b": {"$id": "b/", "$ref": "c", "$defs": {"c": {"$id": "c"}}}}}),
        json!({"$ref": "#/$defs/b", "$defs": {"a": {"$id": "."}, "b": {}}}),
        json!({"$ref": "?a", "$defs": {"a": {"$id": "?a"}}}),
        // An `$id` that no keyword marks as part of a schema does not compete for the address.
        json!({"$ref": "a.json", "$defs": {"a": {"$id": "a.json"}}, "x-note": {"$id": "a.json"}}),
        // The bundling example from json-schema.org, which also mixes two dialects.
        json!({
            "$id": "https://example.com/schemas/customer",
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "properties": {
                "shipping_address": {"$ref": "/schemas/address"},
                "billing_address": {"$ref": "/schemas/address"},
            },
            "$defs": {
                "address": {
                    "$id": "https://example.com/schemas/address",
                    "$schema": "http://json-schema.org/draft-07/schema#",
                    "type": "object",
                    "properties": {"state": {"$ref": "#/definitions/state"}},
                    "definitions": {"state": {"enum": ["CA", "NY"]}},
                },
            },
        }),
    ] {
        assert_accepted(&validator, &fragment.to_string());
    }
    for dialect in [
        "http://json-schema.org/draft-04/schema#",
        "http://json-schema.org/draft-06/schema#",
        "http://json-schema.org/draft-07/schema#",
        "https://json-schema.org/draft/2019-09/schema",
        "https://json-schema.org/draft/2020-12/schema",
    ] {
        assert_accepted(&validator, &json!({"$schema": dialect}).to_string());
    }
}

#[test]
fn a_member_that_json_schema_does_not_read_as_a_reference_stays_opaque() {
    let validator = embedded();
    let data = json!({"$ref": UNLISTED, "$schema": UNLISTED});
    for fragment in [
        json!({"properties": {"$ref": {"type": "string"}, "$schema": {"type": "string"}}}),
        json!({"const": data}),
        json!({"enum": [data]}),
        json!({"default": data}),
        json!({"examples": [data]}),
        json!({"x-note": data, "acme:note": data}),
        json!({"title": "$ref", "required": ["$ref"], "dependentRequired": {"$ref": ["$schema"]}}),
        json!({"dependencies": {"$ref": ["$schema"]}}),
    ] {
        assert_accepted(&validator, &fragment.to_string());
    }
    // Only the two schema fields are read: extension payloads and configuration are plain data.
    let mut document = documents::minimal_documents()[0].1.clone();
    document["acme:schema"] = data.clone();
    document["resource_dependencies"] =
        json!([{"identity": "queue", "permissions": [], "configuration": data}]);
    let result = structural(&validator, &document.to_string());
    assert!(
        result
            .errors
            .iter()
            .all(|error| error.category != ErrorCategory::UnresolvableReference),
        "{:?}",
        result.errors
    );
    // Another kind has no such fields, so there a newer version may give them any meaning.
    for (kind, mut document) in documents::minimal_documents().into_iter().skip(1) {
        document["format_version"] = json!("1.1.0");
        document["inputs"] = data.clone();
        let result = validator.validate_structural(kind, document.to_string().as_bytes());
        assert_eq!(result.outcome, StructuralOutcome::Warn, "{kind:?}");
    }
}

#[test]
fn other_defects_in_a_fragment_neither_hide_a_reference_nor_fail_the_check() {
    let validator = embedded();
    // A valid pattern that Rust cannot run, and keywords that are wrong in any dialect.
    for other in [
        json!({"pattern": "^(?!s3://)"}),
        json!({"patternProperties": {"^(?!x-)": {}}}),
        json!({"type": 5, "minLength": "long"}),
        json!({"properties": [], "allOf": {}, "$anchor": 5, "$id": 5}),
        json!({"$defs": {"a": {"$id": "same"}, "b": {"$id": "same"}}}),
    ] {
        assert_accepted(&validator, &other.to_string());
        let mut hiding = other.clone();
        hiding["$ref"] = json!(UNLISTED);
        assert_rejected(&validator, &hiding.to_string(), ".$ref", UNLISTED);
    }
}

#[test]
fn repeated_members_cannot_hide_a_reference() {
    let validator = embedded();
    for (fragment, path, named) in [
        (
            format!(r##"{{"$ref":"{UNLISTED}","$ref":"#"}}"##),
            ".$ref",
            UNLISTED,
        ),
        (
            format!(r##"{{"$ref":"#","\u0024ref":"{UNLISTED}"}}"##),
            ".$ref",
            UNLISTED,
        ),
        (
            format!(r#"{{"$defs":{{"a":{{"$ref":"{UNLISTED}"}}}},"$defs":{{}}}}"#),
            ".$defs.a.$ref",
            UNLISTED,
        ),
        // Which of two equal names a pointer or an anchor means is undefined.
        (
            r##"{"$ref":"#/$defs/a","$defs":{"a":{}},"$defs":{"a":{}}}"##.to_owned(),
            ".$ref",
            "#/$defs/a",
        ),
        (
            r##"{"$ref":"#a","$anchor":"a","$anchor":"b"}"##.to_owned(),
            ".$ref",
            "#a",
        ),
        (
            r#"{"$id":"https://example.com/a","$id":"https://example.com/b"}"#.to_owned(),
            ".$id",
            "more than one $id",
        ),
    ] {
        assert_rejected(&validator, &fragment, path, named);
    }
    assert_accepted(
        &validator,
        r##"{"$ref":"#","$ref":"#","title":"a","title":"b"}"##,
    );
}

#[test]
fn nothing_else_is_validated_once_a_reference_fails() {
    let validator = embedded();
    let mut document = documents::minimal_documents()[0].1.clone();
    document["format_version"] = json!("1.1.0");
    document["future_field"] = json!(true);
    document["core:reserved"] = json!(true);
    document["obligations"] = json!("wrong type");
    let complete = structural(&validator, &document.to_string());
    assert!(!complete.errors.is_empty() && !complete.warnings.is_empty());

    document["inputs"] = json!({"$ref": UNLISTED});
    document["outputs"] = json!({"items": {"$ref": "#/$defs/missing"}});
    let result = structural(&validator, &document.to_string());
    assert_eq!(result.outcome, StructuralOutcome::Fail);
    assert!(result.warnings.is_empty());
    let paths: Vec<_> = result
        .errors
        .iter()
        .map(|error| (error.category, error.field_path.as_deref().unwrap()))
        .collect();
    assert_eq!(
        paths,
        [
            (ErrorCategory::UnresolvableReference, "inputs.$ref"),
            (ErrorCategory::UnresolvableReference, "outputs.items.$ref"),
        ]
    );
}

#[test]
fn a_fragment_of_the_wrong_type_is_left_to_the_contract_schema() {
    let validator = embedded();
    for wrong in ["true", "null", "5", "\"text\"", "[{\"$ref\":\"#missing\"}]"] {
        let result = structural(&validator, &contract("inputs", wrong));
        assert_eq!(result.outcome, StructuralOutcome::Fail);
        assert_eq!(result.errors.len(), 1, "{wrong}: {:?}", result.errors);
        assert_eq!(result.errors[0].category, ErrorCategory::Structural);
        assert_eq!(result.errors[0].field_path.as_deref(), Some("inputs"));
    }
}

#[test]
fn the_catalog_in_use_decides_what_a_contract_may_refer_to() {
    let mut index: Value =
        serde_json::from_slice(include_bytes!("../../../catalog/index.json")).unwrap();
    let base = CatalogSnapshot::embedded().unwrap();
    let mut material: BTreeMap<String, Vec<u8>> = index["schemas"]
        .as_array()
        .unwrap()
        .iter()
        .map(|entry| {
            let [uri, path] = ["schema_id", "catalog_path"].map(|key| entry[key].as_str().unwrap());
            (path.to_owned(), base.schema_bytes(uri).unwrap().to_vec())
        })
        .collect();
    let here = std::env::current_dir().unwrap();
    let extra = "https://schemas.example.com/address.json";
    let local = format!("file://{}/address.json", here.display());
    index["resolver_resources"] = json!([
        {"schema_id": extra, "catalog_path": "support/address.json"},
        {"schema_id": local, "catalog_path": "support/local.json"},
    ]);
    for (uri, path) in [(extra, "address.json"), (&local, "local.json")] {
        let schema = json!({"$id": uri, "properties": {"city": {"type": "string"}}});
        let bytes = schema.to_string().into_bytes();
        material.insert(format!("support/{path}"), bytes);
    }
    let extended = Validator::new(
        CatalogSnapshot::from_parts(index.to_string().into_bytes(), material).unwrap(),
    );
    for uri in [extra, &local] {
        let fragment = json!({"$ref": format!("{uri}#/properties/city")}).to_string();
        assert_accepted(&extended, &fragment);
        assert_rejected(&embedded(), &fragment, ".$ref", uri);
    }
    // The current directory never completes a relative address.
    for keyword in ["$ref", "$schema"] {
        let fragment = json!({keyword: "address.json"}).to_string();
        let path = format!(".{keyword}");
        assert_rejected(&extended, &fragment, &path, "address.json");
    }
}

#[test]
fn a_hostile_fragment_costs_neither_the_stack_nor_quadratic_memory() {
    let validator = embedded();
    // The JSON parser refuses deeper documents than this one.
    let levels = 125;
    let deepest = format!(
        r#"{}{{"$ref":"{UNLISTED}"}}{}"#,
        r#"{"not":"#.repeat(levels),
        "}".repeat(levels)
    );
    let path = format!("{}.$ref", ".not".repeat(levels));
    assert_rejected(&validator, &deepest, &path, UNLISTED);

    // Each embedded address starts with a copy of the base, so an address has a longest length.
    let address = |length: usize| format!("https://example.com/{:/<1$}", "", length - 20);
    let longest = json!({"$id": address(512), "$ref": address(512)});
    assert_accepted(&validator, &longest.to_string());
    let longer = json!({"$id": address(513)}).to_string();
    assert_rejected(&validator, &longer, ".$id", "512");
}
