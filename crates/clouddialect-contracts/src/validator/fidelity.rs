use std::borrow::Cow;

use super::{lookups::Lookups, shortened::shortened};
use crate::{
    BehavioralFidelity, ContractRef, DocumentStore, ErrorCategory, ManifestFidelity, PackManifest,
    Validator, ValidatorError,
};

/// Checks cross-document fidelity through the explicit active validator/store.
/// Callers must separately enforce local manifest rules; no result grants
/// execution authority, authenticates observations or accepts a transformation.
pub fn check_fidelity_mapping(
    manifest: &PackManifest,
    store: &dyn DocumentStore,
    validator: &Validator,
) -> Vec<ValidatorError> {
    check_fidelity(manifest, &mut Lookups::new(validator, store))
}

pub(crate) fn check_fidelity(
    manifest: &PackManifest,
    lookups: &mut Lookups,
) -> Vec<ValidatorError> {
    let mut errors = Vec::new();
    for (index, operation) in manifest.operations.iter().enumerate() {
        if operation.behavioral_fidelity == ManifestFidelity::Unsupported {
            continue;
        }
        let reference_path = super::structural::property_path("contracts", &operation.id);
        let Some(reference) = manifest.contracts.get(&operation.id) else {
            errors.push(error(
                manifest,
                ErrorCategory::UnresolvableReference,
                format!("{reference_path}.id"),
                "Operation has no exact contract binding".to_owned(),
            ));
            continue;
        };
        let obligations = match lookups.contract(&reference.id, &reference.format_version) {
            Ok(obligations) => obligations,
            Err(diagnostics) => {
                errors.extend(at_binding(
                    manifest,
                    &reference_path,
                    reference,
                    diagnostics,
                ));
                continue;
            }
        };
        for (place, (obligation, declared)) in obligations.iter().enumerate() {
            let permitted = match operation.behavioral_fidelity {
                ManifestFidelity::Full => *declared == BehavioralFidelity::EquivalentWithinContract,
                ManifestFidelity::Partial => matches!(
                    declared,
                    BehavioralFidelity::EquivalentWithinContract
                        | BehavioralFidelity::AdaptationRequired
                ),
                ManifestFidelity::Unsupported => unreachable!("unsupported operations skipped"),
            };
            if !permitted {
                let mode = if operation.behavioral_fidelity == ManifestFidelity::Full {
                    "full"
                } else {
                    "partial"
                };
                let fidelity = match declared {
                    BehavioralFidelity::EquivalentWithinContract => "equivalent-within-contract",
                    BehavioralFidelity::AdaptationRequired => "adaptation-required",
                    BehavioralFidelity::ArchitecturalChangeRequired => {
                        "architectural-change-required"
                    }
                    BehavioralFidelity::Unsupported => "unsupported",
                    BehavioralFidelity::Unknown => "unknown",
                };
                // A shortened identifier may no longer tell two obligations apart.
                let place = match shortened(obligation) {
                    Cow::Owned(_) => format!(" (obligations[{place}])"),
                    Cow::Borrowed(_) => String::new(),
                };
                errors.push(error(manifest, ErrorCategory::Semantic,
                    format!("operations[{index}].behavioral_fidelity"),
                    format!("manifest operation {:?} declares fidelity '{mode}' but contract obligation {:?}{place} has fidelity '{fidelity}'", shortened(&operation.id), shortened(obligation))));
            }
        }
    }
    errors
}

/// Failures without a place belong to the manifest's reference. The others describe the
/// referenced document and keep their place in it.
pub(crate) fn at_binding(
    manifest: &PackManifest,
    path: &str,
    reference: &ContractRef,
    diagnostics: Vec<ValidatorError>,
) -> impl Iterator<Item = ValidatorError> {
    diagnostics.into_iter().map(move |found| {
        if found.field_path.is_some() {
            return found;
        }
        let description = format!(
            "{} (referenced document {:?}, format version {:?})",
            found.description,
            shortened(&reference.id),
            shortened(&reference.format_version)
        );
        error(manifest, found.category, format!("{path}.id"), description)
    })
}

fn error(
    manifest: &PackManifest,
    category: ErrorCategory,
    path: String,
    description: String,
) -> ValidatorError {
    ValidatorError {
        document_id: Some(shortened(&manifest.pack.id).into_owned()),
        format_version: None,
        category,
        field_path: Some(path),
        description,
        byte_offset: None,
    }
}
