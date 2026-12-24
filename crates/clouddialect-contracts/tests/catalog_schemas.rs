mod support;

use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    path::Path,
};
use support::SchemaHarness;

fn harness(kind: &str) -> SchemaHarness {
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join(format!("../../catalog/schemas/{kind}/1.0/schema.json"));
    assert!(path.is_file(), "required {kind} schema is not delivered");
    let bytes = std::fs::read(path).unwrap();
    let schema: Value = serde_json::from_slice(&bytes).unwrap();
    let uri = format!("https://schemas.clouddialect.io/{kind}/1.0.0/schema.json");
    assert_eq!(
        schema["$schema"],
        "https://json-schema.org/draft/2020-12/schema"
    );
    assert_eq!(schema["$id"], uri);
    SchemaHarness::new(BTreeMap::from([(uri.clone(), bytes)]), &uri, true).unwrap()
}
fn valid(h: &SchemaHarness, v: &Value) -> bool {
    h.validate_json(&serde_json::to_vec(v).unwrap()).unwrap()
}
fn index() -> Value {
    json!({"format_version":"1.0.0","schemas":[{"schema_id":"https://schemas.clouddialect.io/catalog-index/1.0.0/schema.json","document_type":"catalog-index","format_version":"1.0.0","catalog_path":"schemas/catalog-index/1.0/schema.json","status":"current"}],"resolver_resources":[]})
}
fn registry() -> Value {
    json!({"format_version":"1.0.0","extensions":[{"namespace_prefix":"acme-tools","owner":"claimed-owner","purpose":"test metadata","registration_date":"2026-10-22"}]})
}
#[test]
fn empty_registry_seed_is_valid_but_not_identity_authentication() {
    let h = harness("extension-registry");
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../catalog/extension-registry.json");
    assert!(path.is_file(), "registry seed missing");
    let seed: Value = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
    assert_eq!(seed, json!({"format_version":"1.0.0","extensions":[]}));
    assert!(valid(&h, &seed));
    assert!(valid(&h, &registry()));
}
#[test]
fn registry_entries_require_all_metadata_and_real_dates() {
    let h = harness("extension-registry");
    for key in ["namespace_prefix", "owner", "purpose", "registration_date"] {
        let mut v = registry();
        v["extensions"][0].as_object_mut().unwrap().remove(key);
        assert!(!valid(&h, &v), "{key}");
    }
    for date in ["not-a-date", "2026-02-30"] {
        let mut v = registry();
        v["extensions"][0]["registration_date"] = json!(date);
        assert!(!valid(&h, &v));
    }
}
#[test]
fn registry_has_required_version_list_and_namespace_grammar() {
    let h = harness("extension-registry");
    for key in ["format_version", "extensions"] {
        let mut v = registry();
        v.as_object_mut().unwrap().remove(key);
        assert!(!valid(&h, &v));
    }
    for prefix in ["a", "with:colon", "acme/tools", "соre", "acme\n"] {
        let mut v = registry();
        v["extensions"][0]["namespace_prefix"] = json!(prefix);
        assert!(!valid(&h, &v));
    }
}
#[test]
fn index_requires_nonempty_application_list_and_explicit_resolver_resources() {
    let h = harness("catalog-index");
    assert!(valid(&h, &index()));
    for key in ["format_version", "schemas", "resolver_resources"] {
        let mut v = index();
        v.as_object_mut().unwrap().remove(key);
        assert!(!valid(&h, &v));
    }
    let mut v = index();
    v["schemas"] = json!([]);
    assert!(!valid(&h, &v));
}
#[test]
fn application_kinds_exclude_toml_manifests_and_private_records() {
    let h = harness("catalog-index");
    for kind in [
        "behavioral-contract",
        "evidence-record",
        "verification-result",
        "catalog-index",
        "extension-registry",
    ] {
        let mut v = index();
        v["schemas"][0]["document_type"] = json!(kind);
        assert!(valid(&h, &v));
    }
    for kind in ["pack-manifest", "manifest", "stored-document"] {
        let mut v = index();
        v["schemas"][0]["document_type"] = json!(kind);
        assert!(!valid(&h, &v));
    }
}
#[test]
fn end_of_life_status_requires_a_valid_date() {
    let h = harness("catalog-index");
    let mut v = index();
    v["schemas"][0]["status"] = json!("supported");
    assert!(valid(&h, &v));
    v["schemas"][0]["status"] = json!("retired");
    assert!(!valid(&h, &v));
    v["schemas"][0]["status"] = json!("end-of-life-declared");
    assert!(!valid(&h, &v));
    v["schemas"][0]["end_of_life_date"] = json!("2027-10-22");
    assert!(valid(&h, &v));
    v["schemas"][0]["end_of_life_date"] = json!("2027-02-30");
    assert!(!valid(&h, &v));
}
#[test]
fn resolver_support_mappings_are_separate_exact_shapes() {
    let h = harness("catalog-index");
    let mut v = index();
    v["resolver_resources"] =
        json!([{"schema_id":"https://example.test/meta","catalog_path":"support/meta.json"}]);
    assert!(valid(&h, &v));
    for key in ["schema_id", "catalog_path"] {
        let mut bad = v.clone();
        bad["resolver_resources"][0]
            .as_object_mut()
            .unwrap()
            .remove(key);
        assert!(!valid(&h, &bad));
    }
    v["resolver_resources"][0]["document_type"] = json!("private-data");
    assert!(!valid(&h, &v));
}
#[test]
fn version_syntax_and_entry_metadata_do_not_prove_path_or_uri_admission() {
    let h = harness("catalog-index");
    let mut v = index();
    v["schemas"][0]["format_version"] = json!("1.2.3-rc.1");
    assert!(valid(&h, &v));
    v["schemas"][0]["format_version"] = json!("not-semver");
    assert!(!valid(&h, &v));
    let mut v = index();
    v["schemas"][0]["catalog_path"] = json!("../outside.json");
    assert!(valid(&h, &v)); // Later catalog admission must reject this shape-valid path.
}

/// Documents that use every declared field, each with the damage its schema tolerates by design.
fn complete_documents() -> Vec<(&'static str, Value, &'static str)> {
    let id = "550e8400-e29b-41d4-a716-446655440000";
    let hash = json!({"algorithm":"sha-256","value":"a".repeat(64)});
    let artifact = json!({"identity":"artifact","content_hash":hash});
    let versioned = json!({"id":"tool","version":"1.0.0","content_hash":hash});
    let assumption = json!({"assumption_id":"a1","description":"unknown","reason":"not observed"});
    let dimension = |behavior| json!({"behavior":behavior,"assumption_id":"a1","description":"unknown","reason":"not observed"});
    vec![
        (
            "behavioral-contract",
            json!({
                "$schema":"https://schemas.clouddialect.io/behavioral-contract/1.0.0/schema.json",
                "id":id,"format_version":"1.0.0","required_extensions":["acme"],
                "operation_identity":{"call_site":"pkg.upload","wrapper_chain":["pkg.wrapper"]},
                "inputs":{},"outputs":{},
                "side_effects":[{"description":"writes","evidence_ref":"e1"}],
                "resource_dependencies":[{"identity":"store","permissions":["write"],"configuration":{},
                    "known_behavior":{"ordering":"per key","consistency":"strong"},
                    "unresolved_assumptions":[dimension("retry"),dimension("failure")]},
                    {"identity":"cache","permissions":["read"],"configuration":{},
                    "known_behavior":{"ordering":"none","consistency":"none","retry":"none","failure":"none"}}],
                "obligations":[
                    {"obligation_id":"o1","behavioral_fidelity":"unknown","evidence_refs":["e1"]},
                    {"obligation_id":"o2","behavioral_fidelity":"unknown","unresolved_assumption":assumption}],
                "behavioral_notes":[{"note_type":"etag","description":"checksum","evidence_ref":"e1"}]
            }),
            "absent /$schema /required_extensions /operation_identity/wrapper_chain
                /side_effects/0/evidence_ref /behavioral_notes
             empty /required_extensions /operation_identity/call_site
                /operation_identity/wrapper_chain/0
                /side_effects /side_effects/0/description /side_effects/0/evidence_ref
                /resource_dependencies /resource_dependencies/0/identity
                /resource_dependencies/0/permissions /resource_dependencies/0/permissions/0
                /resource_dependencies/1/identity
                /resource_dependencies/1/permissions /resource_dependencies/1/permissions/0
                /obligations /obligations/0/obligation_id /obligations/0/evidence_refs/0
                /obligations/1/obligation_id /obligations/1/unresolved_assumption/assumption_id
                /obligations/1/unresolved_assumption/description
                /obligations/1/unresolved_assumption/reason
                /behavioral_notes /behavioral_notes/0/note_type
                /behavioral_notes/0/description /behavioral_notes/0/evidence_ref
             repeat /operation_identity/wrapper_chain /side_effects /resource_dependencies
                /resource_dependencies/0/permissions /resource_dependencies/1/permissions
                /resource_dependencies/0/unresolved_assumptions
                /obligations /obligations/0/evidence_refs /behavioral_notes
             extra /operation_identity /inputs /outputs /side_effects/0 /resource_dependencies/0
                /resource_dependencies/0/configuration /resource_dependencies/0/known_behavior
                /resource_dependencies/1
                /resource_dependencies/1/configuration /resource_dependencies/1/known_behavior
                /resource_dependencies/0/unresolved_assumptions/0
                /resource_dependencies/0/unresolved_assumptions/1
                /obligations/0 /obligations/1 /obligations/1/unresolved_assumption
                /behavioral_notes/0",
        ),
        (
            "evidence-record",
            json!({
                "$schema":"https://schemas.clouddialect.io/evidence-record/1.0.0/schema.json",
                "id":id,"format_version":"1.0.0","required_extensions":["acme"],
                "claim":"ordering","classification":"observed",
                "provenance":{"source_artifact_identity":"source","analysis_tool_identity":"tool"},
                "unresolved_assumptions":[assumption]
            }),
            "absent /$schema /required_extensions /unresolved_assumptions
             empty /required_extensions /claim /provenance/source_artifact_identity
                /provenance/analysis_tool_identity /unresolved_assumptions
                /unresolved_assumptions/0/assumption_id /unresolved_assumptions/0/description
                /unresolved_assumptions/0/reason
             repeat /unresolved_assumptions
             extra /provenance /unresolved_assumptions/0",
        ),
        (
            "evidence-record",
            json!({
                "id":id,"format_version":"1.0.0",
                "claim":"ordering","classification":"inferred","reasoning_chain":["step"]
            }),
            "empty /claim /reasoning_chain/0
             repeat /reasoning_chain",
        ),
        (
            "evidence-record",
            json!({
                "id":id,"format_version":"1.0.0",
                "claim":"ordering","classification":"unknown","unresolved_assumptions":[assumption]
            }),
            "empty /claim /unresolved_assumptions/0/assumption_id
                /unresolved_assumptions/0/description /unresolved_assumptions/0/reason
             repeat /unresolved_assumptions
             extra /unresolved_assumptions/0",
        ),
        (
            "verification-result",
            json!({
                "$schema":"https://schemas.clouddialect.io/verification-result/1.0.0/schema.json",
                "id":id,"format_version":"1.0.0","required_extensions":["acme"],
                "candidate":artifact,"pack":versioned,"toolchain":versioned,"configuration":artifact,
                "binding":{"tenant_id":"tenant","project_id":"project","run_id":"run",
                    "attempt_id":"attempt","input":artifact,"dependencies":artifact,
                    "suite":artifact,"oracle":artifact,"policy":artifact,"obligation_ids":["o1"]},
                "tests":[
                    {"test_id":"t1","obligation_ids":["o1"],"outcome":"pass","origin_identity":"claim"},
                    {"test_id":"t2","obligation_ids":["o1"],"outcome":"fail","origin_identity":"claim",
                        "failure_description":{"detail":"mismatch"}}],
                "acceptance":{"approver_identities":["owner"],"timestamp":"2026-10-22T00:00:00Z",
                    "verification_result":{"id":id,"format_version":"1.0.0"},
                    "approval_evidence":artifact}
            }),
            "absent /$schema /required_extensions /acceptance
             empty /required_extensions
             repeat /tests",
        ),
        (
            "catalog-index",
            json!({
                "$schema":"https://schemas.clouddialect.io/catalog-index/1.0.0/schema.json",
                "format_version":"1.0.0","required_extensions":["acme"],
                "schemas":[{"schema_id":"https://example.test/schema","document_type":"evidence-record",
                    "format_version":"1.0.0","catalog_path":"schemas/x.json",
                    "status":"end-of-life-declared","end_of_life_date":"2027-10-22"}],
                "resolver_resources":[{"schema_id":"https://example.test/meta","catalog_path":"support/x.json"}]
            }),
            "absent /$schema /required_extensions
             empty /required_extensions /resolver_resources /schemas/0/schema_id
                /schemas/0/catalog_path
             repeat /schemas /resolver_resources
             extra / /schemas/0",
        ),
        (
            "extension-registry",
            json!({
                "$schema":"https://schemas.clouddialect.io/extension-registry/1.0.0/schema.json",
                "format_version":"1.0.0","required_extensions":["acme"],
                "extensions":[{"namespace_prefix":"acme","owner":"owner","purpose":"metadata",
                    "registration_date":"2026-10-22"}]
            }),
            "absent /$schema /required_extensions
             empty /required_extensions /extensions /extensions/0/owner /extensions/0/purpose
             repeat /extensions
             extra / /extensions/0",
        ),
    ]
}
/// The JSON pointers of `value` and everything inside it.
fn pointers(value: &Value, at: &str) -> Vec<String> {
    let inner: Vec<_> = match value {
        Value::Object(fields) => fields.iter().map(|(k, v)| (k.clone(), v)).collect(),
        Value::Array(items) => (0..).map(|i: usize| i.to_string()).zip(items).collect(),
        _ => vec![],
    };
    let below = inner
        .into_iter()
        .flat_map(|(key, child)| pointers(child, &format!("{at}/{key}")));
    std::iter::once(at.to_owned()).chain(below).collect()
}
/// Damage one place in one way, or return None where that way does not apply.
fn damaged(document: &Value, path: &str, damage: &str) -> Option<Value> {
    let mut copy = document.clone();
    if damage == "absent" {
        let (parent, key) = path.rsplit_once('/')?;
        copy.pointer_mut(parent)?.as_object_mut()?.remove(key)?;
        return Some(copy);
    }
    match (damage, copy.pointer_mut(path)?) {
        ("null", place) => *place = Value::Null,
        ("empty", Value::String(text)) => text.clear(),
        ("empty", Value::Array(items)) => items.clear(),
        ("repeat", Value::Array(items)) => items.push(items.first()?.clone()),
        ("extra", Value::Object(fields)) => drop(fields.insert("unlisted".into(), json!(1))),
        _ => return None,
    }
    Some(copy)
}
#[test]
fn every_declared_field_rejects_damage_except_the_listed_tolerances() {
    for (kind, document, tolerated) in complete_documents() {
        let h = harness(kind);
        assert!(valid(&h, &document), "{kind}: complete document");
        let mut accepted = BTreeSet::new();
        for path in pointers(&document, "") {
            for damage in ["null", "absent", "empty", "repeat", "extra"] {
                if damaged(&document, &path, damage).is_some_and(|v| valid(&h, &v)) {
                    accepted.insert((
                        damage,
                        if path.is_empty() {
                            "/".into()
                        } else {
                            path.clone()
                        },
                    ));
                }
            }
        }
        let (mut damage, mut expected) = ("", BTreeSet::new());
        for word in tolerated.split_whitespace() {
            if word.starts_with('/') {
                expected.insert((damage, word.to_owned()));
            } else {
                damage = word;
            }
        }
        assert_eq!(accepted, expected, "{kind}");
    }
}
/// Strings that the rule for the field at `path` must accept, then ones it must reject.
/// None means a closed list.
fn edges(path: &str) -> Option<(Vec<String>, Vec<String>)> {
    let (good, bad): (&[&str], &[&str]) =
        match path.rsplit('/').find(|k| k.parse::<u8>().is_err())? {
            "behavioral_fidelity"
            | "behavior"
            | "classification"
            | "outcome"
            | "algorithm"
            | "document_type"
            | "status" => return None,
            "id" if path == "/id" => (
                &[
                    "550e8400-e29b-41d4-8716-446655440000",
                    "550e8400-e29b-41d4-9716-446655440000",
                    "ffffffff-ffff-4fff-bfff-ffffffffffff",
                ],
                &[
                    "550e8400-e29b-41d4-7716-446655440000", // not the RFC 4122 variant
                    "550e8400-e29b-41d4-c716-446655440000",
                    "550e8400-e29b-11d4-a716-446655440000", // version 1
                    "550e8400-e29b-51d4-a716-446655440000", // version 5
                    "550E8400-e29b-41d4-a716-446655440000",
                    "550e8400-e29b-41d4-A716-446655440000",
                    "550e8400e29b41d4a716446655440000",
                ],
            ),
            "format_version" | "version" => (
                &["0.0.1", "10.20.30", "1.0.0-rc.1+build.5", "1.0.0-RC.1+B-5"],
                &["1.0", "01.0.0", "1.0.0-01", "1.0.0-", "v1.0.0", "1.0.0 "],
            ),
            "required_extensions" | "namespace_prefix" => (
                &["a1", "Ab-9", "z-"],
                &["a", "1a", "-a", "a_b", "a b", "\u{e9}a", "acme:"],
            ),
            "timestamp" => (
                &["2026-10-22T23:59:59Z", "2026-10-22T00:00:00.123Z"],
                &[
                    "2026-10-22T00:00:00z",
                    "2026-10-22T00:00:00+00:00",
                    "2026-10-22T00:00:00",
                    "2026-02-30T00:00:00Z",
                    "2026-10-22",
                ],
            ),
            "end_of_life_date" | "registration_date" => (
                &["2028-02-29"],
                &["2026-02-30", "2026-10-22T00:00:00Z", "22-10-2026"],
            ),
            "value" => (&["0", "0123456789abcdef"], &["0A", "0x1", "0g", "0 "]),
            "detail" => {
                let text = |length| "\u{e9}".repeat(length);
                return Some((vec![text(1), text(2000)], vec![text(0), text(2001)]));
            }
            _ => return Some((vec!["x".into(), "x y\n".repeat(2000)], vec![])),
        };
    let owned = |list: &[&str]| list.iter().map(|&text| text.into()).collect();
    Some((owned(good), owned(bad)))
}
#[test]
fn every_string_accepts_and_rejects_values_at_the_edge_of_its_rule() {
    for (kind, document, _) in complete_documents() {
        let h = harness(kind);
        let set = |path: &str, value: Value| {
            let mut copy = document.clone();
            *copy.pointer_mut(path).unwrap() = value;
            valid(&h, &copy)
        };
        for path in pointers(&document, "") {
            match document.pointer(&path).unwrap() {
                Value::String(_) => {
                    let Some((good, bad)) = edges(&path) else {
                        assert!(!set(&path, json!("unlisted")), "{kind} {path}");
                        continue;
                    };
                    for text in good {
                        assert!(set(&path, json!(text)), "{kind} {path} accepts {text:.40?}");
                    }
                    for text in bad {
                        assert!(
                            !set(&path, json!(text)),
                            "{kind} {path} rejects {text:.40?}"
                        );
                    }
                }
                // No list of names is limited to one.
                Value::Array(items) if items[0].is_string() => {
                    assert!(set(&path, json!([items[0], "other"])), "{kind} {path}");
                }
                _ => {}
            }
        }
    }
}
#[test]
fn closed_lists_hold_exactly_the_specified_values() {
    for (kind, specified) in [
        (
            "behavioral-contract",
            json!({
                "/$defs/resource_unresolved_assumption/properties/behavior/enum":
                    ["ordering","consistency","retry","failure"],
                "/properties/obligations/items/properties/behavioral_fidelity/enum":
                    ["equivalent-within-contract","adaptation-required",
                        "architectural-change-required","unsupported","unknown"]
            }),
        ),
        (
            "evidence-record",
            json!({"/properties/classification/enum":["observed","inferred","unknown"]}),
        ),
        (
            "verification-result",
            json!({
                "/$defs/content_hash/properties/algorithm/enum":
                    ["sha-256","sha-384","sha-512","sha3-256","sha3-512"],
                "/properties/tests/items/if/properties/outcome/enum":["fail","skip","error"],
                "/properties/tests/items/properties/outcome/enum":["pass","fail","skip","error"]
            }),
        ),
        (
            "catalog-index",
            json!({
                "/properties/schemas/items/properties/document_type/enum":
                    ["behavioral-contract","evidence-record","verification-result",
                        "catalog-index","extension-registry"],
                "/properties/schemas/items/properties/status/enum":
                    ["current","supported","end-of-life-declared"]
            }),
        ),
        ("extension-registry", json!({})),
    ] {
        let path = format!("../../catalog/schemas/{kind}/1.0/schema.json");
        let bytes = std::fs::read(Path::new(env!("CARGO_MANIFEST_DIR")).join(path)).unwrap();
        let schema: Value = serde_json::from_slice(&bytes).unwrap();
        let found: serde_json::Map<_, _> = pointers(&schema, "")
            .into_iter()
            .filter(|path| path.ends_with("/enum"))
            .map(|path| (path.clone(), schema.pointer(&path).unwrap().clone()))
            .collect();
        assert_eq!(Value::Object(found), specified, "{kind}");
    }
}
#[test]
fn extension_keys_follow_the_prefix_grammar_and_carry_any_value() {
    for (kind, document, _) in complete_documents() {
        let h = harness(kind);
        let with = |key: &str, value: Value| {
            let mut copy = document.clone();
            copy[key] = value;
            valid(&h, &copy)
        };
        for value in [
            json!(null),
            json!(true),
            json!(1.5),
            json!("s"),
            json!([]),
            json!({}),
        ] {
            for key in ["a1:x", "Ab-9:x"] {
                assert!(with(key, value.clone()), "{kind} {key} {value}");
            }
        }
        // The index and the registry are open at the root.
        if !matches!(kind, "catalog-index" | "extension-registry") {
            for key in ["a:x", "1a:x", "-a:x", "a_b:x", "\u{e9}a:x", "ab"] {
                assert!(!with(key, json!(1)), "{kind} {key}");
            }
        }
    }
}
