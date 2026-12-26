//! Req 1.3 for the two JSON Schemas that a behavioral contract holds, `inputs` and `outputs`.
//!
//! The policy stands in docs/compatibility-policy.md under "References in inputs and outputs". In
//! short: a field is a JSON Schema document without an address, every address belongs to one
//! schema, and a reference must lead to a schema in the field, in the catalog or in a JSON Schema
//! dialect that the pinned engine has built in. Nothing is fetched.
//!
//! The engine decides what an address is, and it alone can look into its dialects. It compiles
//! neither a field nor a catalog schema here, because it stops at its first error, skips
//! definitions that nothing uses, refuses valid patterns that Rust cannot run, and takes
//! quadratic time.

use std::collections::BTreeMap;

use boon::{CompileError, Compiler, Schemas};
use serde::Deserialize;

use super::structural::instance_path;
use crate::{
    CatalogSnapshot,
    schema::{
        CatalogSchemas, Found, NEWEST_DRAFT, Node, Problem, engine_without_catalog, is_dialect,
        is_marked, percent_decode, split_fragment,
    },
};

/// The first problem in each field, as its path and description. A path can be as long as the
/// document, so a list of every problem could be far longer than the document.
pub(super) fn unresolvable_references(
    document: &[u8],
    snapshot: &CatalogSnapshot,
) -> Vec<(String, String)> {
    #[derive(Deserialize)]
    struct Fields {
        inputs: Option<Node>,
        outputs: Option<Node>,
    }
    let Fields { inputs, outputs } =
        serde_json::from_slice(document).expect("the caller has parsed these bytes");
    let mut bundled = Bundled {
        catalog: &CatalogSchemas::new(snapshot.schemas()),
        found: BTreeMap::new(),
        engine: engine_without_catalog(),
        compiled: Schemas::new(),
    };
    [("inputs", inputs), ("outputs", outputs)]
        .into_iter()
        .filter_map(|(name, field)| {
            let field = field?;
            let (value, problem) = check(&field, &mut bundled).err()?;
            let mut tokens = field.path_to(value).expect("part of the field");
            tokens.reverse();
            Some((instance_path(name.to_owned(), &tokens), problem))
        })
        .collect()
}

fn check<'a, 'b: 'a>(field: &'a Node, bundled: &mut Bundled<'b>) -> Result<(), Problem<'a>> {
    let found = Found::new("", field, &bundled.catalog.taken, NEWEST_DRAFT)?;
    for &(keyword, value, resource) in &found.references {
        let Node::Text(reference) = value else {
            return Err((value, format!("{keyword} must be a string")));
        };
        let mut elsewhere = |address: &str, fragment: &str| bundled.has(address, fragment);
        // The validator must already know a dialect; a field cannot supply its own.
        let (resolves, here) = if keyword == "$schema" {
            let (address, fragment) = split_fragment(reference);
            (elsewhere(address, fragment), "")
        } else {
            let resolves = found.resolves(reference, resource, elsewhere);
            (resolves, "under a JSON Schema keyword of this field, ")
        };
        if !resolves {
            let problem = format!(
                "{reference:?} leads to no single schema {here}in the bundled catalog or in a built-in JSON Schema dialect"
            );
            return Err((value, problem));
        }
    }
    Ok(())
}

/// The schemas that the validator brings along.
struct Bundled<'a> {
    /// The catalog in use.
    catalog: &'a CatalogSchemas<'a>,
    /// What each address leads to in the catalog, if anything.
    found: BTreeMap<String, Option<Found<'a>>>,
    /// For the dialects.
    engine: Compiler,
    compiled: Schemas,
}

impl Bundled<'_> {
    fn has(&mut self, address: &str, fragment: &str) -> bool {
        let found = self.found.entry(address.to_owned()).or_insert_with(|| {
            let found = self.catalog.read(address)?.map_err(|(_, problem)| problem);
            Some(found.expect("a catalog with a problem is not admitted"))
        });
        if let Some(found) = found {
            return found.has(0, fragment);
        }
        let Ok(place) = String::from_utf8(percent_decode(fragment)) else {
            return false;
        };
        if !is_dialect(address) || !is_marked(&place) {
            return false;
        }
        let reference = format!("{address}#{fragment}");
        if self.engine.compile(&reference, &mut self.compiled).is_err() {
            return false;
        }
        // Up to Draft 2019-09 a list can stand in place of a schema. The engine takes it for one.
        let first = self
            .engine
            .compile(&format!("{reference}/0"), &mut self.compiled);
        !place.starts_with('/') || matches!(first, Err(CompileError::JsonPointerNotFound(_)))
    }
}
