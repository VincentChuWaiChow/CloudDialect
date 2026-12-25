mod support;

use clouddialect_contracts::schema::CatalogIndex;
use serde_json::{Value, json};
use std::{collections::BTreeMap, path::Path};
use support::SchemaHarness;

fn parts() -> (Value, BTreeMap<String, Vec<u8>>) {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../catalog");
    let index: Value =
        serde_json::from_slice(&std::fs::read(root.join("index.json")).unwrap()).unwrap();
    let material = index["schemas"]
        .as_array()
        .unwrap()
        .iter()
        .map(|entry| {
            let path = entry["catalog_path"].as_str().unwrap().to_owned();
            let bytes = std::fs::read(root.join(&path)).unwrap();
            (path, bytes)
        })
        .collect();
    (index, material)
}

fn admit(
    index: &Value,
    material: &BTreeMap<String, Vec<u8>>,
) -> Result<CatalogIndex, clouddialect_contracts::ValidatorError> {
    CatalogIndex::from_parts(&serde_json::to_vec(index).unwrap(), material)
}

#[test]
fn delivered_inventory_contains_all_five_kinds_and_its_own_schema() {
    let (index, material) = parts();
    let admitted = admit(&index, &material).unwrap();
    assert_eq!(admitted.format_version, "1.0.0");
    assert_eq!(admitted.schemas.len(), 5);
    assert!(admitted.resolver_resources.is_empty());
    let entries = [
        "behavioral-contract",
        "evidence-record",
        "verification-result",
        "catalog-index",
        "extension-registry",
    ]
    .map(|kind| {
        json!({
            "schema_id": format!("https://schemas.clouddialect.io/{kind}/1.0.0/schema.json"),
            "document_type": kind,
            "format_version": "1.0.0",
            "catalog_path": format!("schemas/{kind}/1.0/schema.json"),
            "status": "current"
        })
    });
    assert_eq!(index["schemas"], json!(entries));
}

#[test]
fn malformed_and_shape_invalid_index_bytes_are_rejected() {
    let (mut index, material) = parts();
    let broken = br#"{"format_version":}"#;
    let error = CatalogIndex::from_parts(broken, &material).unwrap_err();
    assert_eq!(
        error.category,
        clouddialect_contracts::ErrorCategory::Unparseable
    );
    assert_eq!(error.byte_offset, Some(broken.len() - 1));
    index.as_object_mut().unwrap().remove("resolver_resources");
    assert!(admit(&index, &material).is_err());
    let (mut index, material) = parts();
    index["schemas"][0]["status"] = json!("trusted");
    assert!(admit(&index, &material).is_err());
    index["schemas"][0]["status"] = json!("current");
    index["format_version"] = json!("2.0.0");
    assert_eq!(
        admit(&index, &material).unwrap_err().category,
        clouddialect_contracts::ErrorCategory::UnsupportedVersion
    );
    index["format_version"] = json!("1.0.0");
    index["$schema"] = json!("https://attacker.test/index");
    assert!(admit(&index, &material).is_err());
}

#[test]
fn exact_uri_uniqueness_and_path_aliasing_span_both_lists() {
    let (index, mut material) = parts();
    let mut duplicate = index.clone();
    let first = duplicate["schemas"][0].clone();
    // Every file exists and names its URI, so nothing but the duplicate is wrong.
    let same = material[first["catalog_path"].as_str().unwrap()].clone();
    material.insert("support/other.json".to_owned(), same);
    material.insert("support/meta.json".to_owned(), b"true".to_vec());
    duplicate["schemas"].as_array_mut().unwrap().push(first);
    assert!(admit(&duplicate, &material).is_err());
    for (uri, path) in [
        (
            index["schemas"][0]["schema_id"].as_str().unwrap(),
            "support/other.json",
        ),
        (
            "https://example.test/support",
            index["schemas"][0]["catalog_path"].as_str().unwrap(),
        ),
    ] {
        let mut duplicate = index.clone();
        duplicate["resolver_resources"] = json!([{"schema_id":uri,"catalog_path":path}]);
        assert!(admit(&duplicate, &material).is_err());
    }
    let mut aliased = index.clone();
    aliased["resolver_resources"] = json!([
        {"schema_id":"https://example.test/one","catalog_path":"support/meta.json"},
        {"schema_id":"https://example.test/two","catalog_path":"support/meta.json"}
    ]);
    assert!(admit(&aliased, &material).is_err());
}

/// The compatibility policy counts them as one, so a catalog cannot keep two schemas there.
#[test]
fn another_spelling_of_an_address_is_no_other_address() {
    let (mut index, mut material) = parts();
    for path in ["support/a.json", "support/b.json"] {
        material.insert(path.to_owned(), b"true".to_vec());
    }
    let mut admits = |one: &str, other: &str| {
        index["resolver_resources"] = json!([
            {"schema_id": one, "catalog_path": "support/a.json"},
            {"schema_id": other, "catalog_path": "support/b.json"}
        ]);
        admit(&index, &material).is_ok()
    };
    let address = "https://example.test/one";
    assert!(admits(address, "https://example.test/two"));
    for other in [
        "https://example.test/One",
        "https://example.test/on%65",
        "https://example.test/one?",
        // The same for the address of an application schema.
        "https://schemas.clouddialect.io/evidence-record/1.0.0/sch%65ma.json",
    ] {
        assert!(!admits(address, other), "{other}");
        assert!(!admits(other, address), "{other}");
    }
}

#[test]
fn missing_material_and_mismatched_schema_id_fail() {
    let (index, mut material) = parts();
    let path = index["schemas"][0]["catalog_path"].as_str().unwrap();
    let original = material.remove(path).unwrap();
    assert!(admit(&index, &material).is_err());
    let mut schema: Value = serde_json::from_slice(&original).unwrap();
    schema["$id"] = json!("https://attacker.test/schema");
    material.insert(path.to_owned(), serde_json::to_vec(&schema).unwrap());
    assert!(admit(&index, &material).is_err());
    material.insert(path.to_owned(), b"{".to_vec());
    assert!(admit(&index, &material).is_err());
    material.insert(path.to_owned(), b"true".to_vec());
    assert!(admit(&index, &material).is_err());
}

#[test]
fn noncanonical_paths_and_reserved_index_material_are_rejected() {
    let (index, material) = parts();
    for path in [
        "../outside.json",
        "/tmp/schema.json",
        "support/../schema.json",
        "support//schema.json",
        "./schema.json",
        "support\\schema.json",
        "support/",
        "index.json",
        "C:/schema.json",
        "support/\0schema.json",
    ] {
        let mut bad = index.clone();
        bad["resolver_resources"] =
            json!([{"schema_id":"https://example.test/meta","catalog_path":path}]);
        let mut bytes = material.clone();
        bytes.insert(path.to_owned(), b"true".to_vec());
        assert!(admit(&bad, &bytes).is_err(), "{path}");
    }
}

#[test]
fn application_identity_kind_version_and_directory_must_agree() {
    let (index, mut material) = parts();
    let same = material["schemas/behavioral-contract/1.0/schema.json"].clone();
    material.insert(
        "schemas/behavioral-contract/1.0/other.json".to_owned(),
        same,
    );
    for (field, value) in [
        ("document_type", "pack-manifest"),
        ("format_version", "1.1.0"),
        ("schema_id", "https://attacker.test/schema"),
        ("catalog_path", "schemas/behavioral-contract/1.0/other.json"),
    ] {
        let mut bad = index.clone();
        bad["schemas"][0][field] = json!(value);
        assert!(admit(&bad, &material).is_err(), "{field}");
    }
    let mut missing = index;
    missing["schemas"].as_array_mut().unwrap().pop();
    assert!(admit(&missing, &material).is_err());
}

#[test]
fn supplied_support_material_and_relocated_bytes_need_no_live_paths() {
    let (mut index, mut material) = parts();
    index["resolver_resources"] =
        json!([{"schema_id":"https://example.test/meta","catalog_path":"support/meta.json"}]);
    material.insert("support/meta.json".to_owned(), b"true".to_vec());
    assert!(admit(&index, &material).is_ok());
    material.insert("support/meta.json".to_owned(), b"42".to_vec());
    assert!(admit(&index, &material).is_err());
    material.insert("support/meta.json".to_owned(), b"true".to_vec());
    let frozen_index = serde_json::to_vec(&index).unwrap();
    let copied_material = material.clone();
    material.clear();
    let admitted = CatalogIndex::from_parts(&frozen_index, &copied_material).unwrap();
    assert_eq!(
        admitted.resolver_resources[0].catalog_path,
        "support/meta.json"
    );
    let mut mismatch = copied_material;
    mismatch.insert(
        "support/meta.json".to_owned(),
        br#"{"$id":"https://wrong.test/meta"}"#.to_vec(),
    );
    assert!(admit(&index, &mismatch).is_err());
}

#[test]
fn pinned_engine_compiles_all_bundled_schemas_with_deny_unknown_loader() {
    let (index, material) = parts();
    let admitted = admit(&index, &material).unwrap();
    let resources = admitted
        .schemas
        .iter()
        .map(|entry| {
            (
                entry.schema_id.clone(),
                material[&entry.catalog_path].clone(),
            )
        })
        .collect::<BTreeMap<_, _>>();
    for entry in &admitted.schemas {
        let harness = SchemaHarness::new(resources.clone(), &entry.schema_id, true).unwrap();
        assert!(!harness.validate_json(b"null").unwrap());
    }
    // This demonstrates Boon's bundled meta-resources, not native zero-network qualification.
    assert!(SchemaHarness::new(resources, "https://example.test/unlisted", true).is_err());
}
