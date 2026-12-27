use std::{
    collections::BTreeMap,
    path::{Path, PathBuf},
    process::Command,
};

use boon::{Compiler, Schemas, UrlLoader};
use clouddialect_contracts::{
    CatalogSnapshot, CatalogUrlLoader, ErrorCategory, schema::get_embedded_schema,
};
use serde_json::{Value, json};

const EVIDENCE: &str = "https://schemas.clouddialect.io/evidence-record/1.0.0/schema.json";
const CONTRACT: &str = "https://schemas.clouddialect.io/behavioral-contract/1.0.0/schema.json";
const SUPPORT: &str = "urn:clouddialect:test:support";
const META: &str = "https://json-schema.org/draft/2020-12/schema";
const DRAFT_7: &str = "http://json-schema.org/draft-07/schema";
const HOME: &str = "https://schemas.example.com/support.json";
const INDEX: &[u8] = include_bytes!("../../../catalog/index.json");
// Exact pinned Boon 0.6.1 STD_METAFILES plus its latest-draft alias.
const BUILTIN_PATHS: [&str; 20] = [
    "schema",
    "draft-04/schema",
    "draft-06/schema",
    "draft-07/schema",
    "draft/2019-09/schema",
    "draft/2019-09/meta/core",
    "draft/2019-09/meta/applicator",
    "draft/2019-09/meta/validation",
    "draft/2019-09/meta/meta-data",
    "draft/2019-09/meta/format",
    "draft/2019-09/meta/content",
    "draft/2020-12/schema",
    "draft/2020-12/meta/core",
    "draft/2020-12/meta/applicator",
    "draft/2020-12/meta/unevaluated",
    "draft/2020-12/meta/validation",
    "draft/2020-12/meta/meta-data",
    "draft/2020-12/meta/content",
    "draft/2020-12/meta/format-annotation",
    "draft/2020-12/meta/format-assertion",
];

fn parts() -> (Vec<u8>, BTreeMap<String, Vec<u8>>) {
    let files: [(&str, &[u8]); 6] = [
        (
            "extension-registry.json",
            include_bytes!("../../../catalog/extension-registry.json"),
        ),
        (
            "schemas/behavioral-contract/1.0/schema.json",
            include_bytes!("../../../catalog/schemas/behavioral-contract/1.0/schema.json"),
        ),
        (
            "schemas/evidence-record/1.0/schema.json",
            include_bytes!("../../../catalog/schemas/evidence-record/1.0/schema.json"),
        ),
        (
            "schemas/verification-result/1.0/schema.json",
            include_bytes!("../../../catalog/schemas/verification-result/1.0/schema.json"),
        ),
        (
            "schemas/catalog-index/1.0/schema.json",
            include_bytes!("../../../catalog/schemas/catalog-index/1.0/schema.json"),
        ),
        (
            "schemas/extension-registry/1.0/schema.json",
            include_bytes!("../../../catalog/schemas/extension-registry/1.0/schema.json"),
        ),
    ];
    (
        INDEX.to_vec(),
        files
            .into_iter()
            .map(|(p, b)| (p.to_owned(), b.to_vec()))
            .collect(),
    )
}

fn with_evidence_schema(schema: Value) -> CatalogSnapshot {
    let (index, mut material) = parts();
    material.insert(
        "schemas/evidence-record/1.0/schema.json".to_owned(),
        serde_json::to_vec(&schema).unwrap(),
    );
    CatalogSnapshot::from_parts(index, material).unwrap()
}

fn compile(
    snapshot: CatalogSnapshot,
    uri: &str,
    formats: bool,
) -> Result<(Schemas, boon::SchemaIndex), Box<boon::CompileError>> {
    let mut compiler = Compiler::new();
    compiler.use_loader(Box::new(CatalogUrlLoader::new(snapshot)));
    if formats {
        compiler.enable_format_assertions();
    }
    let mut schemas = Schemas::new();
    let root = compiler.compile(uri, &mut schemas)?;
    Ok((schemas, root))
}

#[test]
fn embedded_inventory_bytes_and_digest_match_all_explicit_material() {
    let (index, material) = parts();
    let explicit = CatalogSnapshot::from_parts(index, material.clone()).unwrap();
    let embedded = CatalogSnapshot::embedded().unwrap();
    assert_eq!(embedded.digest(), explicit.digest());
    let index: Value = serde_json::from_slice(INDEX).unwrap();
    for entry in index["schemas"].as_array().unwrap() {
        let uri = entry["schema_id"].as_str().unwrap();
        let expected = material[entry["catalog_path"].as_str().unwrap()].as_slice();
        assert!(!expected.is_empty());
        assert_eq!(embedded.schema_bytes(uri), Some(expected));
        let static_bytes: &'static [u8] = get_embedded_schema(uri).unwrap();
        assert_eq!(static_bytes, expected);
    }
    assert!(embedded.schema_bytes("extension-registry.json").is_none());
}

#[test]
fn actual_boon_adapter_returns_only_the_owned_snapshot_values() {
    let schema = json!({"$id":EVIDENCE,"type":"null","title":"explicit caller bytes"});
    let snapshot = with_evidence_schema(schema.clone());
    let loader = CatalogUrlLoader::new(snapshot.clone());
    assert_eq!(loader.load(EVIDENCE).unwrap(), schema);
    assert_eq!(
        snapshot.schema_bytes(EVIDENCE).unwrap(),
        serde_json::to_vec(&schema).unwrap()
    );
    assert_ne!(
        loader.load(EVIDENCE).unwrap(),
        serde_json::from_slice::<Value>(get_embedded_schema(EVIDENCE).unwrap()).unwrap()
    );
    let (schemas, root) = compile(snapshot, EVIDENCE, true).unwrap();
    assert!(schemas.validate(&Value::Null, root).is_ok());
    assert!(schemas.validate(&json!({}), root).is_err());
}

#[test]
fn unknown_uri_errors_include_exact_uri_without_prefix_or_file_fallback() {
    let loader = CatalogUrlLoader::new(CatalogSnapshot::embedded().unwrap());
    for uri in [
        "file:///tmp/unlisted-schema.json",
        "http://127.0.0.1:9/unlisted-schema",
        "https://schemas.clouddialect.io/unknown/1.0.0/schema.json",
        "https://schemas.clouddialect.io/evidence-record/1.0.0/schema.json#field",
        "https://schemas.clouddialect.io/evidence-record/1.0.0/schema.json?query",
        "https://schemas.clouddialect.io/evidence-record/1.0.0/schema.json/extra",
        "schemas/evidence-record/1.0/schema.json",
        "../catalog/index.json",
        META,
    ] {
        let error = loader.load(uri).unwrap_err().to_string();
        assert!(error.contains(uri), "{error}");
        assert!(get_embedded_schema(uri).is_none(), "{uri}");
    }
    // Standard meta-schemas are the pinned engine's built-ins, not a catalog allowlist exception.
}

#[test]
fn pinned_engine_compiles_all_embedded_schemas_and_validates_real_catalog_documents() {
    let index: Value = serde_json::from_slice(INDEX).unwrap();
    for entry in index["schemas"].as_array().unwrap() {
        let uri = entry["schema_id"].as_str().unwrap();
        let (schemas, root) = compile(CatalogSnapshot::embedded().unwrap(), uri, true).unwrap();
        if entry["document_type"] == "catalog-index" {
            assert!(schemas.validate(&index, root).is_ok());
            assert!(schemas.validate(&json!({}), root).is_err());
        } else if entry["document_type"] == "extension-registry" {
            let registry: Value =
                serde_json::from_slice(include_bytes!("../../../catalog/extension-registry.json"))
                    .unwrap();
            assert!(schemas.validate(&registry, root).is_ok());
            assert!(schemas.validate(&json!({}), root).is_err());
        }
    }
    for scheme in ["http", "https"] {
        for path in BUILTIN_PATHS {
            let uri = format!("{scheme}://json-schema.org/{path}");
            compile(CatalogSnapshot::embedded().unwrap(), &uri, true).unwrap();
        }
    }
}

#[test]
fn indexed_support_resources_and_local_fragments_use_actual_adapter() {
    let (index, mut material) = parts();
    let mut index: Value = serde_json::from_slice(&index).unwrap();
    index["resolver_resources"] =
        json!([{"schema_id":SUPPORT,"catalog_path":"support/string.json"}]);
    material.insert("support/string.json".to_owned(), serde_json::to_vec(&json!({"$id":SUPPORT,"$schema":META,"$defs":{"inner":{"type":"string","minLength":2}},"$ref":"#/$defs/inner"})).unwrap());
    material.insert(
        "schemas/evidence-record/1.0/schema.json".to_owned(),
        serde_json::to_vec(&json!({"$id":EVIDENCE,"$schema":META,"$ref":SUPPORT})).unwrap(),
    );
    // Even schema-looking unindexed material cannot acquire a resolver mapping.
    material.insert(
        "support/unlisted.json".to_owned(),
        br#"{"$id":"urn:unlisted","type":"null"}"#.to_vec(),
    );
    let snapshot =
        CatalogSnapshot::from_parts(serde_json::to_vec(&index).unwrap(), material).unwrap();
    let loader = CatalogUrlLoader::new(snapshot.clone());
    assert!(loader.load(SUPPORT).is_ok());
    assert!(loader.load("urn:unlisted").is_err());
    assert!(loader.load("support/unlisted.json").is_err());
    let (schemas, root) = compile(snapshot, EVIDENCE, true).unwrap();
    assert!(schemas.validate(&json!("ok"), root).is_ok());
    assert!(schemas.validate(&json!("x"), root).is_err());
    assert!(schemas.validate(&json!(1), root).is_err());
}

#[test]
fn format_assertions_are_an_explicit_compiler_setting_not_a_loader_claim() {
    let snapshot = with_evidence_schema(
        json!({"$id":EVIDENCE,"$schema":META,"type":"string","format":"date"}),
    );
    let (schemas, root) = compile(snapshot.clone(), EVIDENCE, false).unwrap();
    assert!(schemas.validate(&json!("not-a-date"), root).is_ok());
    let (schemas, root) = compile(snapshot, EVIDENCE, true).unwrap();
    assert!(schemas.validate(&json!("2024-02-29"), root).is_ok());
    for invalid in ["not-a-date", "2023-02-29", "2024-13-01"] {
        assert!(
            schemas.validate(&json!(invalid), root).is_err(),
            "{invalid}"
        );
    }
}

#[test]
fn unresolved_references_and_unknown_meta_schemas_fail_closed_in_real_compiler() {
    for uri in [
        "file:///tmp/never-open-schema.json",
        "http://127.0.0.1:9/no-schema",
        "https://schemas.clouddialect.io/unknown/schema.json",
    ] {
        for keyword in ["$ref", "$schema"] {
            let mut schema = json!({"$id":EVIDENCE,"$schema":META});
            schema[keyword] = json!(uri);
            let error = compile(with_evidence_schema(schema), EVIDENCE, true)
                .err()
                .expect("unlisted URI must fail");
            assert!(format!("{error:#}").contains(uri), "{error:#}");
        }
    }
}

#[test]
fn malformed_material_and_invalid_schema_are_not_successful_validation() {
    let (index, mut material) = parts();
    material.insert(
        "schemas/evidence-record/1.0/schema.json".to_owned(),
        b"{secret-invalid-json".to_vec(),
    );
    let error = CatalogSnapshot::from_parts(index, material).unwrap_err();
    assert!(!error.description.contains("secret-invalid-json"));
    // Inventory-valid JSON is not proof that the schema itself compiles.
    let snapshot = with_evidence_schema(json!({"$id":EVIDENCE,"type":42}));
    assert!(compile(snapshot, EVIDENCE, true).is_err());
}

#[test]
fn hostile_ambient_catalog_overrides_do_not_select_any_runtime_material() {
    const CHILD: &str = "CLOUDDIALECT_TEST_CATALOG_CHILD";
    if std::env::var_os(CHILD).is_some() {
        let (index, material) = parts();
        let expected = CatalogSnapshot::from_parts(index, material).unwrap();
        assert_eq!(
            CatalogSnapshot::embedded().unwrap().digest(),
            expected.digest()
        );
        let loader = CatalogUrlLoader::new(expected);
        assert_eq!(
            loader.load(EVIDENCE).unwrap(),
            serde_json::from_slice::<Value>(get_embedded_schema(EVIDENCE).unwrap()).unwrap()
        );
        compile(CatalogSnapshot::embedded().unwrap(), EVIDENCE, true).unwrap();
        return;
    }
    // Fresh processes avoid unsafe process-global environment mutation in Rust 2024.
    for value in [
        "/tmp/no-approved-catalog",
        "https://untrusted.invalid/catalog",
    ] {
        let output = Command::new(std::env::current_exe().unwrap())
            .args([
                "--exact",
                "hostile_ambient_catalog_overrides_do_not_select_any_runtime_material",
                "--nocapture",
            ])
            .env(CHILD, "1")
            .env("CLOUDDIALECT_SCHEMA_CATALOG", value)
            .env("CLOUDDIALECT_CATALOG_DIR", value)
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "{}\n{}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        );
        assert!(String::from_utf8_lossy(&output.stdout).contains("1 passed"));
    }
    // This is deterministic library evidence, not approved native zero-network qualification.
}

/// P0-D: validation reads only the caller's snapshot. These are the names through which std
/// reaches a network, a variable, a process or a file. Dependencies are outside this check.
#[test]
fn library_code_names_no_network_environment_process_or_file_api() {
    fn sources(directory: &Path) -> Vec<PathBuf> {
        let paths = std::fs::read_dir(directory)
            .unwrap()
            .map(|entry| entry.unwrap().path());
        paths
            .flat_map(|path| match path.is_dir() {
                true => sources(&path),
                false => vec![path],
            })
            .collect()
    }
    let files = sources(&Path::new(env!("CARGO_MANIFEST_DIR")).join("src"));
    assert!(files.iter().any(|file| file.ends_with("schema/loader.rs")));
    for file in files {
        let text = std::fs::read_to_string(&file).unwrap();
        for word in text.split(|c: char| !c.is_alphanumeric() && c != '_') {
            let banned = [
                "net", "env", "process", "fs", "Path", "PathBuf", "os", "unsafe", "extern",
            ];
            assert!(!banned.contains(&word), "{} names {word}", file.display());
        }
    }
}

/// The bundled catalog with more schemas, each given as its address and its text.
fn with_support(
    schemas: &[(&str, &str)],
) -> Result<CatalogSnapshot, clouddialect_contracts::ValidatorError> {
    let (index, mut material) = parts();
    let mut index: Value = serde_json::from_slice(&index).unwrap();
    let mut resources = Vec::new();
    for (number, (uri, text)) in schemas.iter().enumerate() {
        let path = format!("support/{number}.json");
        resources.push(json!({"schema_id": uri, "catalog_path": path}));
        material.insert(path, text.as_bytes().to_vec());
    }
    index["resolver_resources"] = json!(resources);
    CatalogSnapshot::from_parts(serde_json::to_vec(&index).unwrap(), material)
}

fn false_support(uri: &str) -> Result<CatalogSnapshot, clouddialect_contracts::ValidatorError> {
    with_support(&[(uri, "false")])
}

#[test]
fn support_mappings_cannot_claim_any_pinned_engine_builtin_resource() {
    for scheme in ["http", "https"] {
        for path in BUILTIN_PATHS {
            let uri = format!("{scheme}://json-schema.org/{path}");
            let result = false_support(&uri);
            if let Ok(snapshot) = &result {
                // Real-engine RED characterization: direct adapter says false,
                // while Boon silently substitutes its built-in meta-schema.
                assert_eq!(
                    CatalogUrlLoader::new(snapshot.clone()).load(&uri).unwrap(),
                    json!(false)
                );
                let (schemas, root) = compile(snapshot.clone(), &uri, true).unwrap();
                assert!(schemas.validate(&json!({}), root).is_ok());
            }
            let error = result
                .map(|_| ())
                .expect_err("built-in byte substitution must be rejected at admission");
            assert!(
                error.description.contains("exact external resource"),
                "{error:?}"
            );
        }
    }
}

#[test]
fn normalized_builtin_aliases_and_fragment_resource_identifiers_are_rejected() {
    for uri in [
        "HTTPS://JSON-SCHEMA.ORG:443/draft/2020-12/schema",
        "http://json-schema.org:80/draft/2020-12/meta/core",
        "https://json-schema.org/draft/2020-12/other/../schema",
        "https://json-schema.org/schema#",
        "https://json-schema.org/schema#/$defs/missing",
        "urn:clouddialect:test:support#fragment",
        // The engine takes these for other addresses.
        "https://json-schema.org/draft/2020%2D12/schema",
        "https://json-schema.org/draft-07/Schema",
        "https://json-schema.org/schema?",
    ] {
        assert!(false_support(uri).is_err(), "{uri}");
    }
}

#[test]
fn ordinary_same_host_resources_are_not_rejected_by_a_host_prefix_rule() {
    for uri in [
        "https://json-schema.org/not-a-builtin",
        "https://json-schema.org/draft/2020-12/schema?owned-support",
    ] {
        let snapshot = false_support(uri).unwrap();
        let (schemas, root) = compile(snapshot, uri, true).unwrap();
        assert!(schemas.validate(&json!({}), root).is_err());
    }
}

#[test]
fn nested_resource_ids_cannot_shadow_indexed_application_or_support_material() {
    let verification = "https://schemas.clouddialect.io/verification-result/1.0.0/schema.json";
    let support = "https://schemas.clouddialect.io/support/string.json";
    for nested_id in [
        verification,
        "../../verification-result/1.0.0/schema.json",
        "HTTPS://SCHEMAS.CLOUDDIALECT.IO:443/verification-result/1.0.0/schema.json",
        support,
        "../../support/other/../string.json",
    ] {
        let (index, mut material) = parts();
        let mut index: Value = serde_json::from_slice(&index).unwrap();
        index["resolver_resources"] =
            json!([{"schema_id":support,"catalog_path":"support/false.json"}]);
        material.insert("support/false.json".to_owned(), b"false".to_vec());
        material.insert(
            "schemas/evidence-record/1.0/schema.json".to_owned(),
            serde_json::to_vec(&json!({
                "$id": EVIDENCE,
                "$schema": META,
                "$defs": {"shadow": {"$id": nested_id, "type": "object"}},
                "$ref": if nested_id.contains("support") { support } else { verification }
            }))
            .unwrap(),
        );
        let error = CatalogSnapshot::from_parts(serde_json::to_vec(&index).unwrap(), material)
            .map(|_| ())
            .expect_err("nested resource must not replace independently indexed material");
        assert!(
            error.description.contains("resource identity"),
            "{nested_id}: {error:?}"
        );
    }
}

#[test]
fn nested_resource_ids_cannot_shadow_a_dialect_that_the_engine_has_built_in() {
    for scheme in ["http", "https"] {
        for path in BUILTIN_PATHS {
            let uri = format!("{scheme}://json-schema.org/{path}");
            let (index, mut material) = parts();
            material.insert(
                "schemas/evidence-record/1.0/schema.json".to_owned(),
                serde_json::to_vec(&json!({
                    "$id": EVIDENCE,
                    "$schema": META,
                    "$defs": {"shadow": {"$id": uri, "type": "null"}},
                    "$ref": uri,
                }))
                .unwrap(),
            );
            let error = CatalogSnapshot::from_parts(index, material)
                .map(|_| ())
                .expect_err("a dialect must keep its meaning inside every catalog schema");
            assert!(
                error.description.contains("resource identity"),
                "{uri}: {error:?}"
            );
        }
    }
}

/// The pinned engine stops at the first problem, and it reads the members of a schema in random
/// order.
#[test]
fn an_unreadable_or_repeated_name_cannot_hide_a_shadowing_resource_id() {
    for (dialect, broken) in [
        (META, json!({"x": {"$anchor": "a"}, "y": {"$anchor": "a"}})),
        (META, json!({"x": {"$id": "x"}, "y": {"$id": "x"}})),
        (META, json!({"x": {"$id": "http://["}})),
        (DRAFT_7, json!({"x": {"$id": "#%FF"}})),
    ] {
        for claim in [CONTRACT, META] {
            let mut schemas = broken.clone();
            schemas["claim"] = json!({"$id": claim});
            let schema = json!({"$schema": dialect, "definitions": schemas}).to_string();
            let error = with_support(&[(HOME, &schema)])
                .map(|_| ())
                .expect_err(claim);
            assert!(
                error.description.contains("resource identity"),
                "{schema}: {error:?}"
            );
        }
    }
}

/// `serde_json::Value` puts the JSON in the text of such a member in place of the object around it.
/// The engine would find names there that nobody else sees.
#[test]
fn no_catalog_file_can_hide_json_in_a_member_that_serde_json_replaces() {
    let hidden = |json: Value| json!({"$serde_json::private::RawValue": json.to_string()});
    let claim = json!({"$id": EVIDENCE});
    let mut index: Value = serde_json::from_slice(INDEX).unwrap();
    index["acme:custom"] = hidden(json!(1));
    let index = index.to_string();
    let schemas = [
        hidden(json!({"$id": HOME})),
        json!({"$id": HOME, "$ref": EVIDENCE, "$defs": {"a": hidden(claim)}}),
        json!({"$id": HOME, "const": hidden(json!(1))}),
    ];
    let schemas = schemas.map(|schema| schema.to_string());
    let escaped = |text: &str| text.replace("$serde", "\\u0024serde");
    let mut results = vec![
        CatalogSnapshot::from_parts(escaped(&index).into_bytes(), parts().1),
        CatalogSnapshot::from_parts(index.into_bytes(), parts().1),
    ];
    for schema in &schemas {
        results.push(with_support(&[(HOME, &escaped(schema))]));
        results.push(with_support(&[(HOME, schema)]));
    }
    for (number, result) in results.into_iter().enumerate() {
        let error = result.map(|_| ()).expect_err(&number.to_string());
        assert_eq!(error.category, ErrorCategory::Unparseable, "{number}");
        assert!(error.byte_offset.is_some_and(|offset| offset > 0));
    }
}

/// docs/compatibility-policy.md gives one set of rules for every schema that a validator can see.
#[test]
fn a_catalog_schema_keeps_the_rules_of_a_contract_field() {
    let refused = |uri: &str, schema: &str, reason: &str| {
        let error = with_support(&[(uri, schema)])
            .map(|_| ())
            .expect_err(schema);
        assert!(error.description.contains("resource identity"), "{error:?}");
        assert!(error.description.contains(uri), "{error:?}");
        assert!(error.description.contains(reason), "{schema}: {error:?}");
    };
    let claim = |id: &str| json!({"$id": HOME, "$defs": {"a": {"$id": id}}}).to_string();
    for (id, reason) in [
        (EVIDENCE.replace("schema.json", "Schema.json"), "belongs to"),
        (META.replace("2020-12", "2020%2D12"), "belongs to"),
        (HOME.to_owned(), "belongs to"),
        (HOME.replace("support", "SUPPORT"), "belongs to"),
        ("%73upport.json".to_owned(), "belongs to"),
        ("https://example.com/b/../a".to_owned(), "must be written"),
        ("https://example.com:99999/".to_owned(), "is not an address"),
        (format!("https://example.com/{}", "a".repeat(500)), "512"),
    ] {
        refused(HOME, &claim(&id), reason);
    }
    let twice = |one: &str, other: &str| format!(r#"{{"$defs":{{"a":{one},"b":{other}}}}}"#);
    for (schema, reason) in [
        (twice(r#"{"$id":"b"}"#, r#"{"$id":"%62"}"#), "belongs to"),
        (
            twice(r#"{"$anchor":"n"}"#, r#"{"$dynamicAnchor":"n"}"#),
            "already names",
        ),
        (
            twice(r#"{"$anchor":""}"#, r#"{"$anchor":""}"#),
            "already names",
        ),
        (twice(r#"{"$id":"b","$id":"c"}"#, "{}"), "more than one $id"),
        (
            format!(r#"{{"$schema":"{META}","$schema":"{META}"}}"#),
            "more than one $schema",
        ),
        // A repeated member does not hide what stands in its first copy.
        (
            format!(r#"{{"not":{{"$id":"{EVIDENCE}"}},"not":{{}}}}"#),
            "belongs to",
        ),
    ] {
        refused(HOME, &schema, reason);
    }
    // Nothing completes a relative address inside one that is not on the web.
    let relative = json!({"$defs": {"a": {"$id": "b"}}}).to_string();
    refused(SUPPORT, &relative, "relative address");
    with_support(&[(HOME, &relative)]).unwrap();
}

/// Draft 4 calls the keyword `id`. A schema can name that draft through other schemas.
#[test]
fn a_draft_4_schema_gives_its_addresses_with_id() {
    let draft_4 = "http://json-schema.org/draft-04/schema";
    let [custom, further] = ["https://example.com/custom", "https://example.com/further"];
    let extends = |uri: &str| json!({"$schema": uri}).to_string();
    let admits = |dialect: &str, keyword: &str| {
        let schema = json!({"$schema": dialect, "definitions": {"a": {keyword: EVIDENCE}}});
        with_support(&[
            (HOME, &schema.to_string()),
            (custom, &extends(&format!("{draft_4}#"))),
            (further, &extends(custom)),
        ])
        .is_ok()
    };
    for dialect in [
        draft_4,
        "https://json-schema.org/draft-04/schema#",
        "http://json-schema.org/draft-04/schema#/",
        custom,
        further,
    ] {
        assert!(!admits(dialect, "id"), "{dialect}");
        assert!(admits(dialect, "$id"), "{dialect}");
    }
    // The newest draft counts where none is known. The engine cannot use such a schema.
    for dialect in [DRAFT_7, META, "urn:unlisted"] {
        assert!(admits(dialect, "id"), "{dialect}");
        assert!(!admits(dialect, "$id"), "{dialect}");
    }
    // The engine would find this Draft 4 schema, where only `id` counts.
    for respelled in [
        "HTTPS://example.com/custom",
        "https://JSON-schema.org/draft-04/schema",
    ] {
        assert!(!admits(respelled, "title"), "{respelled}");
    }
    // Draft 4 does not read `$id`, but other readers would keep different copies of it.
    let twice = format!(r#"{{"$schema":"{draft_4}","$id":"other","$id":"{HOME}"}}"#);
    assert!(with_support(&[(HOME, &twice)]).is_err());
}

/// The engine reads a name under an unknown keyword only after a reference has led there, and up to
/// Draft 7 it reads none beside a `$ref`. Other readers may see it or count from it.
/// src/schema/resources/tests.rs tries this with every keyword.
#[test]
fn a_name_in_a_catalog_schema_stands_where_its_own_draft_reads_it() {
    for (draft, id, later) in [
        ("draft-04", "id", "contains"),
        ("draft-06", "$id", "if"),
        ("draft-07", "$id", "unevaluatedItems"),
        ("draft/2019-09", "$id", "prefixItems"),
    ] {
        let admit = |keyword: &str, schema: Value| {
            let schema = if keyword == "prefixItems" {
                json!([schema])
            } else {
                schema
            };
            let dialect = format!("http://json-schema.org/{draft}/schema#");
            let text = json!({"$schema": dialect, keyword: schema}).to_string();
            with_support(&[(HOME, &text)]).map_err(|error| error.description)
        };
        // Without a name there, the keyword means nothing and does no harm.
        admit(later, json!({"not": {"$ref": "#/not"}})).unwrap();
        for (name, value) in [
            (id, "a"),
            (id, "#a"),
            ("$anchor", "a"),
            ("$dynamicAnchor", "a"),
        ] {
            let error = admit(later, json!({"not": {name: value}})).map(|_| ());
            let reason = format!("{draft}, which counts here, does not read {name} {value:?}");
            assert!(
                error.as_ref().is_err_and(|error| error.contains(&reason)),
                "{error:?}"
            );
        }
        for name in ["a", "#a"].map(|value| json!({id: value, "$ref": "#"})) {
            let beside = admit("not", name.clone()).is_ok();
            assert_eq!(
                beside,
                draft == "draft/2019-09" && name[id] == "a",
                "{draft} {name}"
            );
        }
        // The address of the whole schema is known without its `$id`.
        let dialect = format!("http://json-schema.org/{draft}/schema#");
        let text = json!({"$schema": dialect, id: HOME, "$ref": "#/not", "not": {}}).to_string();
        with_support(&[(HOME, &text)]).unwrap();
    }
}

/// The engine takes any place for a schema once a reference leads there. Its addresses then depend
/// on the order in which the engine meets the references, and that order is random.
#[test]
fn a_reference_in_a_catalog_schema_ends_where_a_keyword_puts_a_schema() {
    let refers = |keyword: &str, reference: &str| {
        let schema = json!({
            "$id": HOME,
            "not": {keyword: reference},
            "$defs": {"a": {"default": {}}},
            "components": {"a": {}},
        });
        with_support(&[(HOME, &schema.to_string())]).map_err(|error| error.description)
    };
    let evidence = format!("{EVIDENCE}#/patternProperties");
    let [deepest, too_deep, far_too_deep] =
        [128, 129, 200_000].map(|steps| format!("#{}", "/not".repeat(steps)));
    for reference in [
        "#/components/a",
        "#/%63omponents/a",
        "#%2Fcomponents/a",
        "#/components/missing",
        "support.json#/components/a",
        "#/$defs/a/default",
        "#/$defs",
        &evidence,
        &too_deep,
        &far_too_deep,
    ] {
        for keyword in ["$ref", "$dynamicRef", "$recursiveRef"] {
            let error = refers(keyword, reference).map(|_| ()).unwrap_err();
            assert!(error.contains(&format!("{reference:?}")), "{error}");
            assert!(error.contains(HOME), "{error}");
        }
    }
    // Whether it leads anywhere only shows when the engine uses the schema.
    for reference in [
        "#/$defs/a",
        "#/%24defs/a",
        "#/$defs/missing",
        "#missing",
        "https://unlisted.invalid/schema.json#/$defs/a",
        &deepest,
    ] {
        refers("$ref", reference).unwrap();
    }
    // Here an anchor, an address and a reference that leads nowhere compete for the first error.
    for hidden in [json!({"$id": EVIDENCE}), json!({"$dynamicAnchor": "x"})] {
        let schema = json!({
            "$id": HOME,
            "$defs": {
                "x": {"$dynamicAnchor": "x", "$ref": "#/components/a"},
                "y": {"$dynamicAnchor": "y", "$ref": "#/$defs/z"},
                "z": {"$ref": "#missing"},
            },
            "components": {"a": hidden},
        })
        .to_string();
        for _ in 0..20 {
            assert!(with_support(&[(HOME, &schema)]).is_err(), "{schema}");
        }
    }
}

/// Admission judges a JSON Pointer by its text. So no value may stand where the text promises a
/// schema, unless a keyword puts it there. src/schema/resources/tests.rs tries every keyword.
#[test]
fn no_value_in_a_catalog_schema_only_looks_like_a_schema_to_a_json_pointer() {
    // The engine used to find the hidden address in about 6 of 10 attempts.
    let hidden = "https://example.com/hidden";
    let schema = json!({
        "$id": HOME,
        "$defs": {
            "a": {"$dynamicAnchor": "a", "$ref": "#/items/0"},
            "b": {"$dynamicAnchor": "b", "$ref": "#/$defs/c"},
            "c": {"$ref": "#/$defs/d"},
            "d": {"$ref": hidden},
        },
        "items": {"0": {"$ref": "#/foo"}},
        "foo": {"$id": hidden},
    });
    let error = with_support(&[(HOME, &schema.to_string())]).map(|_| ());
    let error = error.unwrap_err().description;
    assert!(error.contains(HOME) && error.contains("items"), "{error}");

    for (admitted, schema) in [
        (false, json!({"$defs": [{}]})),
        (false, json!({"properties": [true]})),
        (false, json!({"allOf": {"0": {}}})),
        (false, json!({"prefixItems": {"a": {}, "17": {}}})),
        (false, json!({"not": {"items": {"0": {}}}})),
        // No text of a JSON Pointer that is admitted leads into these.
        (true, json!({"$defs": []})),
        (
            true,
            json!({"allOf": {"a": {}, "01": {}, "+1": {}, "-": {}}}),
        ),
        (true, json!({"items": {"a": {}, "01": {}}})),
        (true, json!({"items": [{}], "$defs": {"0": {}}})),
        (
            true,
            json!({"const": {"items": {"0": {}}}, "components": {"items": {"0": {}}}}),
        ),
        (
            true,
            json!({"dependencies": {"a": ["b"]}, "properties": 5, "allOf": "x"}),
        ),
    ] {
        let text = schema.to_string();
        assert_eq!(with_support(&[(HOME, &text)]).is_ok(), admitted, "{text}");
    }
    // A repeated member hides no such value.
    let twice = r#"{"items":{"0":{}},"items":{}}"#;
    assert!(with_support(&[(HOME, twice)]).is_err());
}

/// The engine calls itself for each step, so it used to overflow the stack.
#[test]
fn a_catalog_schema_names_its_draft_in_at_most_16_steps() {
    let address = |step: usize| format!("https://example.com/{step}");
    let admits = |steps: usize, last: &str| {
        let chain: Vec<_> = (1..steps)
            .map(|step| {
                let next = if step + 1 == steps {
                    last.to_owned()
                } else {
                    address(step + 1)
                };
                (address(step), json!({"$schema": next}).to_string())
            })
            .collect();
        let first = if steps == 1 {
            last.to_owned()
        } else {
            address(1)
        };
        let schema = json!({"$schema": first, "not": {"$id": SUPPORT}}).to_string();
        let mut schemas: Vec<_> = chain.iter().map(|(uri, text)| (&**uri, &**text)).collect();
        schemas.extend([(HOME, &*schema), (SUPPORT, "true")]);
        with_support(&schemas)
            .map(|_| ())
            .map_err(|error| error.description)
    };
    // Only Draft 4 ignores this `$id`, which belongs to another schema.
    let draft_4 = "http://json-schema.org/draft-04/schema";
    for steps in [1, 2, 3, 4, 15, 16] {
        assert_eq!(admits(steps, draft_4), Ok(()), "{steps}");
        assert!(
            admits(steps, DRAFT_7).unwrap_err().contains("belongs to"),
            "{steps}"
        );
    }
    for steps in [17, 5000] {
        let error = admits(steps, draft_4).unwrap_err();
        assert!(error.contains("16 steps"), "{steps}: {error}");
    }
    // Nor does a circle lead to a draft.
    for (first, second) in [
        (HOME, "true"),
        (SUPPORT, &*json!({"$schema": HOME}).to_string()),
    ] {
        let schema = json!({"$schema": first}).to_string();
        let error = with_support(&[(HOME, &schema), (SUPPORT, second)]).map(|_| ());
        assert!(
            error.unwrap_err().description.contains("16 steps"),
            "{first}"
        );
    }
}

/// An anchor that only some implementations find would make a reference to it ambiguous.
#[test]
fn an_anchor_in_a_catalog_schema_has_a_form_that_its_own_draft_knows() {
    let drafts = [
        "draft-04",
        "draft-06",
        "draft-07",
        "draft/2019-09",
        "draft/2020-12",
    ];
    for (form, known) in [
        (json!({"id": "#a"}), &drafts[..1]),
        (json!({"$id": "#a"}), &drafts[1..3]),
        (json!({"$id": "https://example.com/a#a"}), &drafts[1..3]),
        (json!({"$anchor": "a"}), &drafts[3..]),
        (json!({"$dynamicAnchor": "a"}), &drafts[4..]),
    ] {
        for draft in drafts {
            let schema = json!({
                "$schema": format!("http://json-schema.org/{draft}/schema"),
                "not": form,
            });
            let admitted = with_support(&[(HOME, &schema.to_string())]).map(|_| ());
            // Draft 4 has no `$id` and the others no `id`, so there it is no name at all.
            let is_name = form.get("$anchor").or(form.get("$dynamicAnchor")).is_some()
                || form.get("id").is_some() == (draft == drafts[0]);
            let expected = known.contains(&draft) || !is_name;
            assert_eq!(admitted.is_ok(), expected, "{schema}: {admitted:?}");
            if let Err(error) = admitted {
                let reason = format!("{draft}, which counts here, does not read ");
                assert!(error.description.contains(&reason), "{error:?}");
            }
        }
    }
}

/// The index gives a catalog schema its address. Another one at its top would be a second.
#[test]
fn a_catalog_schema_has_the_address_of_the_index() {
    let draft_4 = "http://json-schema.org/draft-04/schema";
    let admits = |dialect: &str, keyword: &str, address: &str| {
        let schema = json!({"$schema": dialect, keyword: address}).to_string();
        with_support(&[(HOME, &schema)]).is_ok()
    };
    for (dialect, keyword) in [
        (draft_4, "id"),
        (draft_4, "$id"),
        (DRAFT_7, "$id"),
        (META, "$id"),
    ] {
        assert!(admits(dialect, keyword, HOME), "{dialect} {keyword}");
        for other in [
            &format!("{HOME}#a"),
            "https://example.com/a",
            "support.json",
            "#",
            "",
            "#a",
            SUPPORT,
        ] {
            assert!(
                !admits(dialect, keyword, other),
                "{dialect} {keyword} {other}"
            );
        }
    }
    assert!(admits(DRAFT_7, "id", "support.json"));

    // The limit of 512 bytes counts for it as well.
    for (length, admitted) in [(512, true), (513, false)] {
        let address = format!("https://example.com/{}", "a".repeat(length - 20));
        assert_eq!(false_support(&address).is_ok(), admitted, "{length}");
    }
}

#[test]
fn nonconflicting_bundles_and_schema_looking_instance_data_remain_supported() {
    let (index, mut material) = parts();
    let mut index: Value = serde_json::from_slice(&index).unwrap();
    index["resolver_resources"] =
        json!([{"schema_id":SUPPORT,"catalog_path":"support/false.json"}]);
    material.insert("support/false.json".to_owned(), b"false".to_vec());
    let example = json!({"$id": SUPPORT, "type": "string"});
    material.insert(
        "schemas/evidence-record/1.0/schema.json".to_owned(),
        serde_json::to_vec(&json!({
            "$id": EVIDENCE,
            "$schema": META,
            "$defs": {"local": {"$id": "bundled.json", "const": example}},
            "examples": [{"$id": SUPPORT}],
            "$ref": "bundled.json"
        }))
        .unwrap(),
    );
    let snapshot =
        CatalogSnapshot::from_parts(serde_json::to_vec(&index).unwrap(), material).unwrap();
    let (schemas, root) = compile(snapshot, EVIDENCE, true).unwrap();
    assert!(schemas.validate(&example, root).is_ok());
    assert!(schemas.validate(&json!({}), root).is_err());
}

#[test]
fn collision_probe_uses_pinned_engine_drafts_and_admitted_custom_meta_schemas() {
    let custom_meta = "urn:clouddialect:test:custom-meta";
    for (draft, id_keyword) in [
        ("http://json-schema.org/draft-04/schema", "id"),
        ("http://json-schema.org/draft-06/schema", "$id"),
        ("http://json-schema.org/draft-07/schema", "$id"),
        ("https://json-schema.org/draft/2019-09/schema", "$id"),
        (META, "$id"),
        (custom_meta, "$id"),
    ] {
        let (index, mut material) = parts();
        let mut index: Value = serde_json::from_slice(&index).unwrap();
        index["resolver_resources"] = json!([
            {"schema_id": SUPPORT, "catalog_path": "support/false.json"},
            {"schema_id": custom_meta, "catalog_path": "support/meta.json"}
        ]);
        material.insert("support/false.json".to_owned(), b"false".to_vec());
        material.insert(
            "support/meta.json".to_owned(),
            serde_json::to_vec(&json!({"$id": custom_meta, "$schema": META})).unwrap(),
        );
        let mut shadow = json!({"type": "object"});
        shadow[id_keyword] = json!(SUPPORT);
        material.insert(
            "schemas/evidence-record/1.0/schema.json".to_owned(),
            serde_json::to_vec(&json!({
                "$id": EVIDENCE,
                "$schema": draft,
                "definitions": {"shadow": shadow},
                "$ref": SUPPORT
            }))
            .unwrap(),
        );
        assert!(
            CatalogSnapshot::from_parts(serde_json::to_vec(&index).unwrap(), material).is_err(),
            "{draft}"
        );
    }
}

#[test]
fn indexed_support_roots_cannot_shadow_application_material() {
    let (index, mut material) = parts();
    let mut index: Value = serde_json::from_slice(&index).unwrap();
    index["resolver_resources"] =
        json!([{"schema_id": SUPPORT, "catalog_path": "support/root.json"}]);
    material.insert(
        "support/root.json".to_owned(),
        serde_json::to_vec(&json!({
            "$id": SUPPORT,
            "$schema": META,
            "$defs": {"shadow": {"$id": EVIDENCE, "type": "null"}}
        }))
        .unwrap(),
    );
    assert!(CatalogSnapshot::from_parts(serde_json::to_vec(&index).unwrap(), material).is_err());
}

#[test]
fn draft4_ignores_dollar_id_instead_of_treating_it_as_a_resource() {
    let (index, mut material) = parts();
    let mut index: Value = serde_json::from_slice(&index).unwrap();
    index["resolver_resources"] =
        json!([{"schema_id": SUPPORT, "catalog_path": "support/false.json"}]);
    material.insert("support/false.json".to_owned(), b"false".to_vec());
    material.insert(
        "schemas/evidence-record/1.0/schema.json".to_owned(),
        serde_json::to_vec(&json!({
            "$id": EVIDENCE,
            "$schema": "http://json-schema.org/draft-04/schema",
            "definitions": {"data": {"$id": SUPPORT}},
            "type": "null"
        }))
        .unwrap(),
    );
    let snapshot =
        CatalogSnapshot::from_parts(serde_json::to_vec(&index).unwrap(), material).unwrap();
    let (schemas, root) = compile(snapshot, EVIDENCE, true).unwrap();
    assert!(schemas.validate(&Value::Null, root).is_ok());
    assert!(schemas.validate(&json!({}), root).is_err());
}
