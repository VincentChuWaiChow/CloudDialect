//! Catalog inventory/identity checks. This is neither provenance nor a schema resolver.

use std::{
    collections::{BTreeMap, BTreeSet},
    error::Error,
    io,
};

use boon::{Compiler, Schemas, UrlLoader};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::{
    addresses::{dialect_addresses, external_address, identity},
    resources::CatalogSchemas,
};
use crate::{
    DocumentKind, ErrorCategory, RawObject, ValidatorError,
    documents::raw_objects::{RawFields, raw_object_model},
};

const INDEX_URI: &str = "https://schemas.clouddialect.io/catalog-index/1.0.0/schema.json";
const INDEX_SCHEMA: &[u8] =
    include_bytes!("../../../../catalog/schemas/catalog-index/1.0/schema.json");

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(try_from = "RawFields")]
pub struct CatalogIndex {
    #[serde(rename = "$schema", skip_serializing_if = "Option::is_none")]
    pub schema: Option<String>,
    pub format_version: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub required_extensions: Option<Vec<String>>,
    pub schemas: Vec<CatalogEntry>,
    pub resolver_resources: Vec<ResolverResource>,
    #[serde(flatten)]
    pub extensions: RawObject,
}

raw_object_model!(
    CatalogIndex,
    [format_version, schemas, resolver_resources],
    [schema => "$schema", required_extensions => "required_extensions"]
);

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(try_from = "RawFields")]
pub struct CatalogEntry {
    pub schema_id: String,
    pub document_type: DocumentKind,
    pub format_version: String,
    pub catalog_path: String,
    pub status: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub end_of_life_date: Option<String>,
    /// Unknown entry values retain their encoded JSON bytes, not policy authority.
    /// Struct-literal callers must supply this map, including when it is empty.
    #[serde(flatten)]
    pub extensions: RawObject,
}

raw_object_model!(
    CatalogEntry,
    [schema_id, document_type, format_version, catalog_path, status],
    [end_of_life_date => "end_of_life_date"]
);

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ResolverResource {
    pub schema_id: String,
    pub catalog_path: String,
}

// Bootstrap trusts the compiled-in index schema, never a selector in input bytes.
struct IndexSchemaLoader;

impl UrlLoader for IndexSchemaLoader {
    fn load(&self, url: &str) -> Result<Value, Box<dyn Error>> {
        if url != INDEX_URI {
            return Err(
                io::Error::new(io::ErrorKind::NotFound, "unlisted bootstrap schema").into(),
            );
        }
        Ok(serde_json::from_slice(INDEX_SCHEMA)?)
    }
}

impl CatalogIndex {
    /// Checks index shape and exact URI/path/material inventory from caller-owned bytes.
    /// Does not acquire files, authenticate material or freeze/digest it. The
    /// identities of nested resources are checked, but not schema validity.
    pub fn from_parts(
        index: &[u8],
        material: &BTreeMap<String, Vec<u8>>,
    ) -> Result<Self, ValidatorError> {
        let value = parse_json(index)?;
        let mut compiler = Compiler::new();
        compiler.use_loader(Box::new(IndexSchemaLoader));
        compiler.enable_format_assertions();
        let mut schemas = Schemas::new();
        let root = compiler
            .compile(INDEX_URI, &mut schemas)
            .map_err(|_| invalid("Bundled catalog-index schema could not compile"))?;
        schemas
            .validate(&value, root)
            .map_err(|_| invalid("Catalog index does not match its schema"))?;
        // Decode original members so duplicate core declarations cannot be
        // erased by the schema-checking Value before typed conversion.
        let parsed: Self = serde_json::from_slice(index)
            .map_err(|_| invalid("Catalog index fields could not decode"))?;
        if parsed.format_version != "1.0.0" {
            let mut error = invalid("Unsupported catalog index version");
            error.category = ErrorCategory::UnsupportedVersion;
            return Err(error);
        }
        if parsed.schema.as_deref().is_some_and(|uri| uri != INDEX_URI) {
            return Err(invalid(
                "Catalog index schema selector does not match its format",
            ));
        }
        for path in material.keys() {
            check_path(path)?;
        }
        // No other spelling of an address is free, nor is one of a built-in dialect.
        let mut uris: BTreeSet<_> = dialect_addresses().map(|uri| identity(&uri)).collect();
        let mut paths = BTreeSet::new();
        let mut kinds = BTreeSet::new();
        for entry in &parsed.schemas {
            let kind = kind_name(entry.document_type);
            let mut components = entry.format_version.split('.');
            // The trusted JSON Schema has already checked the full SemVer grammar.
            let directory = format!(
                "{}.{}",
                components.next().unwrap(),
                components.next().unwrap()
            );
            if entry.schema_id
                != format!(
                    "https://schemas.clouddialect.io/{kind}/{}/schema.json",
                    entry.format_version
                )
                || entry.catalog_path != format!("schemas/{kind}/{directory}/schema.json")
            {
                return Err(invalid(
                    "Application schema identity, kind, version and path disagree",
                ));
            }
            check_resource(
                &entry.schema_id,
                &entry.catalog_path,
                material,
                &mut uris,
                &mut paths,
                true,
            )?;
            kinds.insert(kind);
        }
        if kinds.len() != 5 {
            return Err(invalid(
                "Catalog must represent all five application document kinds",
            ));
        }
        for entry in &parsed.resolver_resources {
            if external_address(&entry.schema_id).as_ref() != Some(&entry.schema_id) {
                return Err(invalid(
                    "Resolver URI cannot be dispatched as an exact external resource",
                ));
            }
            check_resource(
                &entry.schema_id,
                &entry.catalog_path,
                material,
                &mut uris,
                &mut paths,
                false,
            )?;
        }
        CatalogSchemas::new(
            parsed
                .indexed()
                .map(|(uri, path)| (uri, material[path].as_slice())),
        )
        .check()
        .map_err(|problem| invalid(&problem))?;
        Ok(parsed)
    }

    /// The URI and the material path of every indexed application and support schema.
    pub(super) fn indexed(&self) -> impl Iterator<Item = (&str, &str)> {
        let application = self.schemas.iter();
        let support = self.resolver_resources.iter();
        application
            .map(|entry| (&entry.schema_id, &entry.catalog_path))
            .chain(support.map(|entry| (&entry.schema_id, &entry.catalog_path)))
            .map(|(uri, path)| (uri.as_str(), path.as_str()))
    }
}

fn kind_name(kind: DocumentKind) -> &'static str {
    match kind {
        DocumentKind::BehavioralContract => "behavioral-contract",
        DocumentKind::EvidenceRecord => "evidence-record",
        DocumentKind::VerificationResult => "verification-result",
        DocumentKind::CatalogIndex => "catalog-index",
        DocumentKind::ExtensionRegistry => "extension-registry",
    }
}

fn check_resource<'a>(
    uri: &str,
    path: &'a str,
    material: &BTreeMap<String, Vec<u8>>,
    uris: &mut BTreeSet<Vec<u8>>,
    paths: &mut BTreeSet<&'a str>,
    application: bool,
) -> Result<(), ValidatorError> {
    check_path(path)?;
    if !uris.insert(identity(uri)) || !paths.insert(path) {
        return Err(invalid(
            "Catalog contains a duplicate URI or aliased material path",
        ));
    }
    let bytes = material
        .get(path)
        .ok_or_else(|| invalid("Catalog material is missing"))?;
    let value = parse_json(bytes)?;
    if !(value.is_object() || value.is_boolean()) {
        return Err(invalid(
            "Catalog schema material must be an object or boolean",
        ));
    }
    let id = value.get("$id");
    if (application || id.is_some()) && id.and_then(Value::as_str) != Some(uri) {
        return Err(invalid(
            "Catalog material schema identity does not match its entry",
        ));
    }
    Ok(())
}

fn check_path(path: &str) -> Result<(), ValidatorError> {
    if path == "index.json"
        || path.contains(['\\', ':', '\0'])
        || path
            .split('/')
            .any(|part| part.is_empty() || part == "." || part == "..")
    {
        return Err(invalid(
            "Catalog material path is not a canonical relative path",
        ));
    }
    Ok(())
}

fn parse_json(bytes: &[u8]) -> Result<Value, ValidatorError> {
    serde_json::from_slice(bytes).map_err(|error| {
        let line_start = bytes
            .split_inclusive(|byte| *byte == b'\n')
            .take(error.line().saturating_sub(1))
            .map(<[u8]>::len)
            .sum::<usize>();
        ValidatorError {
            document_id: None,
            format_version: None,
            category: ErrorCategory::Unparseable,
            field_path: None,
            description: "Catalog JSON could not parse".to_owned(),
            byte_offset: Some((line_start + error.column().saturating_sub(1)).min(bytes.len())),
        }
    })
}

fn invalid(description: &str) -> ValidatorError {
    ValidatorError {
        document_id: None,
        format_version: None,
        category: ErrorCategory::Structural,
        field_path: None,
        description: description.to_owned(),
        byte_offset: None,
    }
}
