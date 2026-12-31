//! One workload per process, for measure_validation_cost.py. Uses the public API only.

use std::cell::Cell;

use clouddialect_contracts::*;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

const EVIDENCE: &str = "550e8400-e29b-41d4-a716-446655440001";

struct Store(Vec<StoredDocument>, Cell<usize>);

impl DocumentStore for Store {
    fn get(&self, id: &str, _: Option<&str>) -> Result<Option<StoredDocument>, ValidatorError> {
        self.1.set(self.1.get() + 1);
        let found = self.0.iter().find(|record| record.reference.id == id);
        Ok(found.cloned())
    }
}

fn record(body: &Value) -> StoredDocument {
    let bytes = serde_json::to_vec(body).unwrap();
    StoredDocument {
        reference: DocumentRef {
            id: body["id"].as_str().unwrap().into(),
            format_version: "1.0.0".into(),
        },
        content_hash: ContentHash {
            algorithm: "sha-256".into(),
            value: Sha256::digest(&bytes).iter().map(|byte| format!("{byte:02x}")).collect(),
        },
        bytes,
    }
}

fn contract_id(index: usize) -> String {
    format!("550e8400-e29b-41d4-a716-{index:012}")
}

fn evidence() -> Value {
    json!({"id": EVIDENCE, "format_version": "1.0.0", "claim": "claim", "classification": "inferred", "reasoning_chain": ["reason"]})
}

fn contract(index: usize, obligations: usize, references: usize, fidelity: &str) -> Value {
    let obligations: Vec<_> = (0..obligations)
        .map(|number| json!({"obligation_id": format!("o{number}"), "behavioral_fidelity": fidelity, "evidence_refs": vec![EVIDENCE; references]}))
        .collect();
    json!({"id": contract_id(index), "format_version": "1.0.0", "operation_identity": {"call_site": "call"}, "inputs": {}, "outputs": {}, "side_effects": [], "resource_dependencies": [], "obligations": obligations})
}

/// Operation i names contract i modulo `contracts`.
fn manifest(pack: &str, operations: usize, contracts: usize, wrong_tools: usize) -> Vec<u8> {
    let mut text = format!(
        "[pack]\nid=\"{pack}\"\nversion=\"1.0.0\"\nname=\"n\"\ndescription=\"d\"\n[source]\ncloud=\"c\"\nservice=\"s\"\nlanguage=\"python\"\nlanguage_version_range=\"*\"\n[target]\ncloud=\"c\"\nservice=\"s\"\n[schema_refs]\ncontract_schema_version=\"1.0.0\"\nevidence_record_schema_version=\"1.0.0\"\nverification_result_schema_version=\"1.0.0\"\n[compatibility]\ncatalog_min=\"1.0.0\"\ncatalog_max=\"1.0.0\"\n[capabilities]\nformat_version=\"1.0.0\"\nrequirements=[]\n[[toolchain]]\nname=\"t\"\nversion_range=\"*\"\n"
    );
    text += &"[[toolchain]]\nname=\"t\"\nversion_range=\"?\"\n".repeat(wrong_tools);
    for index in 0..operations {
        text += &format!("[[operations]]\nid=\"operation_{index}\"\nbehavioral_fidelity=\"full\"\nassumptions=[]\nlimitations=[]\n");
    }
    for index in 0..operations {
        let id = contract_id(index % contracts.max(1));
        text += &format!("[contracts.operation_{index}]\nid=\"{id}\"\nformat_version=\"1.0.0\"\n");
    }
    text.into_bytes()
}

fn main() {
    let name = std::env::args().nth(1).unwrap();
    let snapshot = CatalogSnapshot::embedded().unwrap();
    let validator = Validator::new(snapshot.clone());
    let equal = "equivalent-within-contract";
    let mut many_errors = evidence();
    many_errors["required_extensions"] = json!(vec![1; 500]);
    let (mut main_document, mut records, mut repeat) = (Vec::new(), Vec::new(), 1);
    let mut kind = Some(DocumentKind::EvidenceRecord);
    let mut completeness = None;
    match name.as_str() {
        "ordinary-contract" => {
            (kind, repeat) = (Some(DocumentKind::BehavioralContract), 200);
            main_document = serde_json::to_vec(&contract(0, 10, 1, equal)).unwrap();
            records = vec![record(&evidence())];
        }
        "ordinary-manifest" => {
            (kind, repeat) = (None, 50);
            main_document = manifest("io.example.pack", 5, 5, 0);
            records = (0..5).map(|index| record(&contract(index, 5, 1, equal))).collect();
            records.push(record(&evidence()));
        }
        "long-id" | "long-version" => {
            let mut document = evidence();
            match name.as_str() {
                "long-id" => document["id"] = json!("a".repeat(100_000)),
                _ => document["format_version"] = json!(format!("1.0.0+{}", "a".repeat(100_000))),
            }
            document["required_extensions"] = json!(vec![1; 50_000]);
            main_document = serde_json::to_vec(&document).unwrap();
        }
        "long-pack-id" => {
            kind = None;
            main_document = manifest(&format!("io.{}", "a".repeat(200_000)), 1, 1, 5_000);
        }
        "repeated-valid" => {
            kind = None;
            main_document = manifest("io.example.pack", 100, 1, 0);
            records = vec![record(&contract(0, 1, 500, equal)), record(&evidence())];
        }
        "repeated-invalid" => {
            kind = None;
            main_document = manifest("io.example.pack", 20, 1, 0);
            records = vec![record(&contract(0, 1, 500, equal)), record(&many_errors)];
        }
        "independent-errors" => {
            kind = Some(DocumentKind::BehavioralContract);
            let mut document = contract(0, 1, 1, equal);
            document["resource_dependencies"] = json!(vec![json!({}); 100_000]);
            main_document = serde_json::to_vec(&document).unwrap();
        }
        "independent-fidelity" => {
            kind = None;
            main_document = manifest("io.example.pack", 1_000, 1, 0);
            records = vec![record(&contract(0, 1_000, 1, "adaptation-required")), record(&evidence())];
        }
        "independent-gaps" => {
            completeness = Some(contract(0, 2_000, 1, equal));
            records = vec![record(&many_errors)];
        }
        _ => panic!("unknown workload"),
    }
    let stored: usize = records.iter().map(|record| record.bytes.len()).sum();
    let store = Store(records, Cell::new(0));
    let started = std::time::Instant::now();
    let (mut outcome, mut errors) = (String::new(), 0);
    let mut bytes = main_document.len();
    for _ in 0..repeat {
        if let Some(body) = &completeness {
            bytes = body.to_string().len();
            let contract: BehavioralContract = serde_json::from_value(body.clone()).unwrap();
            let result = check_evidence_completeness(&contract, "candidate", &store, &validator);
            (outcome, errors) = (format!("{:?}", result.outcome), result.blocking_gaps.len());
        } else {
            let result = match kind {
                Some(kind) => validator.validate_semantic(kind, &main_document, &store),
                None => ManifestValidator::new(snapshot.clone())
                    .validate_manifest_semantic(&main_document, &store),
            };
            (outcome, errors) = (format!("{:?}", result.outcome), result.errors.len());
        }
    }
    let seconds = started.elapsed().as_secs_f64();
    println!(
        "{}",
        json!({"bytes": bytes, "stored_bytes": stored, "calls": repeat, "outcome": outcome, "diagnostics": errors, "store_lookups": store.1.get(), "seconds_inside": seconds})
    );
}
