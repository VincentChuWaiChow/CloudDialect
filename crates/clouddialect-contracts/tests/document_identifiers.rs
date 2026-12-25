//! Req 6.5: every new document gets a globally unique version 4 UUID.

use std::{collections::HashSet, process::Command};

use clouddialect_contracts::{CatalogSnapshot, StructuralOutcome, Validator, new_document_id};
use serde_json::Value;

#[path = "support/documents.rs"]
mod documents;

const PROCESSES: usize = 4;
const EACH: usize = 2_500;

/// Separate processes, because within one a counter or a fixed seed would look unique.
#[test]
fn ten_thousand_documents_from_four_processes_have_distinct_random_identifiers() {
    const CHILD: &str = "CLOUDDIALECT_TEST_IDENTIFIER_CHILD";
    if std::env::var_os(CHILD).is_some() {
        for _ in 0..EACH {
            println!("id={}", new_document_id());
        }
        return;
    }
    let mut ids = HashSet::new();
    for _ in 0..PROCESSES {
        let output = Command::new(std::env::current_exe().unwrap())
            .args([
                "--exact",
                "ten_thousand_documents_from_four_processes_have_distinct_random_identifiers",
                "--nocapture",
            ])
            .env(CHILD, "1")
            .output()
            .unwrap();
        assert!(output.status.success());
        let text = String::from_utf8(output.stdout).unwrap();
        ids.extend(
            text.lines()
                .filter_map(|line| line.split_once("id="))
                .map(|(_, id)| id.to_owned()),
        );
    }
    assert_eq!(ids.len(), PROCESSES * EACH);

    // 122 random bits: version and variant take 6 of the 128, and every other bit varies freely.
    let mut ones = [0; 128];
    for id in &ids {
        let bits = u128::from_str_radix(&id.replace('-', ""), 16).unwrap();
        for (bit, count) in ones.iter_mut().enumerate() {
            *count += (bits >> (127 - bit) & 1) as usize;
        }
    }
    for (bit, count) in ones.into_iter().enumerate() {
        match bit {
            49 | 64 => assert_eq!(count, ids.len(), "bit {bit} is always set"),
            48 | 50 | 51 | 65 => assert_eq!(count, 0, "bit {bit} is never set"),
            // A fair coin stays within these limits by 20 standard deviations.
            _ => assert!((4_000..=6_000).contains(&count), "bit {bit}: {count}"),
        }
    }
}

#[test]
fn a_new_identifier_is_valid_in_every_kind_of_document_that_has_one() {
    let validator = Validator::new(CatalogSnapshot::embedded().unwrap());
    let mut kinds = 0;
    for (kind, mut document) in documents::minimal_documents() {
        if document.get("id").is_none() {
            continue; // The catalog index and the extension registry have no identifier.
        }
        kinds += 1;
        document["id"] = Value::from(new_document_id());
        let result = validator.validate_structural(kind, &serde_json::to_vec(&document).unwrap());
        assert_eq!(
            result.outcome,
            StructuralOutcome::Pass,
            "{kind:?}: {:?}",
            result.errors
        );
    }
    assert_eq!(kinds, 3);
}
