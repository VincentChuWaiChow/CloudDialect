//! Local and scoped semantic TOML validation, never execution admission.

use std::{collections::BTreeSet, sync::OnceLock};

use regex::Regex;
use semver::{Version, VersionReq};
use toml::de::{DeTable, DeValue};

use super::{ManifestFidelity, ManifestOutcome, ManifestValidationResult, PackManifest};
use crate::{
    CatalogSnapshot, DocumentStore, ErrorCategory, SemanticOutcome, SemanticResult, Validator,
    ValidatorError,
    validator::{at_binding, check_fidelity, lookups::Lookups, shortened::shortened},
};

/// Owns the explicitly supplied catalog for validation phases. The local phase
/// checks declaration syntax, not catalog compatibility or external documents.
pub struct ManifestValidator {
    snapshot: CatalogSnapshot,
}

impl ManifestValidator {
    pub fn new(snapshot: CatalogSnapshot) -> Self {
        Self { snapshot }
    }

    /// Local validity precedes exact project-store references and fidelity.
    /// Semantic success authenticates neither observations nor approval.
    pub fn validate_manifest_semantic(
        &self,
        toml_bytes: &[u8],
        store: &dyn DocumentStore,
    ) -> SemanticResult {
        let (local, manifest) = Self::check_local(toml_bytes);
        let Some(manifest) = manifest else {
            return failed(None, local.structural_errors);
        };
        if local.outcome == ManifestOutcome::Fail {
            return failed(Some(manifest.pack.id), local.semantic_errors);
        }
        let validator = Validator::new(self.snapshot.clone());
        let mut lookups = Lookups::new(&validator, store);
        let mut errors = check_fidelity(&manifest, &mut lookups);
        // Full/partial bindings have already been resolved by the fidelity
        // checker. Explicit unsupported/orphan references still must resolve.
        for (key, reference) in &manifest.contracts {
            if manifest
                .operations
                .iter()
                .any(|op| op.id == *key && op.behavioral_fidelity != ManifestFidelity::Unsupported)
            {
                continue;
            }
            if let Err(found) = lookups.contract(&reference.id, &reference.format_version) {
                let path = property_path("contracts", key);
                errors.extend(at_binding(&manifest, &path, reference, found));
            }
        }
        errors
            .sort_by(|a, b| (&a.field_path, &a.description).cmp(&(&b.field_path, &b.description)));
        SemanticResult {
            document_id: Some(manifest.pack.id),
            outcome: if errors.is_empty() {
                SemanticOutcome::Pass
            } else {
                SemanticOutcome::Fail
            },
            errors,
        }
    }

    /// Validates local rules without granting capabilities or checking fidelity.
    pub fn validate_manifest(&self, toml_bytes: &[u8]) -> ManifestValidationResult {
        Self::check_local(toml_bytes).0
    }

    /// Also returns the manifest, unless it could not be read.
    fn check_local(toml_bytes: &[u8]) -> (ManifestValidationResult, Option<PackManifest>) {
        // The parser's Display/message may contain attacker-controlled data.
        const UNDECODABLE: &str = "Manifest could not decode as the required TOML structure";
        let text = match std::str::from_utf8(toml_bytes) {
            Ok(text) => text,
            Err(error) => return unparseable(Some(error.valid_up_to()), UNDECODABLE),
        };
        let undecodable =
            |error: toml::de::Error| unparseable(error.span().map(|span| span.start), UNDECODABLE);
        match DeTable::parse(text).map(|document| too_deep(document.into_inner())) {
            Ok(None) => {}
            Ok(offset) => {
                return unparseable(offset, "Manifest nests a value more than 128 levels deep");
            }
            Err(error) => return undecodable(error),
        }
        let manifest: PackManifest = match toml::from_str(text) {
            Ok(manifest) => manifest,
            Err(error) => return undecodable(error),
        };
        if let Some(offset) = toml_1_1_syntax(text) {
            return unparseable(
                Some(offset),
                "Manifest uses syntax that TOML 1.0 does not have",
            );
        }
        let mut errors = Vec::new();
        let mut report = |path: &str, category, description: &str| {
            errors.push(ValidatorError {
                document_id: Some(shortened(&manifest.pack.id).into_owned()),
                // A pack release is not a document-format revision.
                format_version: None,
                category,
                field_path: Some(path.into()),
                description: description.into(),
                byte_offset: None,
            });
        };
        static PACK_ID: OnceLock<Regex> = OnceLock::new();
        let pack_id = PACK_ID.get_or_init(|| {
            Regex::new(r"\A[a-z][a-z0-9-]*(\.[a-z][a-z0-9-]*)+\z")
                .expect("fixed reverse-domain grammar")
        });
        if !pack_id.is_match(&manifest.pack.id) {
            report(
                "pack.id",
                ErrorCategory::Semantic,
                "Pack identifier must use the reverse-domain grammar",
            );
        }
        for (path, value) in [
            ("pack.name", &manifest.pack.name),
            ("pack.description", &manifest.pack.description),
            ("source.cloud", &manifest.source.cloud),
            ("source.service", &manifest.source.service),
            ("source.language", &manifest.source.language),
            ("target.cloud", &manifest.target.cloud),
            ("target.service", &manifest.target.service),
        ] {
            if value.is_empty() {
                report(
                    path,
                    ErrorCategory::Semantic,
                    "Manifest field must not be empty",
                );
            }
        }
        for (path, version) in [
            ("pack.version", &manifest.pack.version),
            (
                "compatibility.catalog_min",
                &manifest.compatibility.catalog_min,
            ),
            (
                "compatibility.catalog_max",
                &manifest.compatibility.catalog_max,
            ),
            (
                "schema_refs.contract_schema_version",
                &manifest.schema_refs.contract_schema_version,
            ),
            (
                "schema_refs.evidence_record_schema_version",
                &manifest.schema_refs.evidence_record_schema_version,
            ),
            (
                "schema_refs.verification_result_schema_version",
                &manifest.schema_refs.verification_result_schema_version,
            ),
        ] {
            if let Err(category) = parse_version(version) {
                report(path, category, "Expected a supported SemVer 2.0.0 value");
            }
        }
        if let (Ok(min), Ok(max)) = (
            parse_version(&manifest.compatibility.catalog_min),
            parse_version(&manifest.compatibility.catalog_max),
        ) && min.cmp_precedence(&max).is_gt()
        {
            report(
                "compatibility.catalog_min",
                ErrorCategory::Semantic,
                "Minimum catalog version must not be above the maximum",
            );
        }
        for (key, reference) in &manifest.contracts {
            let path = property_path("contracts", key);
            if reference.id.is_empty() {
                report(
                    &format!("{path}.id"),
                    ErrorCategory::Semantic,
                    "Contract reference identifier must not be empty",
                );
            }
            if let Err(category) = parse_version(&reference.format_version) {
                report(
                    &format!("{path}.format_version"),
                    category,
                    "Expected a supported SemVer 2.0.0 value",
                );
            }
        }
        let mut operation_ids = BTreeSet::new();
        for (index, operation) in manifest.operations.iter().enumerate() {
            if operation.id.is_empty() {
                report(
                    &format!("operations[{index}].id"),
                    ErrorCategory::Semantic,
                    "Operation identifier must not be empty",
                );
            }
            for (field, list, text) in [
                (
                    "assumptions",
                    &operation.assumptions,
                    "Operation must list its assumptions, even if there are none",
                ),
                (
                    "limitations",
                    &operation.limitations,
                    "Operation must list its limitations, even if there are none",
                ),
            ] {
                if list.is_none() {
                    report(
                        &format!("operations[{index}].{field}"),
                        ErrorCategory::Semantic,
                        text,
                    );
                }
            }
            if !operation_ids.insert(&operation.id) {
                report(
                    &format!("operations[{index}].id"),
                    ErrorCategory::Semantic,
                    "Operation identifier must be unique",
                );
            }
        }
        if manifest.toolchain.is_empty()
            && manifest.operations.iter().any(|operation| {
                matches!(
                    operation.behavioral_fidelity,
                    ManifestFidelity::Full | ManifestFidelity::Partial
                )
            })
        {
            report(
                "toolchain",
                ErrorCategory::Semantic,
                "Full or partial operations require a nonempty toolchain",
            );
        }
        if VersionReq::parse(&manifest.source.language_version_range).is_err() {
            report(
                "source.language_version_range",
                ErrorCategory::Semantic,
                "Expected a Cargo SemVer version requirement",
            );
        }
        for (index, dependency) in manifest.toolchain.iter().enumerate() {
            if dependency.name.is_empty() {
                report(
                    &format!("toolchain[{index}].name"),
                    ErrorCategory::Semantic,
                    "Toolchain dependency name must not be empty",
                );
            }
            if VersionReq::parse(&dependency.version_range).is_err() {
                report(
                    &format!("toolchain[{index}].version_range"),
                    ErrorCategory::Semantic,
                    "Expected a Cargo SemVer version requirement",
                );
            }
        }
        if let Some(extension) = &manifest.x {
            if let Some(table) = extension.as_table() {
                for key in [
                    "pack",
                    "source",
                    "target",
                    "schema_refs",
                    "compatibility",
                    "capabilities",
                    "operations",
                    "toolchain",
                    "contracts",
                    "x",
                ] {
                    if table.contains_key(key) {
                        report(
                            &format!("x.{key}"),
                            ErrorCategory::Semantic,
                            "Extension field must not shadow a core top-level key",
                        );
                    }
                }
            } else {
                report(
                    "x",
                    ErrorCategory::Semantic,
                    "Extension section must be a TOML table",
                );
            }
        }
        match parse_version(&manifest.capabilities.format_version) {
            Ok(version) if version.cmp_precedence(&Version::new(1, 0, 0)).is_eq() => {}
            Ok(_) => report(
                "capabilities.format_version",
                ErrorCategory::UnsupportedVersion,
                "Capability declaration version is not supported",
            ),
            Err(category) => report(
                "capabilities.format_version",
                category,
                "Expected a supported SemVer 2.0.0 value",
            ),
        }
        let mut ids = BTreeSet::new();
        for (index, requirement) in manifest.capabilities.requirements.iter().enumerate() {
            let path = format!("capabilities.requirements[{index}]");
            for (field, value) in [
                ("id", &requirement.id),
                ("operation_id", &requirement.operation_id),
                ("resource", &requirement.resource),
                ("purpose", &requirement.purpose),
            ] {
                if value.is_empty() {
                    report(
                        &format!("{path}.{field}"),
                        ErrorCategory::Semantic,
                        "Capability requirement field must not be empty",
                    );
                }
            }
            if !ids.insert(&requirement.id) {
                report(
                    &format!("{path}.id"),
                    ErrorCategory::Semantic,
                    "Capability requirement identifier must be unique",
                );
            }
            if !requirement.operation_id.is_empty()
                && !manifest
                    .operations
                    .iter()
                    .any(|operation| operation.id == requirement.operation_id)
            {
                report(
                    &format!("{path}.operation_id"),
                    ErrorCategory::Semantic,
                    "Capability requirement must reference a declared operation",
                );
            }
        }
        errors.sort_by(|left, right| {
            left.field_path
                .cmp(&right.field_path)
                .then_with(|| left.description.cmp(&right.description))
        });
        let result = ManifestValidationResult {
            outcome: if errors.is_empty() {
                ManifestOutcome::Pass
            } else {
                ManifestOutcome::Fail
            },
            structural_errors: Vec::new(),
            semantic_errors: errors,
            warnings: Vec::new(),
        };
        (result, Some(manifest))
    }
}

fn failed(document_id: Option<String>, errors: Vec<ValidatorError>) -> SemanticResult {
    SemanticResult {
        document_id,
        outcome: SemanticOutcome::Fail,
        errors,
    }
}

fn unparseable(
    byte_offset: Option<usize>,
    description: &str,
) -> (ManifestValidationResult, Option<PackManifest>) {
    let result = ManifestValidationResult {
        outcome: ManifestOutcome::Fail,
        structural_errors: vec![ValidatorError {
            document_id: None,
            format_version: None,
            category: ErrorCategory::Unparseable,
            field_path: None,
            description: description.into(),
            byte_offset,
        }],
        semantic_errors: Vec::new(),
        warnings: Vec::new(),
    };
    (result, None)
}

/// Byte offset of the first value on level 129, if the document is that deep.
///
/// The parser allows 80 nested brackets and 80 parts in each key, so together about 6,500
/// levels. Converting or dropping such a value calls itself for every level, which can overflow
/// the stack. So this takes the document apart level by level.
fn too_deep(document: DeTable) -> Option<usize> {
    let mut level: Vec<_> = document.into_iter().map(|(_, value)| value).collect();
    let mut offset = None;
    let mut depth = 1;
    while !level.is_empty() {
        if depth == 129 {
            offset = level.iter().map(|value| value.span().start).min();
        }
        level = level
            .into_iter()
            .flat_map(|value| match value.into_inner() {
                DeValue::Table(table) => table.into_iter().map(|(_, value)| value).collect(),
                DeValue::Array(array) => array.into_iter().collect(),
                _ => Vec::new(),
            })
            .collect();
        depth += 1;
    }
    offset
}

/// Byte offset of the first syntax that TOML 1.1 added to TOML 1.0 (NFR-1.2).
///
/// The `toml` crate may read both, depending on the versions that are locked. `text` must be a
/// document that it has read: only there is every string and bracket known to be closed.
fn toml_1_1_syntax(text: &str) -> Option<usize> {
    static TOKEN: OnceLock<Regex> = OnceLock::new();
    static ESCAPE: OnceLock<Regex> = OnceLock::new();
    let tokens = TOKEN.get_or_init(|| {
        // Strings, comments, line ends, brackets and times. A sign marks the offset of a time.
        Regex::new(
            r##"(?s)"""(?:\\.|[^\\])*?"""+|"(?:\\.|[^"\\])*"|'''.*?'''+|'[^']*'|#[^\n]*|\r?\n|[\[\]{}]|[+-]?[0-9]{2}:[0-9]{2}(?::[0-9]{2})?"##,
        )
        .expect("fixed TOML token grammar")
    });
    let escapes = ESCAPE.get_or_init(|| Regex::new(r"(?s)\\.").expect("fixed escape grammar"));
    let mut open = Vec::new();
    tokens.find_iter(text).find_map(|token| {
        let (start, token) = (token.start(), token.as_str());
        match token.as_bytes()[0] {
            b'"' => escapes
                .find_iter(token)
                .find(|escape| [r"\e", r"\x"].contains(&escape.as_str()))
                .map(|escape| start + escape.start()),
            bracket @ (b'[' | b'{') => {
                open.push(bracket);
                None
            }
            b']' | b'}' => {
                // An array may end in a comma in TOML 1.0 too.
                let table = open.pop() == Some(b'{');
                (table && text[..start].trim_end().ends_with(',')).then_some(start)
            }
            b'#' | b'\r' | b'\n' => (open.last() == Some(&b'{')).then_some(start),
            // A time without seconds.
            b'0'..=b'9' => (token.len() == 5).then_some(start),
            _ => None,
        }
    })
}

fn parse_version(text: &str) -> Result<Version, ErrorCategory> {
    Version::parse(text).map_err(|_| {
        // Full SemVer syntax permits unbounded core integers. The approved
        // implementation profile supports u64; overflow is not malformed syntax.
        static GRAMMAR: OnceLock<Regex> = OnceLock::new();
        let grammar = GRAMMAR.get_or_init(|| {
            Regex::new(r"\A(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?\z")
                .expect("fixed SemVer grammar")
        });
        if grammar.is_match(text) { ErrorCategory::UnsupportedVersion } else { ErrorCategory::Version }
    })
}

fn property_path(parent: &str, key: &str) -> String {
    if !key.is_empty()
        && key
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
    {
        format!("{parent}.{key}")
    } else {
        format!(
            "{parent}[{}]",
            serde_json::to_string(key).expect("JSON string encoding")
        )
    }
}
