//! Req 1.3 inside a contract's `inputs` and `outputs`, by the rules in docs/compatibility-policy.md:
//! a reference that leads to no schema rejects the contract, and so does an ambiguous address.

use std::{collections::BTreeMap, time::Instant};

use clouddialect_contracts::*;
use serde_json::{Value, json};

#[path = "support/documents.rs"]
mod documents;

const UNLISTED: &str = "https://unlisted.invalid/schema.json";
const EVIDENCE: &str = "https://schemas.clouddialect.io/evidence-record/1.0.0/schema.json";
const DIALECT: &str = "https://json-schema.org/draft/2020-12/schema";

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

/// With more schemas in the catalog, each given as its address and its text.
fn with_schemas(schemas: &[(&str, String)]) -> Validator {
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
    let mut resources = Vec::new();
    for (number, (uri, text)) in schemas.iter().enumerate() {
        let path = format!("support/{number}.json");
        resources.push(json!({"schema_id": uri, "catalog_path": path}));
        material.insert(path, text.clone().into_bytes());
    }
    index["resolver_resources"] = json!(resources);
    Validator::new(CatalogSnapshot::from_parts(index.to_string().into_bytes(), material).unwrap())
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

/// The address of a file that exists, because a check that reads it must be noticed.
fn file_uri(path: &str) -> String {
    let path = std::fs::canonicalize(path).unwrap();
    format!("file://{}", path.to_str().unwrap())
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
    let file_uri = file_uri(file);
    let missing_in_catalog = format!("{EVIDENCE}#/properties/no-such-field");
    let inside = |reference: &str, id: &str| json!({"$id": "https://example.com/x/y", "$ref": reference, "$defs": {"a": {"$id": id}}});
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
            json!({"$ref": "#name", "$defs": {"a": {"$anchor": "n%61me"}}}),
            ".$ref",
            "#name",
        ),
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
            json!({"$ref": "https://example.com/a", "x-note": {"$id": "https://example.com/a"}}),
            ".$ref",
            "https://example.com/a",
        ),
        // The Draft 4 spelling of `$id` is not read.
        (
            json!({"$ref": "https://example.com/a", "definitions": {"a": {"id": "https://example.com/a"}}}),
            ".$ref",
            "https://example.com/a",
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
        // A relative reference counts from the nearest `$id`. Without one it leads nowhere.
        (
            json!({"$ref": "a", "$defs": {"a": {"$id": "https://example.com/a"}}}),
            ".$ref",
            "\"a\"",
        ),
        (json!({"$ref": "."}), ".$ref", "\".\""),
        (inside("/a", "a"), ".$ref", "\"/a\""),
        (inside("../a", "a"), ".$ref", "\"../a\""),
        (inside("//a", "a"), ".$ref", "\"//a\""),
        (inside("a", "/a"), ".$ref", "\"a\""),
        (inside("a#/$defs/b", "a"), ".$ref", "\"a#/$defs/b\""),
        // An absolute reference is compared as it is written.
        (
            inside("HTTPS://example.com/x/a", "a"),
            ".$ref",
            "HTTPS://example.com/x/a",
        ),
        (
            inside("https://example.com/x/y/../a", "a"),
            ".$ref",
            "https://example.com/x/y/../a",
        ),
        (
            json!({"$ref": EVIDENCE.replace("https:", "HTTPS:")}),
            ".$ref",
            "HTTPS://schemas",
        ),
        (
            json!({"$ref": DIALECT.replace("https:", "HTTPS:")}),
            ".$ref",
            "HTTPS://json-schema",
        ),
        (
            json!({"$ref": DIALECT.replace("schema.org/", "schema.org:443/")}),
            ".$ref",
            "https://json-schema.org:443/",
        ),
        (
            json!({"$ref": DIALECT.replace("12/", "12/meta/../")}),
            ".$ref",
            "/meta/../schema",
        ),
        (
            json!({"$schema": format!("{DIALECT} ")}),
            ".$schema",
            "schema \"",
        ),
        // The catalog and the dialects follow the same rule for what JSON Schema marks as a schema.
        (
            json!({"$ref": format!("{EVIDENCE}#/patternProperties")}),
            ".$ref",
            "#/patternProperties",
        ),
        (
            json!({"$ref": "https://json-schema.org/draft/2020-12/meta/core#/$defs"}),
            ".$ref",
            "meta/core#/$defs",
        ),
        (
            json!({"$ref": format!("{DIALECT}#/$vocabulary")}),
            ".$ref",
            "schema#/$vocabulary",
        ),
        (
            json!({"$ref": format!("{DIALECT}#/properties/definitions/default")}),
            ".$ref",
            "#/properties/definitions/default",
        ),
        (
            json!({"$ref": "http://json-schema.org/draft-04/schema#/dependencies/exclusiveMaximum"}),
            ".$ref",
            "#/dependencies/exclusiveMaximum",
        ),
        (
            json!({"$ref": format!("{DIALECT}#/allOf/01")}),
            ".$ref",
            "#/allOf/01",
        ),
        (
            json!({"$ref": format!("{DIALECT}#/allOf/+1")}),
            ".$ref",
            "#/allOf/+1",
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
        // This means the newest draft that a reader knows, so it means something else tomorrow.
        (
            json!({"$schema": "http://json-schema.org/schema#"}),
            ".$schema",
            "http://json-schema.org/schema#",
        ),
        (
            json!({"$ref": "https://json-schema.org/schema"}),
            ".$ref",
            "https://json-schema.org/schema",
        ),
        // JSON Schema wants an absolute address here, so nothing completes a relative one.
        (
            json!({"$id": DIALECT.replace("/schema", "/own"), "$schema": "schema"}),
            ".$schema",
            "\"schema\"",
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
                {"$ref": "#/$defs/%c3%a9"}, {"$ref": "#/$defs/~01"},
            ],
        }),
        json!({"$ref": "#name", "$defs": {"a": {"$anchor": "name"}}}),
        json!({"$dynamicRef": "#name", "$defs": {"a": {"$dynamicAnchor": "name"}}}),
        json!({"$ref": "#name", "definitions": {"a": {"$id": "#name"}}}),
        json!({"$ref": "#/definitions/a", "definitions": {"a": {"$id": "#name"}}}),
        json!({"$ref": "#name", "definitions": {"a": {"$id": "#n%61me"}}}),
        json!({"$ref": "#n%61me", "definitions": {"a": {"$id": "#n%61me"}}}),
        json!({"$ref": "#n%2561me", "$defs": {"a": {"$anchor": "n%61me"}}}),
        // One schema may use a name twice, and another resource may use it again.
        json!({"$ref": "#name", "$anchor": "name", "$dynamicAnchor": "name"}),
        json!({"$ref": "#name", "$anchor": "name", "$defs": {"a": {"$id": "https://example.com/a", "$anchor": "name"}}}),
        json!({"$recursiveRef": "#", "$recursiveAnchor": true}),
        json!({"$ref": EVIDENCE}),
        json!({"$ref": format!("{EVIDENCE}#/properties/claim")}),
        json!({"$ref": format!("{EVIDENCE}#/%70roperties/claim")}),
        json!({"$ref": "https://schemas.clouddialect.io/behavioral-contract/1.0.0/schema.json#/properties/obligations/items"}),
        json!({"$id": EVIDENCE.replace("schema.json", "own.json"), "$ref": "schema.json#/properties/claim"}),
        json!({"$ref": "https://json-schema.org/draft/2020-12/schema"}),
        json!({"$ref": "https://json-schema.org/draft/2020-12/schema#meta"}),
        json!({"$ref": "https://json-schema.org/draft/2020-12/schema#/%61llOf/1"}),
        json!({"$ref": "https://json-schema.org/draft/2020-12/meta/core#/$defs/anchorString"}),
        json!({"$ref": "http://json-schema.org/draft-07/schema#/properties/items/anyOf/1"}),
        json!({"$schema": EVIDENCE}),
        // Addresses inside the field, absolute and relative.
        json!({"$id": "https://example.com/a", "$ref": "https://example.com/a#/$defs/b", "$defs": {"b": {}}}),
        json!({"$id": "https://example.com/a", "$ref": "./b#/properties/c", "$defs": {"b": {"$id": "b", "properties": {"c": {}}}}}),
        json!({"$ref": "#/$defs/b/items", "$defs": {"b": {"$id": "https://example.com/b", "items": {}}}}),
        json!({"$ref": "https://example.com/b#name", "$defs": {"b": {"$id": "https://example.com/b", "$anchor": "name"}}}),
        json!({"$id": "https://example.com/a/b/c", "$ref": "../d", "$defs": {"d": {"$id": "https://example.com/a/d"}}}),
        json!({"$id": "https://example.com/a/", "$ref": "b/c", "$defs": {"b": {"$id": "b/", "$ref": "c", "$defs": {"c": {"$id": "c"}}}}}),
        json!({"$id": "https://example.com/a", "$ref": "?b", "$defs": {"b": {"$id": "?b"}}}),
        json!({"$id": "https://example.com/a", "$ref": "//example.org/b", "$defs": {"b": {"$id": "https://example.org/b"}}}),
        json!({"$id": "urn:example:a", "$ref": "#/$defs/b", "$defs": {"b": {}}}),
        json!({"$ref": "urn:example:b", "$defs": {"b": {"$id": "urn:example:b"}}}),
        // An `$id` that no keyword marks as part of a schema does not compete for the address.
        json!({"$ref": "https://example.com/a", "$defs": {"a": {"$id": "https://example.com/a"}}, "x-note": {"$id": "https://example.com/a"}}),
        json!({"x-note": {"$id": EVIDENCE}, "const": {"$id": EVIDENCE}}),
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
fn a_field_cannot_take_an_address_that_every_schema_can_see() {
    let validator = embedded();
    let catalog: Value =
        serde_json::from_slice(include_bytes!("../../../catalog/index.json")).unwrap();
    let mut addresses: Vec<_> = catalog["schemas"]
        .as_array()
        .unwrap()
        .iter()
        .map(|entry| entry["schema_id"].as_str().unwrap())
        .collect();
    assert_eq!(addresses.len(), 5);
    addresses.extend([
        "http://json-schema.org/draft-04/schema",
        "http://json-schema.org/draft-06/schema",
        "http://json-schema.org/draft-07/schema",
        "https://json-schema.org/draft/2019-09/schema",
        "https://json-schema.org/draft/2020-12/schema",
        "https://json-schema.org/draft/2020-12/meta/core",
        // The engine knows its dialects under both schemes.
        "https://json-schema.org/draft-07/schema",
    ]);
    for address in addresses {
        // It does not matter whether anything refers to the address, or whether the copy is exact.
        for fragment in [
            json!({"$defs": {"a": {"$id": address, "type": "string"}}}),
            json!({"$defs": {"a": {"$id": address}}, "$ref": address}),
        ] {
            assert_rejected(&validator, &fragment.to_string(), ".$defs.a.$id", address);
        }
        let whole = json!({"$id": address}).to_string();
        assert_rejected(&validator, &whole, ".$id", address);
    }
    // Neither another spelling nor a relative `$id` gets around the rule.
    let newest = "https://json-schema.org/schema";
    for address in [
        EVIDENCE.replace(".json", "%2Ejson"),
        EVIDENCE.replace("schema.json", "Schema.json"),
        format!("{EVIDENCE}?"),
        DIALECT.replace("2020-12", "2020%2d12"),
        newest.to_owned(),
        newest.replace("https:", "http:"),
    ] {
        let fragment = json!({"$defs": {"a": {"$id": address}}}).to_string();
        assert_rejected(&validator, &fragment, ".$defs.a.$id", &address);
        assert_rejected(&validator, &fragment, ".$defs.a.$id", "belongs to");
    }
    for (fragment, path) in [
        (
            json!({"$defs": {"a": {"$id": EVIDENCE.replace("https:", "HTTPS:")}}}),
            ".$defs.a.$id",
        ),
        (
            json!({"$defs": {"a": {"$id": EVIDENCE.replace(".io/", ".io:443/")}}}),
            ".$defs.a.$id",
        ),
        (
            json!({"$id": EVIDENCE.replace("schema.json", "own.json"), "$defs": {"a": {"$id": "schema.json"}}}),
            ".$defs.a.$id",
        ),
    ] {
        assert_rejected(&validator, &fragment.to_string(), path, EVIDENCE);
    }
}

#[test]
fn two_schemas_of_a_field_share_no_name() {
    let validator = embedded();
    for (fragment, path, named) in [
        (
            json!({"$defs": {"a": {"$id": "https://example.com/a"}, "b": {"$id": "https://example.com/a"}}}),
            ".$defs.b.$id",
            "https://example.com/a",
        ),
        (
            json!({"$id": "https://example.com/a", "$defs": {"b": {"$id": "https://example.com/a"}}}),
            ".$defs.b.$id",
            "https://example.com/a",
        ),
        // The same address, once relative and once absolute.
        (
            json!({"$id": "https://example.com/x/", "$defs": {"a": {"$id": "../a"}, "b": {"$id": "https://example.com/a"}}}),
            ".$defs.b.$id",
            "https://example.com/a",
        ),
        // An empty `$id` gives the address of the schema around it.
        (
            json!({"$id": "https://example.com/a", "$defs": {"b": {"$id": ""}}}),
            ".$defs.b.$id",
            "https://example.com/a",
        ),
        (
            json!({"$id": "https://example.com/a", "$defs": {"b": {"$id": "#"}}}),
            ".$defs.b.$id",
            "https://example.com/a",
        ),
        (
            json!({"$defs": {"a": {"$anchor": "name"}, "b": {"$anchor": "name"}}}),
            ".$defs.b.$anchor",
            "\"name\"",
        ),
        (
            json!({"$defs": {"a": {"$anchor": ""}, "b": {"$anchor": ""}}}),
            ".$defs.b.$anchor",
            "\"\"",
        ),
        (
            json!({"$defs": {"a": {"$anchor": "name"}, "b": {"$dynamicAnchor": "name"}}}),
            ".$defs.b.$dynamicAnchor",
            "\"name\"",
        ),
        (
            json!({"$id": "https://example.com/a", "$anchor": "name", "$defs": {"b": {"$id": "#name"}}}),
            ".$defs.b.$id",
            "\"name\"",
        ),
        (
            json!({"definitions": {"a": {"$id": "#name"}, "b": {"$id": "#n%61me"}}}),
            ".definitions.b.$id",
            "\"name\"",
        ),
        (
            json!({"definitions": {"a": {"$id": "#%FF"}, "b": {"$id": "#%FF"}}}),
            ".definitions.b.$id",
            "\"%FF\"",
        ),
    ] {
        assert_rejected(&validator, &fragment.to_string(), path, named);
    }
    // Implementations disagree on whether these are two addresses or one.
    for (one, other) in [
        ("https://example.com/a", "https://example.com/%61"),
        ("https://example.com/a", "https://example.com/A"),
        ("https://example.com/%c3%a9", "https://example.com/%C3%A9"),
        ("https://example.com/a", "https://example.com/a?"),
        ("https://example.com/a", "https://example.com/a%3F"),
        ("https://example.com/a?", "https://example.com/a%3F"),
        ("https://example.com/%ff", "https://example.com/%FF"),
        ("a://example.com/a", "a://EXAMPLE.com/a"),
        ("urn:example:a", "urn:EXAMPLE:a"),
        ("urn:example:a", "urn:example:a?"),
    ] {
        for (first, second) in [(one, other), (other, one)] {
            let fragment = json!({"$defs": {"a": {"$id": first}, "b": {"$id": second}}});
            assert_rejected(
                &validator,
                &fragment.to_string(),
                ".$defs.b.$id",
                &format!("{second:?}"),
            );
            // One alone is fine, and a reference must be spelled like it.
            let alone =
                |reference: &str| json!({"$ref": reference, "$defs": {"a": {"$id": first}}});
            assert_accepted(&validator, &alone(first).to_string());
            assert_rejected(
                &validator,
                &alone(second).to_string(),
                ".$ref",
                &format!("{second:?}"),
            );
        }
    }
    // These are two addresses: only an empty query makes no difference, and letters other than
    // A to Z keep their case.
    for (one, other) in [
        ("https://example.com/a?q", "https://example.com/a?q?"),
        ("https://example.com/a?q", "https://example.com/a"),
        ("https://example.com/a", "https://example.com/a??"),
        ("https://example.com/%C3%A9", "https://example.com/%C3%89"),
    ] {
        for (first, second) in [(one, other), (other, one)] {
            let fragment =
                json!({"$ref": second, "$defs": {"a": {"$id": first}, "b": {"$id": second}}});
            assert_accepted(&validator, &fragment.to_string());
        }
    }
    // Repeated members are two schemas as well.
    let repeated = r#"{"$defs":{"a":{"$anchor":"name"}},"$defs":{"a":{"$anchor":"name"}}}"#;
    assert_rejected(&validator, repeated, ".$defs.a.$anchor", "\"name\"");

    // The two fields are separate documents: both may bundle one schema, and neither sees the other.
    let shared = json!({"$defs": {"a": {"$id": "https://example.com/a", "$anchor": "name"}}});
    let mut document = documents::minimal_documents()[0].1.clone();
    document["inputs"] = shared.clone();
    document["outputs"] = shared;
    let result = structural(&validator, &document.to_string());
    assert_eq!(result.outcome, StructuralOutcome::Pass, "{result:?}");
    document["inputs"] = json!({"$ref": "https://example.com/a"});
    let result = structural(&validator, &document.to_string());
    assert_eq!(result.errors.len(), 1, "{result:?}");
    assert_eq!(result.errors[0].field_path.as_deref(), Some("inputs.$ref"));
}

#[test]
fn an_id_gives_an_absolute_address_in_normal_form() {
    let validator = embedded();
    // A contract has no address, so a relative one could mean anything. Nothing may be made up.
    for id in [
        "a",
        "/a",
        "../a",
        "./a",
        "//example.com/a",
        "?a",
        ".",
        "",
        "#",
        "a#name",
    ] {
        let fragment = json!({"$defs": {"a": {"$id": id}}}).to_string();
        assert_rejected(&validator, &fragment, ".$defs.a.$id", &format!("{id:?}"));
    }
    for (id, reference) in [
        ("a", "/-/-/-/-/a"),
        ("/a", "../../../../a"),
        ("../../../../../a", "../../../../../../a"),
        ("/.//example.com/a", "//example.com/a"),
    ] {
        let fragment = json!({"$ref": reference, "$defs": {"a": {"$id": id}}}).to_string();
        assert_rejected(&validator, &fragment, ".$defs.a.$id", id);
    }
    // Implementations disagree on a relative address inside one that is not on the web.
    for base in [
        "urn:example:a",
        "urn:example/a",
        "x:/a",
        "x://host/a",
        "file:///a/b",
        "file://host/a",
    ] {
        let id = json!({"$id": base, "$defs": {"a": {"$id": "b"}}});
        assert_rejected(&validator, &id.to_string(), ".$defs.a.$id", "\"b\"");
        // Only the nearest address counts.
        let inside = json!({"$id": "https://example.com/a", "$defs": {"a": id}});
        assert_rejected(
            &validator,
            &inside.to_string(),
            ".$defs.a.$defs.a.$id",
            "\"b\"",
        );
        let fragment = json!({"$id": base, "$ref": "b"}).to_string();
        assert_rejected(&validator, &fragment, ".$ref", "\"b\"");
    }
    // They also disagree on what `..` takes back here. The engine never takes back a drive.
    for (base, relative) in [
        ("https://example.com/", "./C:/../b"),
        ("https://example.com/C:/a", "../b"),
        ("https://example.com/", "a/%2E/../b"),
        ("https://example.com/", "a\\c/../b"),
        ("https://example.com/", "a/\t./../b"),
    ] {
        for target in ["https://example.com/b", "https://example.com/a/b"] {
            let fragment = json!({"$id": base, "$defs": {"a": {"$id": relative}}}).to_string();
            assert_rejected(
                &validator,
                &fragment,
                ".$defs.a.$id",
                &format!("{relative:?}"),
            );
            let fragment = json!({"$id": base, "$ref": relative, "$defs": {"a": {"$id": target}}});
            let named = format!("{relative:?}");
            assert_rejected(&validator, &fragment.to_string(), ".$ref", &named);
        }
    }
    // Two spellings of one address would hide that two schemas share it.
    for (id, normal) in [
        ("HTTPS://example.com/a", "https://example.com/a"),
        ("https://EXAMPLE.com/a", "https://example.com/a"),
        ("https://example.com:443/a", "https://example.com/a"),
        ("https://example.com/b/../a", "https://example.com/a"),
        ("https://example.com/b/%2e%2e/a", "https://example.com/a"),
        ("https:example.com/a", "https://example.com/a"),
        ("https://example.com", "https://example.com/"),
        ("https://example.com/a b", "https://example.com/a%20b"),
        ("https://example.com/é", "https://example.com/%C3%A9"),
        ("URN:example:a", "urn:example:a"),
    ] {
        let fragment = json!({"$defs": {"a": {"$id": id}}}).to_string();
        assert_rejected(
            &validator,
            &fragment,
            ".$defs.a.$id",
            &format!("{normal:?}"),
        );
        let fragment = json!({"$defs": {"a": {"$id": normal}}}).to_string();
        assert_accepted(&validator, &fragment);
    }
    // An address is only a name. Nothing looks whether a schema stands there.
    let file = file_uri("../../catalog/schemas/evidence-record/1.0/schema.json");
    assert_accepted(&validator, &json!({"$id": file}).to_string());
    for id in [
        "https://",
        "https://example.1/a",
        "https://example.com:99999/a",
    ] {
        let unreadable = json!({"$id": id}).to_string();
        assert_rejected(&validator, &unreadable, ".$id", &format!("{id:?} is not"));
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
        (
            format!(r#"{{"not":{{"$ref":"{UNLISTED}"}},"not":{{}}}}"#),
            ".not.$ref",
            UNLISTED,
        ),
        // Which of two equal names counts is undefined, so nothing below one is a sure target.
        (
            r##"{"$ref":"#/$defs/a","$defs":{"a":{}},"$defs":{"a":{}}}"##.to_owned(),
            ".$ref",
            "#/$defs/a",
        ),
        (
            r##"{"$ref":"#a","$defs":{"a":{"$anchor":"a"}},"$defs":{}}"##.to_owned(),
            ".$ref",
            "#a",
        ),
        (
            r##"{"$ref":"#a","$defs":{"a":{"not":{"$anchor":"a"}},"a":{}}}"##.to_owned(),
            ".$ref",
            "#a",
        ),
        (
            r##"{"$ref":"#a","not":{"$anchor":"a"},"not":{}}"##.to_owned(),
            ".$ref",
            "#a",
        ),
        (
            r#"{"$ref":"https://example.com/a","allOf":[{"$id":"https://example.com/a"}],"allOf":[]}"#
                .to_owned(),
            ".$ref",
            "https://example.com/a",
        ),
        (
            r#"{"$anchor":"a","$anchor":"b"}"#.to_owned(),
            ".$anchor",
            "more than one $anchor",
        ),
        (
            r#"{"$dynamicAnchor":"a","$dynamicAnchor":"a"}"#.to_owned(),
            ".$dynamicAnchor",
            "more than one $dynamicAnchor",
        ),
        (
            r#"{"$id":"https://example.com/a","$id":"https://example.com/b"}"#.to_owned(),
            ".$id",
            "more than one $id",
        ),
        // Implementations keep different ones, so nobody knows which draft counts.
        (
            r#"{"$schema":"http://json-schema.org/schema","$schema":"http://json-schema.org/schema"}"#
                .to_owned(),
            ".$schema",
            "more than one $schema",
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
    let here = std::env::current_dir().unwrap();
    let extra = "https://schemas.example.com/address.json";
    let local = format!("file://{}/address.json", here.display());
    let nested = "https://schemas.example.com/nested.json";
    let extended = with_schemas(&[extra, &local].map(|uri| {
        let schema = json!({
            "$schema": "http://json-schema.org/draft-07/schema#",
            "$id": uri,
            "properties": {"city": {"type": "string"}},
            "definitions": {"a": {"$id": nested, "0": {}}, "b": {"$id": "#b"}, "c": true},
            "dependencies": {"a": {}, "b": ["a"], "c": []},
            "items": [{}, {}],
            "allOf": [{}],
            // A valid pattern that Rust cannot run.
            "patternProperties": {"^(?!x-)": {}},
        });
        let twice = r#""$defs":{"a":{}},"$defs":{"a":{}},"allOf""#;
        (uri, schema.to_string().replace(r#""allOf""#, twice))
    }));
    for uri in [extra, &local] {
        let fragment = json!({"$ref": format!("{uri}#/properties/city")}).to_string();
        assert_accepted(&extended, &fragment);
        assert_rejected(&embedded(), &fragment, ".$ref", uri);
        // Its address is free only where the catalog does not have it.
        let fragment = json!({"$defs": {"a": {"$id": uri}}}).to_string();
        assert_accepted(&embedded(), &fragment);
        assert_rejected(&extended, &fragment, ".$defs.a.$id", uri);
        for place in [
            "",
            "#",
            "#b",
            "#/items/1",
            "#/allOf/0",
            "#/definitions/a",
            "#/definitions/c",
            "#/dependencies/a",
            "#/patternProperties/^(%3F!x-)",
        ] {
            let fragment = json!({"$ref": format!("{uri}{place}")}).to_string();
            assert_accepted(&extended, &fragment);
        }
        for place in [
            "#/items",
            "#/items/2",
            "#/items/x",
            "#/items/01",
            "#/items/+1",
            "#/allOf",
            "#/definitions",
            "#/dependencies/b",
            "#/dependencies/c",
            "#/$defs/a",
            "#a",
        ] {
            let reference = format!("{uri}{place}");
            let fragment = json!({"$ref": reference}).to_string();
            assert_rejected(&extended, &fragment, ".$ref", &reference);
        }
    }
    // Only its own document sees an `$id` inside a catalog schema, so a field can neither reach
    // nor hide it.
    let fragment = json!({"$ref": nested}).to_string();
    assert_rejected(&extended, &fragment, ".$ref", nested);
    let fragment = json!({"$ref": nested, "$defs": {"a": {"$id": nested}}}).to_string();
    assert_accepted(&extended, &fragment);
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
    // The normal form of this one is longer.
    let longer = json!({"$id": address(510) + "é"}).to_string();
    assert_rejected(&validator, &longer, ".$id", "512");

    // A schema elsewhere is read once, however many references lead to it. Three attempts, because
    // other work on this machine can slow any one of them down.
    let large = "https://schemas.example.com/large.json";
    let schema = json!({"$id": large, "allOf": vec![json!({}); 2_000]}).to_string();
    let extended = with_schemas(&[(large, schema)]);
    let time = |reference: &str| {
        let many = json!({"allOf": vec![json!({"$ref": reference}); 500]}).to_string();
        let start = Instant::now();
        assert_accepted(&extended, &many);
        start.elapsed()
    };
    for address in [large, DIALECT] {
        let is_quick = (0..3).any(|_| time(address) < time("#") * 7);
        assert!(is_quick, "{address} is read again and again");
    }

    // The engine recurses for each step of a JSON Pointer into the catalog or a dialect.
    for address in [EVIDENCE, DIALECT] {
        let reference = format!("{address}#{}", "/not".repeat(200_000));
        for keyword in ["$ref", "$schema"] {
            let fragment = json!({keyword: reference}).to_string();
            assert_rejected(&validator, &fragment, &format!(".{keyword}"), address);
        }
    }
}
