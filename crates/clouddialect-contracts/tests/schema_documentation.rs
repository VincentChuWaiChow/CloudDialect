//! Requirement 8.5: the non-correctness statement is part of each schema document.

use clouddialect_contracts::CatalogSnapshot;
use serde_json::Value;

const STATEMENT: &str =
    "A structurally valid document never, by itself, establishes migration correctness.";

#[test]
fn every_document_type_schema_states_that_structure_is_not_correctness() {
    let snapshot = CatalogSnapshot::embedded().unwrap();
    for kind in [
        "behavioral-contract",
        "evidence-record",
        "verification-result",
        "catalog-index",
        "extension-registry",
    ] {
        let uri = format!("https://schemas.clouddialect.io/{kind}/1.0.0/schema.json");
        let schema: Value = serde_json::from_slice(snapshot.schema_bytes(&uri).unwrap()).unwrap();
        assert!(
            schema["description"]
                .as_str()
                .is_some_and(|text| text.contains(STATEMENT)),
            "{kind}: root description must state Requirement 8.5"
        );
    }
}
