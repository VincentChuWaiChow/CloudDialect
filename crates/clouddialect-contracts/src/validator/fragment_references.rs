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

use std::{
    cell::OnceCell,
    collections::{BTreeMap, BTreeSet, btree_map::Entry},
    fmt, ptr,
};

use boon::{CompileError, Compiler, InstanceToken, Schemas};
use serde::{
    Deserialize, Deserializer,
    de::{MapAccess, SeqAccess, Visitor},
};

use super::structural::instance_path;
use crate::{
    CatalogSnapshot,
    schema::{dialect_addresses, engine_without_catalog, external_address, is_dialect},
};

/// Every relative address is joined to a copy of its base, so without a limit a small document
/// could take gigabytes. The catalog's own addresses have about 70 bytes.
const LONGEST_ADDRESS: usize = 512;

/// `serde_json` reads no document that nests deeper, so a JSON Pointer with more steps leads
/// nowhere. The engine recurses for each step and would overflow the stack.
const DEEPEST_PLACE: usize = 128;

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
    let mut taken: BTreeSet<_> = dialect_addresses().map(|uri| identity(&uri)).collect();
    taken.extend(snapshot.schemas().map(|(uri, _)| identity(uri)));
    let mut bundled = Bundled {
        taken: &taken,
        catalog: &snapshot
            .schemas()
            .map(|(uri, bytes)| (uri, (bytes, OnceCell::new())))
            .collect(),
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

/// The value at fault and what is wrong with it.
type Problem<'a> = (&'a Node, String);

fn check<'a, 'b: 'a>(field: &'a Node, bundled: &mut Bundled<'b>) -> Result<(), Problem<'a>> {
    let found = Found::new("", field, bundled.taken)?;
    for &(keyword, value, resource) in &found.references {
        let Node::Text(reference) = value else {
            return Err((value, format!("{keyword} must be a string")));
        };
        // The validator must already know a dialect; a field cannot supply its own.
        let (resolves, here) = if keyword == "$schema" {
            let (address, fragment) = split_fragment(reference);
            (bundled.has(address, fragment), "")
        } else {
            let resolves = found.resolves(reference, resource, bundled);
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
    /// The identity of each of their addresses.
    taken: &'a BTreeSet<Vec<u8>>,
    /// The catalog in use. A schema is parsed when a reference first leads there.
    catalog: &'a BTreeMap<&'a str, (&'a [u8], OnceCell<Node>)>,
    /// What a walk finds in each of those, or nothing if the schema breaks the rules for a field.
    found: BTreeMap<&'a str, Option<Found<'a>>>,
    /// For the dialects.
    engine: Compiler,
    compiled: Schemas,
}

impl Bundled<'_> {
    fn has(&mut self, address: &str, fragment: &str) -> bool {
        if let Some((address, (bytes, parsed))) = self.catalog.get_key_value(address) {
            let found = self.found.entry(address).or_insert_with(|| {
                let parse = || serde_json::from_slice(bytes).expect("the snapshot has parsed them");
                Found::new(address, parsed.get_or_init(parse), self.taken).ok()
            });
            return found.as_ref().is_some_and(|found| found.has(0, fragment));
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

/// A JSON value that keeps repeated members, so that one cannot hide another.
enum Node {
    Object(BTreeMap<String, Vec<Node>>),
    Array(Vec<Node>),
    Text(String),
    Bool,
    Other,
}

impl<'de> Deserialize<'de> for Node {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct NodeVisitor;
        impl<'de> Visitor<'de> for NodeVisitor {
            type Value = Node;

            fn expecting(&self, formatter: &mut fmt::Formatter) -> fmt::Result {
                formatter.write_str("a JSON value")
            }

            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Node, A::Error> {
                let mut members = BTreeMap::<_, Vec<_>>::new();
                while let Some((name, value)) = map.next_entry()? {
                    members.entry(name).or_default().push(value);
                }
                Ok(Node::Object(members))
            }

            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Node, A::Error> {
                let mut items = Vec::new();
                while let Some(item) = seq.next_element()? {
                    items.push(item);
                }
                Ok(Node::Array(items))
            }

            fn visit_str<E>(self, text: &str) -> Result<Node, E> {
                Ok(Node::Text(text.to_owned()))
            }

            fn visit_bool<E>(self, _: bool) -> Result<Node, E> {
                Ok(Node::Bool)
            }

            fn visit_i64<E>(self, _: i64) -> Result<Node, E> {
                Ok(Node::Other)
            }

            fn visit_u64<E>(self, _: u64) -> Result<Node, E> {
                Ok(Node::Other)
            }

            fn visit_f64<E>(self, _: f64) -> Result<Node, E> {
                Ok(Node::Other)
            }

            fn visit_unit<E>(self) -> Result<Node, E> {
                Ok(Node::Other)
            }
        }
        deserializer.deserialize_any(NodeVisitor)
    }
}

impl Node {
    /// Follows a JSON Pointer, through the last copy of a repeated member.
    fn at(&self, pointer: &str) -> Option<&Self> {
        let mut escapes = pointer.split('~').skip(1);
        if escapes.any(|escape| !escape.starts_with(['0', '1'])) {
            return None;
        }
        let mut tokens = pointer.split('/').skip(1);
        tokens.try_fold(self, |node, token| match node {
            Self::Object(members) => {
                let name = token.replace("~1", "/").replace("~0", "~");
                members.get(&name)?.last()
            }
            Self::Array(items) => items.get(index(token)?),
            _ => None,
        })
    }

    /// The tokens that lead to `wanted`, the last one first.
    fn path_to(&self, wanted: &Self) -> Option<Vec<InstanceToken<'_>>> {
        if ptr::eq(self, wanted) {
            return Some(Vec::new());
        }
        let (mut path, token) = match self {
            Self::Object(members) => members.iter().find_map(|(name, values)| {
                let path = values.iter().find_map(|value| value.path_to(wanted))?;
                Some((path, InstanceToken::Prop(name.into())))
            }),
            Self::Array(items) => items.iter().enumerate().find_map(|(index, item)| {
                Some((item.path_to(wanted)?, InstanceToken::Item(index)))
            }),
            _ => None,
        }?;
        path.push(token);
        Some(path)
    }
}

/// The array index that a step of a JSON Pointer gives. "+1" and "01" are numbers but not indices.
fn index(step: &str) -> Option<usize> {
    let index: usize = step.parse().ok()?;
    (index.to_string() == step).then_some(index)
}

/// How a keyword of Draft 2020-12 or an earlier draft holds schemas.
enum Holds {
    One,
    Named,
    Listed,
    OneOrListed,
}

fn holds(keyword: &str) -> Option<Holds> {
    Some(match keyword {
        "$defs" | "definitions" | "dependencies" | "dependentSchemas" | "patternProperties"
        | "properties" => Holds::Named,
        "allOf" | "anyOf" | "oneOf" | "prefixItems" => Holds::Listed,
        "items" => Holds::OneOrListed,
        "additionalItems"
        | "additionalProperties"
        | "contains"
        | "contentSchema"
        | "else"
        | "if"
        | "not"
        | "propertyNames"
        | "then"
        | "unevaluatedItems"
        | "unevaluatedProperties" => Holds::One,
        _ => return None,
    })
}

/// Whether keywords mark this place as a schema. Draft 2020-12, section 9.4.2, calls other targets
/// undefined or says not to rely on them. An anchor always names a schema.
fn is_marked(place: &str) -> bool {
    let mut steps = place.split('/').skip(1).peekable();
    while let Some(keyword) = steps.next() {
        let marked = match holds(keyword) {
            Some(Holds::One) => true,
            Some(Holds::Named) => steps.next().is_some(),
            Some(Holds::Listed) => steps.next().and_then(index).is_some(),
            Some(Holds::OneOrListed) => {
                steps.next_if(|step| index(step).is_some());
                true
            }
            None => false,
        };
        if !marked {
            return false;
        }
    }
    place.matches('/').count() <= DEEPEST_PLACE
}

/// What a walk finds in a field or in a catalog schema, wherever a keyword puts a schema.
struct Found<'a> {
    /// The identity of each address that belongs to a schema elsewhere.
    taken: &'a BTreeSet<Vec<u8>>,
    /// The schemas that a reference can lead to. None is below a repeated member, because readers
    /// keep different copies of one.
    schemas: BTreeSet<*const Node>,
    /// Address and top of the document itself, and of each schema with its own `$id`. A field has
    /// no address.
    resources: Vec<(String, &'a Node)>,
    /// The position in `resources` that each `$id` leads to, by the identity of the address.
    addresses: BTreeMap<Vec<u8>, usize>,
    /// The schema that each anchor names, by the position in `resources` that it counts for.
    anchors: BTreeMap<(usize, String), &'a Node>,
    /// Keyword, value and the position in `resources` that it counts from.
    references: Vec<(&'a str, &'a Node, usize)>,
}

impl<'a> Found<'a> {
    fn new(
        address: &str,
        top: &'a Node,
        taken: &'a BTreeSet<Vec<u8>>,
    ) -> Result<Self, Problem<'a>> {
        let mut found = Self {
            taken,
            schemas: BTreeSet::new(),
            resources: vec![(address.to_owned(), top)],
            addresses: BTreeMap::new(),
            anchors: BTreeMap::new(),
            references: Vec::new(),
        };
        found.walk(top, 0, true)?;
        Ok(found)
    }

    /// `kept` is false below a repeated member.
    fn walk(
        &mut self,
        schema: &'a Node,
        mut resource: usize,
        kept: bool,
    ) -> Result<(), Problem<'a>> {
        if kept && matches!(schema, Node::Object(_) | Node::Bool) {
            self.schemas.insert(ptr::from_ref(schema));
        }
        let Node::Object(members) = schema else {
            return Ok(());
        };
        for keyword in ["$id", "$anchor", "$dynamicAnchor"] {
            let (value, text) = match members.get(keyword).map(Vec::as_slice) {
                Some([value @ Node::Text(text)]) => (value, text.as_str()),
                Some([_, second, ..]) => {
                    let problem = format!("A schema with more than one {keyword} is ambiguous");
                    return Err((second, problem));
                }
                _ => continue,
            };
            let mut anchor = text.to_owned();
            if keyword == "$id" {
                // Up to Draft 7, `$id` can also hold an anchor.
                let (uri, after) = split_fragment(text);
                let decoded = String::from_utf8(percent_decode(after));
                anchor = decoded.unwrap_or_else(|_| after.to_owned());
                // A catalog schema states the address that the index gives it.
                let (known, top) = &self.resources[resource];
                let repeats = !uri.is_empty() && uri == known && ptr::eq(schema, *top);
                if !repeats && (!uri.is_empty() || anchor.is_empty()) {
                    let address = self
                        .new_address(text, uri, resource)
                        .map_err(|problem| (value, problem))?;
                    resource = self.resources.len();
                    self.addresses.insert(identity(&address), resource);
                    self.resources.push((address, schema));
                }
            }
            if anchor.is_empty() {
                continue;
            }
            match self.anchors.entry((resource, anchor)) {
                Entry::Occupied(other) if !ptr::eq(*other.get(), schema) => {
                    let (_, anchor) = other.key();
                    let problem =
                        format!("{anchor:?} already names another schema of this address");
                    return Err((value, problem));
                }
                entry => {
                    entry.or_insert(schema);
                }
            }
        }
        for (keyword, values) in members {
            let kept = kept && values.len() == 1;
            for value in values {
                if matches!(
                    keyword.as_str(),
                    "$ref" | "$dynamicRef" | "$recursiveRef" | "$schema"
                ) {
                    self.references.push((keyword, value, resource));
                }
                match (holds(keyword), value) {
                    (Some(Holds::Named), Node::Object(named)) => {
                        for schemas in named.values() {
                            for schema in schemas {
                                self.walk(schema, resource, kept && schemas.len() == 1)?;
                            }
                        }
                    }
                    (Some(Holds::Listed | Holds::OneOrListed), Node::Array(list)) => {
                        for schema in list {
                            self.walk(schema, resource, kept)?;
                        }
                    }
                    (Some(Holds::One | Holds::OneOrListed), schema) => {
                        self.walk(schema, resource, kept)?;
                    }
                    _ => {}
                }
            }
        }
        Ok(())
    }

    /// The address that an `$id` gives, or why it cannot give one. No other schema that a field
    /// can see may have it, and it has one spelling, so that two schemas cannot hide that they
    /// share it.
    fn new_address(&self, id: &str, uri: &str, resource: usize) -> Result<String, String> {
        let Some(address) = join(&self.resources[resource].0, uri) else {
            return Err(format!(
                "{id:?} is a relative address, and no $id around it has a host that could complete it"
            ));
        };
        if address.len() > LONGEST_ADDRESS {
            return Err(format!(
                "$id gives an address of more than {LONGEST_ADDRESS} bytes"
            ));
        }
        let is_readable = match external_address(&address) {
            Some(normal) if normal != address => {
                return Err(format!(
                    "The address of this $id must be written {normal:?}"
                ));
            }
            normal => normal.is_some(),
        };
        let identity = identity(&address);
        let owner = if self.addresses.contains_key(&identity) {
            "another schema in this field"
        } else if self.taken.contains(&identity) {
            "the bundled catalog or a built-in JSON Schema dialect"
        } else if is_readable {
            return Ok(address);
        } else {
            return Err(format!(
                "{address:?} is not an address that a schema can have here"
            ));
        };
        Err(format!(
            "{address:?} belongs to {owner}, in this or in another spelling"
        ))
    }

    fn resolves(&self, reference: &str, resource: usize, bundled: &mut Bundled) -> bool {
        let (uri, fragment) = split_fragment(reference);
        if uri.is_empty() {
            return self.has(resource, fragment);
        }
        let Some(address) = join(&self.resources[resource].0, uri) else {
            return false;
        };
        match self.addresses.get(&identity(&address)) {
            Some(target) => self.resources[*target].0 == address && self.has(*target, fragment),
            None => bundled.has(&address, fragment),
        }
    }

    /// Whether a fragment leads to a schema from the top of a resource.
    fn has(&self, resource: usize, fragment: &str) -> bool {
        let Ok(place) = String::from_utf8(percent_decode(fragment)) else {
            return false;
        };
        let schema = if place.is_empty() || place.starts_with('/') {
            self.resources[resource].1.at(&place)
        } else {
            self.anchors.get(&(resource, place)).copied()
        };
        schema.is_some_and(|schema| self.schemas.contains(&ptr::from_ref(schema)))
    }
}

/// The address and what follows `#`. Either can be empty.
fn split_fragment(reference: &str) -> (&str, &str) {
    reference.split_once('#').unwrap_or((reference, ""))
}

/// What all spellings of an address have in common. Implementations disagree on whether the case
/// of a letter, percent-encoding and an empty query make another address.
fn identity(address: &str) -> Vec<u8> {
    let mut bytes = percent_decode(address).to_ascii_lowercase();
    while bytes.last() == Some(&b'?') {
        bytes.pop();
    }
    bytes
}

/// Splits a URI without a fragment into scheme, authority, path and query, as RFC 3986 does. Each
/// part keeps its delimiter.
fn split(uri: &str) -> [&str; 4] {
    let (rest, query) = uri.split_at(uri.find('?').unwrap_or(uri.len()));
    let scheme = |name: &str| {
        name.starts_with(|first: char| first.is_ascii_alphabetic())
            && name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"+-.".contains(&b))
    };
    let colon = rest.find(':').filter(|colon| scheme(&rest[..*colon]));
    let (scheme, rest) = rest.split_at(colon.map_or(0, |colon| colon + 1));
    let authority = rest.strip_prefix("//").map_or(0, |authority| {
        2 + authority.find('/').unwrap_or(authority.len())
    });
    let (authority, path) = rest.split_at(authority);
    [scheme, authority, path, query]
}

/// The absolute address that a URI reference gives. Neither text has a fragment. An absolute one
/// stays as it is. A relative one is completed as in RFC 3986, section 5.2.2, if the base has a
/// host; otherwise there is no base, or one that implementations read differently.
fn join(base: &str, reference: &str) -> Option<String> {
    let [scheme, authority, path, query] = split(reference);
    if !scheme.is_empty() {
        return Some(reference.to_owned());
    }
    let [base_scheme, base_authority, base_path, base_query] = split(base);
    if matches!(base_authority, "" | "//") {
        return None;
    }
    if !authority.is_empty() {
        let path = remove_dot_segments(path);
        return Some(format!("{base_scheme}{authority}{path}{query}"));
    }
    if path.is_empty() {
        let query = if query.is_empty() { base_query } else { query };
        return Some(format!("{base_scheme}{base_authority}{base_path}{query}"));
    }
    let path = if path.starts_with('/') {
        remove_dot_segments(path)
    } else {
        let directory = base_path.rfind('/').map_or("/", |last| &base_path[..=last]);
        remove_dot_segments(&format!("{directory}{path}"))
    };
    Some(format!("{base_scheme}{base_authority}{path}{query}"))
}

/// RFC 3986, section 5.2.4, for a path that is empty or starts with a slash.
fn remove_dot_segments(path: &str) -> String {
    let mut kept = Vec::new();
    for segment in path.split('/').skip(1) {
        match segment {
            "." => {}
            ".." => {
                kept.pop();
            }
            _ => kept.push(segment),
        }
    }
    if path.ends_with("/.") || path.ends_with("/..") {
        kept.push("");
    }
    kept.iter().map(|segment| format!("/{segment}")).collect()
}

/// Decodes `%XX`. A stray `%` stays as it is, as in the engine.
fn percent_decode(text: &str) -> Vec<u8> {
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

#[cfg(test)]
mod tests {
    use super::{external_address, join, remove_dot_segments};

    #[test]
    fn references_resolve_as_in_the_rfc_3986_examples() {
        // Sections 5.4.1 and 5.4.2, without the examples whose only difference is a fragment.
        for (reference, expected) in [
            ("g:h", "g:h"),
            ("g", "http://a/b/c/g"),
            ("./g", "http://a/b/c/g"),
            ("g/", "http://a/b/c/g/"),
            ("/g", "http://a/g"),
            ("//g", "http://g"),
            ("?y", "http://a/b/c/d;p?y"),
            ("g?y", "http://a/b/c/g?y"),
            (";x", "http://a/b/c/;x"),
            ("g;x", "http://a/b/c/g;x"),
            ("g;x?y", "http://a/b/c/g;x?y"),
            ("", "http://a/b/c/d;p?q"),
            (".", "http://a/b/c/"),
            ("./", "http://a/b/c/"),
            ("..", "http://a/b/"),
            ("../", "http://a/b/"),
            ("../g", "http://a/b/g"),
            ("../..", "http://a/"),
            ("../../", "http://a/"),
            ("../../g", "http://a/g"),
            ("../../../g", "http://a/g"),
            ("../../../../g", "http://a/g"),
            ("/./g", "http://a/g"),
            ("/../g", "http://a/g"),
            ("g.", "http://a/b/c/g."),
            (".g", "http://a/b/c/.g"),
            ("g..", "http://a/b/c/g.."),
            ("..g", "http://a/b/c/..g"),
            ("./../g", "http://a/b/g"),
            ("./g/.", "http://a/b/c/g/"),
            ("g/./h", "http://a/b/c/g/h"),
            ("g/../h", "http://a/b/c/h"),
            ("g;x=1/./y", "http://a/b/c/g;x=1/y"),
            ("g;x=1/../y", "http://a/b/c/y"),
            ("g?y/./x", "http://a/b/c/g?y/./x"),
            ("g?y/../x", "http://a/b/c/g?y/../x"),
            ("http:g", "http:g"),
        ] {
            let address = join("http://a/b/c/d;p?q", reference);
            assert_eq!(address.as_deref(), Some(expected), "{reference}");
        }
        // The first example of section 5.2.4, then cases that follow from section 5.2.
        for (base, reference, expected) in [
            ("http://a", "/a/b/c/./../../g", "http://a/a/g"),
            ("http://a", "g", "http://a/g"),
            ("http://a?q", "", "http://a?q"),
            ("http://a/b//c", "../g", "http://a/b/g"),
            ("http://a/b", "//g/h/../i", "http://g/i"),
            // Only a scheme before the colon makes a reference absolute.
            ("http://a/b", "a+b-c.1:d", "a+b-c.1:d"),
            ("http://a/b", "c/d:e", "http://a/c/d:e"),
            ("http://a/b", "1c:d", "http://a/1c:d"),
        ] {
            let address = join(base, reference);
            assert_eq!(address.as_deref(), Some(expected), "{base} {reference}");
        }
    }

    #[test]
    fn dot_segments_go_as_in_the_engine() {
        let mut paths = vec!["/".to_owned()];
        // Every path of up to ten characters from "/", "." and "a".
        for from in 0..9841 {
            paths.extend(["/", ".", "a"].map(|next| format!("{}{next}", paths[from])));
        }
        assert_eq!(paths.last().unwrap(), "/aaaaaaaaa");
        for path in paths {
            let ours = format!("https://a{}", remove_dot_segments(&path));
            assert_eq!(
                external_address(&format!("https://a{path}")),
                Some(ours),
                "{path}"
            );
        }
    }

    #[test]
    fn a_relative_reference_needs_a_base_with_a_host() {
        for base in ["", "urn:a", "urn:a/b", "a:/b", "a:///b"] {
            for reference in ["g", "/g", "../g", "?y", "", "."] {
                assert_eq!(join(base, reference), None, "{base} {reference}");
            }
            assert_eq!(join(base, "a:b/../c").as_deref(), Some("a:b/../c"));
        }
    }
}
