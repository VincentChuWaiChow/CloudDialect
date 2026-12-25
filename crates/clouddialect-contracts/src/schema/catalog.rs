//! Catalog inventory/identity checks. This is neither provenance nor a schema resolver.

use std::{
    collections::{BTreeMap, BTreeSet},
    error::Error,
    io,
    rc::Rc,
};

use boon::{CompileError, Compiler, Schemas, UrlLoader};
use serde::{Deserialize, Serialize};
use serde_json::Value;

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
    /// pinned engine probes resource identities, not schema validity.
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
        check_resource_identities(&parsed, material)?;
        Ok(parsed)
    }
}

/// The JSON Schema dialects that the pinned engine has built in, with the documents they consist
/// of. It knows each one under both prefixes, and no catalog can replace one.
const DIALECT_PREFIXES: [&str; 2] = ["http://json-schema.org/", "https://json-schema.org/"];
const DIALECTS: [&str; 20] = [
    "schema",
    "draft-04/schema",
    "draft-06/schema",
    "draft-07/schema",
    "draft/2019-09/schema",
    "draft/2019-09/meta/applicator",
    "draft/2019-09/meta/content",
    "draft/2019-09/meta/core",
    "draft/2019-09/meta/format",
    "draft/2019-09/meta/meta-data",
    "draft/2019-09/meta/validation",
    "draft/2020-12/schema",
    "draft/2020-12/meta/applicator",
    "draft/2020-12/meta/content",
    "draft/2020-12/meta/core",
    "draft/2020-12/meta/format-annotation",
    "draft/2020-12/meta/format-assertion",
    "draft/2020-12/meta/meta-data",
    "draft/2020-12/meta/unevaluated",
    "draft/2020-12/meta/validation",
];

pub(crate) fn dialect_addresses() -> impl Iterator<Item = String> {
    DIALECT_PREFIXES
        .iter()
        .flat_map(|prefix| DIALECTS.map(|path| format!("{prefix}{path}")))
}

/// Whether this is the address of such a document, and always of the same one: the address with
/// no version means the newest dialect.
pub(crate) fn is_dialect(address: &str) -> bool {
    let mut paths = DIALECT_PREFIXES
        .iter()
        .filter_map(|prefix| address.strip_prefix(prefix));
    paths.any(|path| path != "schema" && DIALECTS.contains(&path))
}

/// What all spellings of an address have in common. Implementations disagree on whether the case
/// of a letter, percent-encoding and an empty query make another address.
pub(crate) fn identity(address: &str) -> Vec<u8> {
    let mut bytes = percent_decode(address).to_ascii_lowercase();
    while bytes.last() == Some(&b'?') {
        bytes.pop();
    }
    bytes
}

/// Decodes `%XX`. A stray `%` stays as it is, as in the engine.
pub(crate) fn percent_decode(text: &str) -> Vec<u8> {
    let mut bytes = Vec::with_capacity(text.len());
    let mut rest = text.as_bytes();
    while let [byte, tail @ ..] = rest {
        let digit = |index: usize| {
            tail.get(index)
                .and_then(|digit| char::from(*digit).to_digit(16))
        };
        if let (b'%', Some(high), Some(low)) = (byte, digit(0), digit(1)) {
            bytes.push(u8::try_from(high * 16 + low).expect("two hex digits"));
            rest = &tail[2..];
        } else {
            bytes.push(*byte);
            rest = tail;
        }
    }
    bytes
}

struct IdentityProbeLoader(Rc<BTreeMap<String, Value>>);

impl UrlLoader for IdentityProbeLoader {
    fn load(&self, url: &str) -> Result<Value, Box<dyn Error>> {
        self.0.get(url).cloned().ok_or_else(|| {
            io::Error::new(io::ErrorKind::NotFound, "Unlisted identity probe resource").into()
        })
    }
}

fn check_resource_identities(
    index: &CatalogIndex,
    material: &BTreeMap<String, Vec<u8>>,
) -> Result<(), ValidatorError> {
    let resources = Rc::new(
        index
            .schemas
            .iter()
            .map(|entry| (&entry.schema_id, &entry.catalog_path))
            .chain(
                index
                    .resolver_resources
                    .iter()
                    .map(|entry| (&entry.schema_id, &entry.catalog_path)),
            )
            .map(|(uri, path)| Ok((uri.clone(), parse_json(&material[path])?)))
            .collect::<Result<BTreeMap<_, _>, ValidatorError>>()?,
    );
    let dialects: Vec<_> = dialect_addresses().collect();
    for (uri, original) in resources.iter() {
        let mut probe = original.clone();
        let Some(object) = probe.as_object_mut() else {
            continue;
        };
        // Temporary siblings make the pinned engine detect indexed/nested ID
        // collisions using its own draft traversal and normalized URL joining.
        // `definitions` is a schema container in every draft Boon supports;
        // IDs in instance data (e.g. const/examples) are not recursively scanned.
        let definitions = object
            .entry("definitions")
            .or_insert_with(|| Value::Object(Default::default()));
        if !definitions.is_object() {
            // The engine finds no resources in a non-object container. Changing
            // only the probe lets it inspect IDs elsewhere even in invalid schemas.
            *definitions = Value::Object(Default::default());
        }
        let definitions = definitions.as_object_mut().unwrap();
        let others = resources.keys().filter(|id| *id != uri).chain(&dialects);
        for (position, other_uri) in others.enumerate() {
            let mut key = format!("__clouddialect_identity_probe_{position}");
            while definitions.contains_key(&key) {
                key.push('_');
            }
            definitions.insert(key, serde_json::json!({"$id": other_uri, "id": other_uri}));
        }
        let mut compiler = Compiler::new();
        compiler.use_loader(Box::new(IdentityProbeLoader(Rc::clone(&resources))));
        compiler
            .add_resource(uri, probe)
            .map_err(|_| invalid("Catalog resource identity could not be probed"))?;
        // The engine reads members in random order and stops at the first problem, so any problem
        // with a name can hide a collision, and such a resource never compiles anyway. Other
        // compilation errors retain the existing lazy schema-validity boundary. Probe
        // copies/compiled output never become snapshot material.
        if matches!(
            compiler.compile(uri, &mut Schemas::new()),
            Err(CompileError::DuplicateId { .. }
                | CompileError::DuplicateAnchor { .. }
                | CompileError::ParseIdError { .. }
                | CompileError::ParseAnchorError { .. })
        ) {
            return Err(invalid(
                "Catalog contains a conflicting schema resource identity",
            ));
        }
    }
    Ok(())
}

/// The pinned engine with nothing but its built-in dialects. Left alone, it would read files.
pub(crate) fn engine_without_catalog() -> Compiler {
    struct LoadsNothing;
    impl UrlLoader for LoadsNothing {
        fn load(&self, _: &str) -> Result<Value, Box<dyn Error>> {
            Err(io::Error::new(io::ErrorKind::NotFound, "Not a built-in dialect").into())
        }
    }
    let mut compiler = Compiler::new();
    compiler.use_loader(Box::new(LoadsNothing));
    compiler
}

/// The address that the pinned engine would have to load, in its normal form. `None` if it loads
/// nothing: it has that dialect built in, or it cannot read the address.
///
/// A schema needs an address that comes back unchanged; the engine would replace any other.
pub(crate) fn external_address(uri: &str) -> Option<String> {
    match engine_without_catalog().compile(uri, &mut Schemas::new()) {
        Err(CompileError::LoadUrlError { url, .. }) => Some(url),
        _ => None,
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
