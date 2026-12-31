//! Req 11.1 (shortened identifiers) and Req 8.7 (one answer per call).

use std::cell::RefCell;

use clouddialect_contracts::*;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

#[path = "support/documents.rs"]
mod documents;

const CONTRACT: &str = "550e8400-e29b-41d4-a716-446655440000";
const SECOND_CONTRACT: &str = "550e8400-e29b-41d4-a716-446655440002";
const EVIDENCE: &str = "550e8400-e29b-41d4-a716-446655440001";

/// Holds records under the identity that a reference names, whatever their body says.
#[derive(Default)]
struct Store {
    records: RefCell<Vec<StoredDocument>>,
    calls: RefCell<Vec<(String, Option<String>)>>,
    /// Forget every record after its first use.
    once: bool,
}

impl Store {
    fn with(self, id: &str, version: &str, body: &Value) -> Self {
        let bytes = serde_json::to_vec(body).unwrap();
        let value = Sha256::digest(&bytes)
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect();
        self.records.borrow_mut().push(StoredDocument {
            reference: DocumentRef {
                id: id.to_owned(),
                format_version: version.to_owned(),
            },
            content_hash: ContentHash {
                algorithm: "sha-256".to_owned(),
                value,
            },
            bytes,
        });
        self
    }
}

impl DocumentStore for Store {
    fn get(
        &self,
        id: &str,
        version: Option<&str>,
    ) -> Result<Option<StoredDocument>, ValidatorError> {
        self.calls
            .borrow_mut()
            .push((id.to_owned(), version.map(str::to_owned)));
        let mut records = self.records.borrow_mut();
        let found = records.iter().position(|record| {
            record.reference.id == id
                && version.is_none_or(|version| record.reference.format_version == version)
        });
        Ok(found.map(|index| match self.once {
            true => records.remove(index),
            false => records[index].clone(),
        }))
    }
}

fn snapshot() -> CatalogSnapshot {
    CatalogSnapshot::embedded().unwrap()
}

fn evidence() -> Value {
    let mut value = documents::minimal_documents()[1].1.clone();
    value["id"] = json!(EVIDENCE);
    value
}

/// Two located errors.
fn bad_evidence() -> Value {
    let mut value = evidence();
    value["claim"] = json!(1);
    value["reasoning_chain"] = json!(2);
    value
}

fn obligation(id: &str, fidelity: &str) -> Value {
    json!({"obligation_id": id, "behavioral_fidelity": fidelity, "evidence_refs": [EVIDENCE]})
}

fn contract(id: &str, obligations: Value) -> Value {
    let mut value = documents::minimal_documents()[0].1.clone();
    value["id"] = json!(id);
    value["obligations"] = obligations;
    value
}

/// One operation per entry: its name, its fidelity and the contract that it names.
fn manifest(pack: &str, operations: &[(&str, &str, &str)]) -> String {
    let source = include_str!("fidelity_mapping.rs");
    let text = source.split("r#\"").nth(1).unwrap();
    let head = text.split("[[operations]]").next().unwrap();
    let mut manifest: toml::Table = toml::from_str(head).unwrap();
    manifest["pack"]["id"] = pack.into();
    let mut manifest = toml::to_string(&manifest).unwrap();
    for (name, fidelity, _) in operations {
        if *fidelity != "orphan" {
            manifest += &format!(
                "[[operations]]\nid = \"{name}\"\nbehavioral_fidelity = \"{fidelity}\"\nassumptions = []\nlimitations = []\n"
            );
        }
    }
    manifest += "[[toolchain]]\nname = \"tool\"\nversion_range = \"*\"\n";
    for (name, _, contract) in operations {
        manifest +=
            &format!("[contracts.{name}]\nid = \"{contract}\"\nformat_version = \"1.0.0\"\n");
    }
    manifest
}

fn check_manifest(operations: &[(&str, &str, &str)], store: &Store) -> SemanticResult {
    let manifest = manifest("io.example.pack", operations);
    let validator = ManifestValidator::new(snapshot());
    let local = validator.validate_manifest(manifest.as_bytes());
    assert_eq!(local.outcome, ManifestOutcome::Pass, "{local:?}");
    validator.validate_manifest_semantic(manifest.as_bytes(), store)
}

fn paths(errors: &[ValidatorError]) -> Vec<&str> {
    errors
        .iter()
        .map(|error| error.field_path.as_deref().unwrap())
        .collect()
}

fn structural_errors(kind: DocumentKind, body: &Value) -> Vec<ValidatorError> {
    let bytes = serde_json::to_vec(body).unwrap();
    let errors = Validator::new(snapshot())
        .validate_structural(kind, &bytes)
        .errors;
    assert!(!errors.is_empty());
    errors
}

// Req 11.1: identifiers in errors

#[test]
fn an_error_holds_a_short_identifier_and_the_result_the_whole_one() {
    let validator = Validator::new(snapshot());
    let mut document = evidence();
    document["required_extensions"] = json!([1, 2, 3]);
    document["bad prefix:x"] = json!(1);
    for (length, shortened) in [(128, false), (129, true), (5000, true)] {
        document["id"] = json!("i".repeat(length));
        let version = format!("1.0.0+{}", "v".repeat(length - 6));
        document["format_version"] = json!(version);
        let bytes = serde_json::to_vec(&document).unwrap();
        let result = validator.validate_structural(DocumentKind::EvidenceRecord, &bytes);
        assert_eq!(result.document_id.as_ref().unwrap().len(), length);
        assert_eq!(result.format_version.as_deref(), Some(version.as_str()));
        assert!(result.errors.len() >= 5, "{result:?}");
        let (id, version) = if shortened {
            (
                format!("{}… [{length} bytes]", "i".repeat(96)),
                format!("1.0.0+{}… [{length} bytes]", "v".repeat(90)),
            )
        } else {
            ("i".repeat(length), version)
        };
        for error in &result.errors {
            assert_eq!(error.document_id.as_ref(), Some(&id));
            assert_eq!(error.format_version.as_ref(), Some(&version));
        }
        let semantic =
            validator.validate_semantic(DocumentKind::EvidenceRecord, &bytes, &Store::default());
        assert_eq!(semantic.document_id, result.document_id);
        assert_eq!(semantic.errors, result.errors);
    }
}

#[test]
fn a_shortened_identifier_never_splits_a_character() {
    let mut document = evidence();
    document["id"] = json!(format!("a{}", "é".repeat(100)));
    for error in structural_errors(DocumentKind::EvidenceRecord, &document) {
        let expected = format!("a{}… [201 bytes]", "é".repeat(47));
        assert_eq!(error.document_id, Some(expected));
    }
}

#[test]
fn a_long_version_is_short_in_the_errors_of_the_semantic_phase_too() {
    let version = format!("1.0.0+{}", "v".repeat(500));
    let mut contract = contract(
        CONTRACT,
        json!([obligation("o", "equivalent-within-contract")]),
    );
    contract["format_version"] = json!(version);
    let mut result = documents::minimal_documents()[2].1.clone();
    result["format_version"] = json!(version);
    result["tests"][0]["obligation_ids"] = json!(["absent"]);
    let mut blocked = evidence();
    blocked["format_version"] = json!(version);
    blocked["required_extensions"] = json!(["acme"]);
    for (kind, document) in [
        (DocumentKind::BehavioralContract, contract),
        (DocumentKind::VerificationResult, result),
        (DocumentKind::EvidenceRecord, blocked),
    ] {
        let bytes = serde_json::to_vec(&document).unwrap();
        let result = Validator::new(snapshot()).validate_semantic(kind, &bytes, &Store::default());
        assert_eq!(result.errors.len(), 1, "{result:?}");
        let found = result.errors[0].format_version.as_ref().unwrap();
        assert!(found.ends_with("v… [506 bytes]"), "{found}");
    }
}

#[test]
fn a_long_pack_identifier_is_short_in_errors_and_whole_in_the_semantic_result() {
    let pack = format!("io.{}", "p".repeat(997));
    let shortened = format!("io.{}… [1000 bytes]", "p".repeat(93));
    let validator = ManifestValidator::new(snapshot());
    let missing = manifest(&pack, &[("a", "full", CONTRACT), ("b", "orphan", CONTRACT)]);
    let locally_wrong = missing.replace("\nversion_range = \"*\"", "\nversion_range = \"?\"");
    for (text, errors) in [(missing, 2), (locally_wrong, 1)] {
        let result = validator.validate_manifest_semantic(text.as_bytes(), &Store::default());
        assert_eq!(result.document_id.as_ref(), Some(&pack));
        assert_eq!(result.errors.len(), errors, "{result:?}");
        for error in result.errors {
            assert_eq!(error.document_id.as_ref(), Some(&shortened));
        }
    }
}

#[test]
fn descriptions_quote_long_identifiers_in_short() {
    // A reference that leads nowhere.
    let long = "r".repeat(1000);
    let result = check_manifest(&[("a", "full", &long)], &Store::default());
    let description = &result.errors[0].description;
    assert!(description.contains("r… [1000 bytes]"), "{description}");
    assert!(description.len() < 400, "{description}");

    let mut cited = obligation("o", "equivalent-within-contract");
    cited["evidence_refs"] = json!([long]);
    let citing = contract(CONTRACT, json!([cited]));
    let bytes = serde_json::to_vec(&citing).unwrap();
    let validator = Validator::new(snapshot());
    let result =
        validator.validate_semantic(DocumentKind::BehavioralContract, &bytes, &Store::default());
    let description = &result.errors[0].description;
    assert!(description.contains("r… [1000 bytes]"), "{description}");

    let citing: BehavioralContract = serde_json::from_value(citing).unwrap();
    let result = check_evidence_completeness(&citing, "candidate", &Store::default(), &validator);
    let text = &result.blocking_gaps[0].assumption_text;
    assert!(text.contains("r… [1000 bytes]"), "{text}");

    // An operation and two obligations that differ only after the first 96 bytes.
    let (operation, first, second) = (
        "o".repeat(1000),
        "b".repeat(999) + "1",
        "b".repeat(999) + "2",
    );
    let store = Store::default().with(EVIDENCE, "1.0.0", &evidence()).with(
        CONTRACT,
        "1.0.0",
        &contract(
            CONTRACT,
            json!([
                obligation(&first, "adaptation-required"),
                obligation(&second, "adaptation-required")
            ]),
        ),
    );
    let result = check_manifest(&[(&operation, "full", CONTRACT)], &store);
    assert_eq!(result.errors.len(), 2);
    for (index, error) in result.errors.iter().enumerate() {
        let description = &error.description;
        assert!(description.contains("o… [1000 bytes]"), "{description}");
        assert!(description.contains("b… [1000 bytes]"), "{description}");
        assert!(
            description.contains(&format!("obligations[{index}]")),
            "{description}"
        );
        assert!(description.len() < 500);
    }
}

// Req 8.7: one answer per call

#[test]
fn each_operation_is_compared_on_its_own_with_a_contract_that_is_read_once() {
    let store = Store::default().with(EVIDENCE, "1.0.0", &evidence()).with(
        CONTRACT,
        "1.0.0",
        &contract(
            CONTRACT,
            json!([
                obligation("o1", "adaptation-required"),
                obligation("o2", "equivalent-within-contract")
            ]),
        ),
    );
    let result = check_manifest(
        &[
            ("a", "partial", CONTRACT),
            ("b", "full", CONTRACT),
            ("c", "full", CONTRACT),
            ("d", "unsupported", CONTRACT),
            ("e", "orphan", CONTRACT),
        ],
        &store,
    );
    assert_eq!(result.outcome, SemanticOutcome::Fail);
    assert_eq!(
        paths(&result.errors),
        [
            "operations[1].behavioral_fidelity",
            "operations[2].behavioral_fidelity"
        ]
    );
    assert_eq!(
        *store.calls.borrow(),
        [
            (CONTRACT.to_owned(), Some("1.0.0".to_owned())),
            (EVIDENCE.to_owned(), None)
        ]
    );
}

#[test]
fn errors_inside_shared_evidence_appear_once_and_still_fail_every_contract() {
    // The second contract also breaks its operation's fidelity, which must not be judged.
    let store = Store::default()
        .with(EVIDENCE, "1.0.0", &bad_evidence())
        .with(
            CONTRACT,
            "1.0.0",
            &contract(
                CONTRACT,
                json!([
                    obligation("o1", "equivalent-within-contract"),
                    obligation("o2", "equivalent-within-contract")
                ]),
            ),
        )
        .with(
            SECOND_CONTRACT,
            "1.0.0",
            &contract(
                SECOND_CONTRACT,
                json!([obligation("o1", "adaptation-required")]),
            ),
        );
    let result = check_manifest(
        &[
            ("a", "full", CONTRACT),
            ("b", "full", SECOND_CONTRACT),
            ("c", "partial", CONTRACT),
            ("d", "orphan", SECOND_CONTRACT),
        ],
        &store,
    );
    assert_eq!(result.outcome, SemanticOutcome::Fail);
    let expected = structural_errors(DocumentKind::EvidenceRecord, &bad_evidence());
    assert!(expected.len() >= 2);
    assert_eq!(result.errors, expected);
    assert_eq!(store.calls.borrow().len(), 3);

    // Alone, the second contract fails too.
    store.calls.borrow_mut().clear();
    let result = check_manifest(&[("b", "full", SECOND_CONTRACT)], &store);
    assert_eq!(result.errors, expected);
}

#[test]
fn errors_inside_a_shared_contract_appear_once() {
    // The body names another document, so only the question tells which errors belong together.
    let mut body = contract(SECOND_CONTRACT, json!([]));
    body["side_effects"] = json!(1);
    let store = Store::default().with(CONTRACT, "1.0.0", &body);
    let result = check_manifest(
        &[
            ("a", "full", CONTRACT),
            ("b", "partial", CONTRACT),
            ("c", "unsupported", CONTRACT),
            ("d", "orphan", CONTRACT),
        ],
        &store,
    );
    let expected = structural_errors(DocumentKind::BehavioralContract, &body);
    assert_eq!(result.errors, expected);
    assert_eq!(store.calls.borrow().len(), 1);
}

#[test]
fn a_missing_document_is_asked_for_once_and_reported_at_every_reference() {
    let store = Store::default();
    let operations = [
        ("a", "full", CONTRACT),
        ("b", "partial", CONTRACT),
        ("c", "unsupported", CONTRACT),
        ("d", "orphan", CONTRACT),
    ];
    let result = check_manifest(&operations, &store);
    assert_eq!(
        paths(&result.errors),
        [
            "contracts.a.id",
            "contracts.b.id",
            "contracts.c.id",
            "contracts.d.id"
        ]
    );
    assert_eq!(store.calls.borrow().len(), 1);

    let store = Store::default();
    let mut contract = contract(
        CONTRACT,
        json!([obligation("o", "equivalent-within-contract")]),
    );
    contract["obligations"][0]["evidence_refs"] = json!([EVIDENCE, EVIDENCE]);
    let bytes = serde_json::to_vec(&contract).unwrap();
    let validator = Validator::new(snapshot());
    let result = validator.validate_semantic(DocumentKind::BehavioralContract, &bytes, &store);
    assert_eq!(
        paths(&result.errors),
        [
            "obligations[0].evidence_refs[0]",
            "obligations[0].evidence_refs[1]"
        ]
    );
    assert_eq!(store.calls.borrow().len(), 1);
}

#[test]
fn another_version_and_another_kind_are_other_questions() {
    let good = contract(
        CONTRACT,
        json!([obligation("o", "equivalent-within-contract")]),
    );
    let mut other = good.clone();
    other["format_version"] = json!("1.0.0+other");
    other["side_effects"] = json!(1);
    let store = Store::default()
        .with(EVIDENCE, "1.0.0", &evidence())
        .with(CONTRACT, "1.0.0", &good)
        .with(CONTRACT, "1.0.0+other", &other);
    let text = manifest(
        "io.example.pack",
        &[("a", "full", CONTRACT), ("b", "full", CONTRACT)],
    );
    let (rest, last) = text.rsplit_once("1.0.0").unwrap();
    let text = format!("{rest}1.0.0+other{last}");
    let result =
        ManifestValidator::new(snapshot()).validate_manifest_semantic(text.as_bytes(), &store);
    assert_eq!(paths(&result.errors), ["side_effects"]);
    assert_eq!(store.calls.borrow().len(), 3);

    // The contract names its own identity as evidence.
    let mut contract = good;
    contract["obligations"][0]["evidence_refs"] = json!([CONTRACT]);
    let store = Store::default().with(CONTRACT, "1.0.0", &contract);
    let result = check_manifest(&[("a", "full", CONTRACT)], &store);
    assert_eq!(result.outcome, SemanticOutcome::Fail);
    assert_eq!(
        *store.calls.borrow(),
        [
            (CONTRACT.to_owned(), Some("1.0.0".to_owned())),
            (CONTRACT.to_owned(), None)
        ]
    );
}

#[test]
fn an_answer_holds_for_one_call_only() {
    let operations = [("a", "full", CONTRACT), ("b", "full", CONTRACT)];
    let store = Store {
        once: true,
        ..Store::default()
    }
    .with(EVIDENCE, "1.0.0", &evidence())
    .with(
        CONTRACT,
        "1.0.0",
        &contract(
            CONTRACT,
            json!([obligation("o", "equivalent-within-contract")]),
        ),
    );
    let manifest = manifest("io.example.pack", &operations);
    let validator = ManifestValidator::new(snapshot());
    let first = validator.validate_manifest_semantic(manifest.as_bytes(), &store);
    assert_eq!(first.outcome, SemanticOutcome::Pass, "{first:?}");
    let second = validator.validate_manifest_semantic(manifest.as_bytes(), &store);
    assert_eq!(paths(&second.errors), ["contracts.a.id", "contracts.b.id"]);
}

#[test]
fn completeness_asks_once_and_reports_every_gap_of_every_obligation() {
    let contract: BehavioralContract = serde_json::from_value(contract(
        CONTRACT,
        json!([
            obligation("o1", "equivalent-within-contract"),
            obligation("o2", "equivalent-within-contract")
        ]),
    ))
    .unwrap();
    let store = Store::default().with(EVIDENCE, "1.0.0", &bad_evidence());
    let validator = Validator::new(snapshot());
    let result = check_evidence_completeness(&contract, "candidate", &store, &validator);
    assert_eq!(result.outcome, BehavioralOutcome::Blocked);
    let texts = |id: &str| -> Vec<_> {
        result
            .blocking_gaps
            .iter()
            .filter(|gap| gap.obligation_id == id)
            .map(|gap| gap.assumption_text.clone())
            .collect()
    };
    let expected: Vec<_> = structural_errors(DocumentKind::EvidenceRecord, &bad_evidence())
        .iter()
        .map(|error| format!("Evidence {EVIDENCE:?}: {}", error.description))
        .collect();
    assert_eq!(texts("o1"), expected);
    assert_eq!(texts("o2"), expected);
    assert_eq!(store.calls.borrow().len(), 1);
}

#[test]
fn a_long_unsupported_version_is_quoted_in_short_also_in_gaps() {
    for (start, category) in [
        ("9.0.0+", "unsupported-major-version"),
        ("1.0.0-", "unsupported-version"),
    ] {
        let mut record = evidence();
        let version = format!("{start}{}", "v".repeat(994));
        record["format_version"] = json!(version);
        let quoted = format!("{category} \"{start}{}… [1000 bytes]\"", "v".repeat(90));
        let errors = structural_errors(DocumentKind::EvidenceRecord, &record);
        assert!(errors[0].description.starts_with(&quoted), "{errors:?}");

        let contract = contract(
            CONTRACT,
            json!([obligation("o", "equivalent-within-contract")]),
        );
        let result = check_evidence_completeness(
            &serde_json::from_value(contract).unwrap(),
            "candidate",
            &Store::default().with(EVIDENCE, &version, &record),
            &Validator::new(snapshot()),
        );
        let text = &result.blocking_gaps[0].assumption_text;
        assert!(text.contains(&quoted), "{text}");
    }
}

#[test]
fn a_field_path_is_never_shortened() {
    let name = "n".repeat(500);
    let missing = check_manifest(&[(&name, "full", CONTRACT)], &Store::default());
    assert_eq!(paths(&missing.errors), [format!("contracts.{name}.id")]);
}
