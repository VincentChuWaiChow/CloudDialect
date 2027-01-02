use clouddialect_contracts::*;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::cell::Cell;
#[path = "support/documents.rs"]
mod documents;

struct Missing(Cell<usize>);
impl DocumentStore for Missing {
    fn get(&self, _: &str, _: Option<&str>) -> Result<Option<StoredDocument>, ValidatorError> {
        self.0.set(self.0.get() + 1);
        Ok(None)
    }
}

fn input() -> String {
    // Reuse the actual valid fixture literal, not a second divergent manifest.
    let source = include_str!("manifest_validation.rs");
    source
        .split("const MANIFEST: &str = r#\"")
        .nth(1)
        .unwrap()
        .split("\"#;")
        .next()
        .unwrap()
        .to_owned()
}

#[test]
fn local_pass_missing_contract_semantic_fail_and_trait_dispatch_remain_separate() {
    let v = ManifestValidator::new(CatalogSnapshot::embedded().unwrap());
    let data = input();
    let store = Missing(Cell::new(0));
    assert_eq!(
        v.validate_manifest(data.as_bytes()).outcome,
        ManifestOutcome::Pass
    );
    let checker: &dyn ValidateManifest = &v;
    let semantic = checker.validate_manifest_semantic(data.as_bytes(), &store);
    assert_eq!(semantic.outcome, SemanticOutcome::Fail);
    assert!(
        semantic
            .errors
            .iter()
            .any(|e| e.category == ErrorCategory::UnresolvableReference
                && e.field_path.as_deref() == Some("contracts.upload_object.id"))
    );
    assert_eq!(store.0.get(), 1);
    assert!(
        serde_json::to_value(semantic)
            .unwrap()
            .get("accepted")
            .is_none()
    );
}

#[test]
fn invalid_local_manifest_never_queries_store() {
    let v = ManifestValidator::new(CatalogSnapshot::embedded().unwrap());
    let store = Missing(Cell::new(0));
    assert_eq!(
        v.validate_manifest_semantic(b"not toml", &store).outcome,
        SemanticOutcome::Fail
    );
    assert_eq!(store.0.get(), 0);
}

#[test]
fn a_repeated_or_empty_operation_id_fails_before_the_store_is_asked() {
    let v = ManifestValidator::new(CatalogSnapshot::embedded().unwrap());
    let store = Missing(Cell::new(0));
    for id in ["upload_object", ""] {
        let data = input().replace("\"delete_object\"", &format!("{id:?}"));
        let result = v.validate_manifest_semantic(data.as_bytes(), &store);
        assert_eq!(result.outcome, SemanticOutcome::Fail);
        assert_eq!(result.errors.len(), 1);
        assert_eq!(
            result.errors[0].field_path.as_deref(),
            Some("operations[1].id")
        );
        assert_eq!(store.0.get(), 0);
    }
}

#[test]
fn unsupported_without_contracts_is_semantic_pass_not_authority() {
    let v = ManifestValidator::new(CatalogSnapshot::embedded().unwrap());
    let store = Missing(Cell::new(0));
    let mut doc: toml::Value = toml::from_str(&input()).unwrap();
    doc["operations"][0]["behavioral_fidelity"] = "unsupported".into();
    doc["contracts"] = toml::Value::Table(toml::map::Map::new());
    let bytes = toml::to_string(&doc).unwrap();
    let result = v.validate_manifest_semantic(bytes.as_bytes(), &store);
    assert_eq!(result.outcome, SemanticOutcome::Pass);
    assert!(result.errors.is_empty());
    assert_eq!(store.0.get(), 0);
}

struct Record(StoredDocument);
impl DocumentStore for Record {
    fn get(
        &self,
        id: &str,
        version: Option<&str>,
    ) -> Result<Option<StoredDocument>, ValidatorError> {
        assert_eq!(id, self.0.reference.id);
        assert_eq!(version, Some("1.0.0"));
        Ok(Some(self.0.clone()))
    }
}
fn valid_record() -> (String, Record) {
    let mut value = documents::minimal_documents()[0].1.clone();
    value["obligations"] = json!([{"obligation_id":"o1","behavioral_fidelity":"equivalent-within-contract","unresolved_assumption":{"assumption_id":"a1","description":"unknown","reason":"not observed"}}]);
    let bytes = serde_json::to_vec(&value).unwrap();
    let id = value["id"].as_str().unwrap().to_owned();
    let mut manifest: toml::Value = toml::from_str(&input()).unwrap();
    manifest["contracts"]["upload_object"]["id"] = id.clone().into();
    let record = StoredDocument {
        reference: DocumentRef {
            id,
            format_version: "1.0.0".into(),
        },
        content_hash: ContentHash {
            algorithm: "sha-256".into(),
            value: Sha256::digest(&bytes)
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect(),
        },
        bytes,
    };
    (toml::to_string(&manifest).unwrap(), Record(record))
}

#[test]
fn valid_stored_contract_passes_real_semantics_but_explicit_unsupported_refs_still_resolve() {
    let v = ManifestValidator::new(CatalogSnapshot::embedded().unwrap());
    let (data, store) = valid_record();
    assert_eq!(
        v.validate_manifest_semantic(data.as_bytes(), &store)
            .outcome,
        SemanticOutcome::Pass
    );
    for mode in ["full", "partial"] {
        let mut bad: Value = serde_json::from_slice(&store.0.bytes).unwrap();
        bad["obligations"][0]["behavioral_fidelity"] = json!("architectural-change-required");
        let mut record = store.0.clone();
        record.bytes = serde_json::to_vec(&bad).unwrap();
        record.content_hash.value = Sha256::digest(&record.bytes)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        let input = data.replace(
            "behavioral_fidelity = \"full\"",
            &format!("behavioral_fidelity = \"{mode}\""),
        );
        let result = v.validate_manifest_semantic(input.as_bytes(), &Record(record));
        assert_eq!(result.outcome, SemanticOutcome::Fail);
        assert!(
            result
                .errors
                .iter()
                .any(|e| e.category == ErrorCategory::Semantic)
        );
    }
    let unsupported = data.replace(
        "behavioral_fidelity = \"full\"",
        "behavioral_fidelity = \"unsupported\"",
    );
    let missing = Missing(Cell::new(0));
    assert_eq!(
        v.validate_manifest_semantic(unsupported.as_bytes(), &missing)
            .outcome,
        SemanticOutcome::Fail
    );
    assert_eq!(missing.0.get(), 1);
}

#[test]
fn a_contract_with_an_unresolvable_reference_fails_the_manifest_that_uses_it() {
    let (data, mut store) = valid_record();
    let mut contract: Value = serde_json::from_slice(&store.0.bytes).unwrap();
    contract["inputs"] = json!({"$ref": "https://unlisted.invalid/schema.json"});
    store.0.bytes = serde_json::to_vec(&contract).unwrap();
    store.0.content_hash.value = Sha256::digest(&store.0.bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    let result = ManifestValidator::new(CatalogSnapshot::embedded().unwrap())
        .validate_manifest_semantic(data.as_bytes(), &store);
    assert_eq!(result.outcome, SemanticOutcome::Fail);
    assert_eq!(result.errors.len(), 1, "{:?}", result.errors);
    let error = &result.errors[0];
    assert_eq!(error.category, ErrorCategory::UnresolvableReference);
    assert_eq!(error.field_path.as_deref(), Some("inputs.$ref"));
    assert_eq!(error.document_id.as_ref(), Some(&store.0.reference.id));
}

#[test]
fn semantic_entrypoint_uses_its_owned_active_catalog() {
    let base = CatalogSnapshot::embedded().unwrap();
    let mut material: std::collections::BTreeMap<String, Vec<u8>> = [
        "behavioral-contract",
        "evidence-record",
        "verification-result",
        "catalog-index",
        "extension-registry",
    ]
    .into_iter()
    .map(|kind| {
        (
            format!("schemas/{kind}/1.0/schema.json"),
            base.schema_bytes(&format!(
                "https://schemas.clouddialect.io/{kind}/1.0.0/schema.json"
            ))
            .unwrap()
            .to_vec(),
        )
    })
    .collect();
    let path = "schemas/behavioral-contract/1.0/schema.json";
    let mut schema: Value = serde_json::from_slice(&material[path]).unwrap();
    schema["properties"]["operation_identity"]["properties"]["call_site"]["const"] =
        json!("active-catalog-only");
    material.insert(path.into(), serde_json::to_vec(&schema).unwrap());
    let strict = CatalogSnapshot::from_parts(
        include_bytes!("../../../catalog/index.json").to_vec(),
        material,
    )
    .unwrap();
    let (data, store) = valid_record();
    assert_eq!(
        ManifestValidator::new(base)
            .validate_manifest_semantic(data.as_bytes(), &store)
            .outcome,
        SemanticOutcome::Pass
    );
    assert_eq!(
        ManifestValidator::new(strict)
            .validate_manifest_semantic(data.as_bytes(), &store)
            .outcome,
        SemanticOutcome::Fail
    );
}

#[test]
fn every_explicit_binding_preserves_referenced_structural_diagnostics() {
    let snapshot = CatalogSnapshot::embedded().unwrap();
    let validator = Validator::new(snapshot.clone());
    let manifest_validator = ManifestValidator::new(snapshot);
    let (data, store) = valid_record();
    let mut invalid: Value = serde_json::from_slice(&store.0.bytes).unwrap();
    invalid
        .as_object_mut()
        .unwrap()
        .remove("operation_identity");
    let mut record = store.0;
    record.bytes = serde_json::to_vec(&invalid).unwrap();
    record.content_hash.value = Sha256::digest(&record.bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    let expected = validator.validate_structural(DocumentKind::BehavioralContract, &record.bytes);
    assert_eq!(expected.outcome, StructuralOutcome::Fail);
    for mode in ["full", "partial", "unsupported", "orphan"] {
        let mut manifest: toml::Value = toml::from_str(&data).unwrap();
        if mode == "orphan" {
            manifest["operations"] = toml::Value::Array(Vec::new());
        } else {
            manifest["operations"][0]["behavioral_fidelity"] = mode.into();
        }
        let bytes = toml::to_string(&manifest).unwrap();
        assert_eq!(
            manifest_validator
                .validate_manifest(bytes.as_bytes())
                .outcome,
            ManifestOutcome::Pass,
            "{mode}"
        );
        let result = manifest_validator
            .validate_manifest_semantic(bytes.as_bytes(), &Record(record.clone()));
        assert_eq!(result.outcome, SemanticOutcome::Fail, "{mode}");
        assert_eq!(
            result.document_id.as_deref(),
            Some("io.clouddialect.python.oss-to-s3")
        );
        assert_eq!(result.errors, expected.errors, "{mode}");
    }
}

#[test]
fn unsupported_and_orphan_missing_records_identify_the_manifest_reference() {
    let validator = ManifestValidator::new(CatalogSnapshot::embedded().unwrap());
    let (data, store) = valid_record();
    for mode in ["unsupported", "orphan"] {
        let mut manifest: toml::Value = toml::from_str(&data).unwrap();
        if mode == "orphan" {
            manifest["operations"] = toml::Value::Array(Vec::new());
        } else {
            manifest["operations"][0]["behavioral_fidelity"] = mode.into();
        }
        let bytes = toml::to_string(&manifest).unwrap();
        let missing = Missing(Cell::new(0));
        let result = validator.validate_manifest_semantic(bytes.as_bytes(), &missing);
        assert_eq!(result.outcome, SemanticOutcome::Fail, "{mode}");
        assert_eq!(result.errors.len(), 1, "{mode}");
        let error = &result.errors[0];
        assert_eq!(
            error.document_id.as_deref(),
            Some("io.clouddialect.python.oss-to-s3")
        );
        assert_eq!(error.format_version, None);
        assert_eq!(
            error.field_path.as_deref(),
            Some("contracts.upload_object.id")
        );
        assert!(error.description.contains(&store.0.reference.id));
        assert!(error.description.contains("1.0.0"));
    }
}

#[test]
fn referenced_parse_failures_retain_context_for_every_explicit_binding() {
    let snapshot = CatalogSnapshot::embedded().unwrap();
    let validator = Validator::new(snapshot.clone());
    let manifest_validator = ManifestValidator::new(snapshot);
    let (data, store) = valid_record();
    let duplicate = String::from_utf8(store.0.bytes.clone())
        .unwrap()
        .replace(
            "\"call_site\":\"pkg.call\"",
            "\"call_site\":\"first\",\"call_site\":\"pkg.call\"",
        )
        .into_bytes();
    for bytes in [b"{".to_vec(), duplicate] {
        let mut record = store.0.clone();
        record.bytes = bytes;
        record.content_hash.value = Sha256::digest(&record.bytes)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        let mut expected =
            validator.validate_structural(DocumentKind::BehavioralContract, &record.bytes);
        assert_eq!(expected.outcome, StructuralOutcome::Fail);
        for error in &mut expected.errors {
            assert_eq!(error.category, ErrorCategory::Unparseable);
            assert_eq!(error.field_path.as_deref(), Some("$"));
            assert_eq!(error.document_id, None);
            assert_eq!(error.format_version, None);
            error.document_id = Some(record.reference.id.clone());
            error.format_version = Some(record.reference.format_version.clone());
        }
        for mode in ["full", "partial", "unsupported", "orphan"] {
            let mut manifest: toml::Value = toml::from_str(&data).unwrap();
            if mode == "orphan" {
                manifest["operations"] = toml::Value::Array(Vec::new());
            } else {
                manifest["operations"][0]["behavioral_fidelity"] = mode.into();
            }
            let bytes = toml::to_string(&manifest).unwrap();
            let result = manifest_validator
                .validate_manifest_semantic(bytes.as_bytes(), &Record(record.clone()));
            assert_eq!(result.outcome, SemanticOutcome::Fail);
            assert_eq!(result.errors, expected.errors, "{mode}");
        }
    }
}
