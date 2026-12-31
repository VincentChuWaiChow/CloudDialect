//! Spec 1's validator as a limited child process: LIM-08 and fixture 3.2.41 of the gVisor experiment.
//!
//! `limited-validator evidence-record|behavioral-contract [hold]`
//!
//! Loads the bundled catalog, writes "ready", reads one document from stdin until its end and writes the
//! outcome of both phases, such as "structural pass, semantic pass". The harness hands the document over
//! only after it has seen this process below the run's cgroup. With "hold" it then validates the same
//! document forever and keeps every result, so that a memory limit always has something to stop,
//! whatever one result costs. The only other document it knows is the evidence that the contract of
//! 3.2.41 refers to, a conformance fixture that is part of this program.

use clouddialect_contracts::{
    CatalogSnapshot, ContentHash, DocumentKind, DocumentRef, DocumentStore, StoredDocument,
    Validator, ValidatorError,
};
use std::io::{Read, Write};

const EVIDENCE: &[u8] = include_bytes!(
    "../../../../crates/clouddialect-contracts/fixtures/positive/evidence-record/observed/input.json"
);
const EVIDENCE_ID: &str = "550e8400-e29b-41d4-a716-446655440001";
const EVIDENCE_SHA256: &str = "0d024291d146446b7874d76879097961a3ae0bee619bb23c486e829ba0fc0f23";

struct OneFixture;

impl DocumentStore for OneFixture {
    fn get(&self, id: &str, _: Option<&str>) -> Result<Option<StoredDocument>, ValidatorError> {
        Ok((id == EVIDENCE_ID).then(|| StoredDocument {
            reference: DocumentRef {
                id: EVIDENCE_ID.to_owned(),
                format_version: "1.0.0".to_owned(),
            },
            content_hash: ContentHash {
                algorithm: "sha-256".to_owned(),
                value: EVIDENCE_SHA256.to_owned(),
            },
            bytes: EVIDENCE.to_vec(),
        }))
    }
}

fn say(line: &str) {
    let mut output = std::io::stdout();
    writeln!(output, "{line}")
        .and_then(|()| output.flush())
        .expect("stdout");
}

fn main() {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let kind = match arguments.first().map(String::as_str) {
        Some("evidence-record") => DocumentKind::EvidenceRecord,
        Some("behavioral-contract") => DocumentKind::BehavioralContract,
        _ => panic!("the kind of the document is missing"),
    };
    let validator = Validator::new(CatalogSnapshot::embedded().expect("the bundled catalog"));
    say("ready");
    let mut document = Vec::new();
    std::io::stdin().read_to_end(&mut document).expect("stdin");
    let validate = || {
        (
            validator.validate_structural(kind, &document),
            validator.validate_semantic(kind, &document, &OneFixture),
        )
    };
    let (structural, semantic) = validate();
    let line = format!(
        "structural {:?}, semantic {:?}",
        structural.outcome, semantic.outcome
    );
    say(&line.to_lowercase());
    if arguments.get(1).is_some_and(|word| word == "hold") {
        let mut held = vec![(structural, semantic)];
        loop {
            held.push(validate());
        }
    }
}
