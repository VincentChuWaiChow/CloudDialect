//! Req 8.7: what one call has learned from its document store.

use std::{
    collections::{BTreeMap, btree_map::Entry},
    mem,
};

use super::{document_resolution::resolve_document, semantic::decode_error};
use crate::{
    BehavioralContract, BehavioralFidelity, DocumentKind, DocumentStore, Validator, ValidatorError,
};

/// Evidence is always asked for without a version and a contract always with one, so each kind
/// has its own answers. An answer that is an `Err` stays one after its errors are reported.
pub(crate) struct Lookups<'a> {
    validator: &'a Validator,
    store: &'a dyn DocumentStore,
    evidence: BTreeMap<String, Result<(), Vec<ValidatorError>>>,
    contracts: BTreeMap<(String, String), Result<Obligations, Vec<ValidatorError>>>,
}

/// The identifier and the fidelity of each obligation of a contract.
pub(super) type Obligations = Vec<(String, BehavioralFidelity)>;

impl<'a> Lookups<'a> {
    /// The catalog of `validator` and the scope of `store` hold for everything learned here.
    pub(crate) fn new(validator: &'a Validator, store: &'a dyn DocumentStore) -> Self {
        Self {
            validator,
            store,
            evidence: BTreeMap::new(),
            contracts: BTreeMap::new(),
        }
    }

    /// Checks a reference to an evidence record. An error can come without any new diagnostics.
    pub(super) fn evidence(&mut self, id: &str) -> Result<(), Vec<ValidatorError>> {
        let answer = match self.evidence.entry(id.to_owned()) {
            Entry::Occupied(known) => known.into_mut(),
            Entry::Vacant(unknown) => {
                let kind = DocumentKind::EvidenceRecord;
                let found = resolve_document(self.validator, self.store, id, None, kind);
                unknown.insert(found.map(drop))
            }
        };
        match answer {
            Ok(()) => Ok(()),
            failed => Err(new_errors(failed)),
        }
    }

    /// Checks a reference to a contract and everything that the contract refers to.
    pub(crate) fn contract(
        &mut self,
        id: &str,
        version: &str,
    ) -> Result<&Obligations, Vec<ValidatorError>> {
        let question = (id.to_owned(), version.to_owned());
        if !self.contracts.contains_key(&question) {
            let answer = self.read_contract(id, version);
            self.contracts.insert(question.clone(), answer);
        }
        match self.contracts.get_mut(&question).expect("just answered") {
            Ok(obligations) => Ok(obligations),
            failed => Err(new_errors(failed)),
        }
    }

    fn read_contract(
        &mut self,
        id: &str,
        version: &str,
    ) -> Result<Obligations, Vec<ValidatorError>> {
        let kind = DocumentKind::BehavioralContract;
        let record = resolve_document(self.validator, self.store, id, Some(version), kind)?;
        let contract: BehavioralContract = serde_json::from_slice(&record.bytes)
            .map_err(|_| vec![decode_error(Some(id), Some(version))])?;
        super::semantic::check_contract(&contract, self)?;
        Ok(contract
            .obligations
            .into_iter()
            .map(|obligation| (obligation.obligation_id, obligation.behavioral_fidelity))
            .collect())
    }
}

/// All errors of an answer the first time. After that only those without a place, because they
/// belong to the reference. The others would repeat what the document itself has wrong.
fn new_errors<T>(answer: &mut Result<T, Vec<ValidatorError>>) -> Vec<ValidatorError> {
    let Err(errors) = answer else {
        return Vec::new();
    };
    let every_time = errors.iter().filter(|error| error.field_path.is_none());
    let every_time = every_time.cloned().collect();
    mem::replace(errors, every_time)
}
