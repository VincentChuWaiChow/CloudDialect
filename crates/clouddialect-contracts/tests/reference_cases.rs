//! Three readings of the references in a contract's `inputs` and `outputs` must agree: the
//! validator's, that of Python's `referencing` and that of Boon.
//!
//! scripts/verification/contracts-evidence-foundation/reference_cases.py wrote the cases, with the
//! answers from Python. `REFERENCE_CASES` names another file of cases, for a larger run.

use std::{collections::BTreeMap, env, fs};

use boon::{Compiler, ErrorKind, Schemas};
use clouddialect_contracts::*;
use serde::Deserialize;
use serde_json::{Value, json};

#[path = "support/documents.rs"]
mod documents;

#[derive(Deserialize)]
struct Case {
    fragment: Value,
    /// The JSON Pointer to each value at which the fragment fails, and the rule that it breaks.
    faults: BTreeMap<String, String>,
    /// The JSON Pointer to each reference of a sound fragment, and the address of its target.
    targets: BTreeMap<String, String>,
}

#[test]
fn the_validator_agrees_with_two_other_implementations() {
    // The path that was compiled in belongs to another checkout if this one reuses its build.
    let root = env::var("CARGO_MANIFEST_DIR").unwrap_or(env!("CARGO_MANIFEST_DIR").to_owned());
    let committed = format!("{root}/tests/support/reference_cases.jsonl");
    let file = env::var("REFERENCE_CASES").unwrap_or(committed);
    let snapshot = CatalogSnapshot::embedded().unwrap();
    let validator = Validator::new(snapshot.clone());
    let mut contract = documents::minimal_documents()[0].1.clone();
    let (mut sound, mut faulty) = (0, 0);
    for line in fs::read_to_string(&file).unwrap().lines() {
        let case: Case = serde_json::from_str(line).unwrap();
        contract["outputs"] = case.fragment.clone();
        let bytes = contract.to_string().into_bytes();
        let result = validator.validate_structural(DocumentKind::BehavioralContract, &bytes);
        if case.faults.is_empty() {
            assert!(result.errors.is_empty(), "{:#?}\n{line}", result.errors);
            // A field has no address, so whatever is assumed must not matter.
            for base in ["https://one.invalid/a/b/c", "urn:two"] {
                assert_boon_agrees(&snapshot, base, &case, line);
            }
            sound += 1;
        } else {
            let [error] = result.errors.as_slice() else {
                panic!("{} errors instead of one\n{line}", result.errors.len());
            };
            assert_eq!(error.category, ErrorCategory::UnresolvableReference);
            let path = error.field_path.as_ref().unwrap();
            let pointer = path.replace(['.', '['], "/").replace(']', "");
            let known = case.faults.get(pointer.strip_prefix("outputs").unwrap());
            assert!(known.is_some(), "{error:#?}\n{line}");
            faulty += 1;
        }
    }
    println!("{sound} sound and {faulty} faulty cases agree in {file}");
    assert!(sound > 0 && faulty > 0);
}

/// Every reference must compile, and every `$ref` must lead Boon to the same schema.
fn assert_boon_agrees(snapshot: &CatalogSnapshot, base: &str, case: &Case, line: &str) {
    let places = || {
        case.targets.iter().map(|(reference, target)| {
            let (source, keyword) = reference.rsplit_once('/').unwrap();
            (source, keyword, target)
        })
    };
    // Boon names a target only in an error, so every source and target gets a rule that fails. The
    // schemas outside the fragment that the cases use reject `null` by themselves.
    let mut fragment = case.fragment.clone();
    for (source, _, target) in places() {
        for place in [Some(source), target.strip_prefix('#')]
            .into_iter()
            .flatten()
        {
            fragment.pointer_mut(place).unwrap()["anyOf"] = json!([false]);
        }
    }
    let mut compiler = Compiler::new();
    compiler.use_loader(Box::new(CatalogUrlLoader::new(snapshot.clone())));
    compiler.add_resource(base, fragment).unwrap();
    let mut schemas = Schemas::new();
    for (source, keyword, target) in places() {
        let here = if target.starts_with('#') { base } else { "" };
        let [source, target] = [format!("{base}#{source}"), format!("{here}{target}")]
            .map(|address| match compiler.compile(&address, &mut schemas) {
                Ok(schema) => schema,
                Err(error) => panic!("{error:#}\n{line}"),
            })
            .map(|schema| schemas.validate(&Value::Null, schema).unwrap_err());
        let target_of_boon = source.causes.iter().find_map(|cause| match cause.kind {
            ErrorKind::Reference { kw: "$ref", url } => Some(url),
            _ => None,
        });
        if keyword == "$ref" {
            assert_eq!(target_of_boon, Some(target.schema_url), "{line}");
        }
    }
}
