//! Req 1.3 for the two JSON Schemas that a behavioral contract holds, `inputs` and `outputs`.
//!
//! A reference must lead to a schema in its own field, in the catalog, or in a JSON Schema
//! dialect that the pinned engine has built in. Nothing is fetched. Inside a field, only a value
//! that a JSON Schema keyword marks as a schema counts: Draft 2020-12, section 9.4.2, calls other
//! targets undefined or says not to rely on them.
//!
//! The engine only looks up the bundled schemas, and there it takes every value that is a valid
//! schema. It never compiles a field, because it stops at its first error, skips definitions that
//! nothing uses, refuses valid patterns that Rust cannot run, and takes quadratic time.

use std::{
    collections::{BTreeMap, BTreeSet},
    fmt, ptr,
};

use boon::{Compiler, InstanceToken, Schemas};
use serde::{
    Deserialize, Deserializer,
    de::{MapAccess, SeqAccess, Visitor},
};

use super::structural::instance_path;
use crate::{CatalogSnapshot, CatalogUrlLoader};

/// Every relative address is joined to a copy of its base, so without a limit a small document
/// could take gigabytes. The catalog's own addresses have about 70 bytes.
const LONGEST_ADDRESS: usize = 512;

/// A contract has no address, so its relative addresses can only match each other. This stand-in
/// has no scheme, it is deep enough to keep `/a`, `a` and `../a` apart, and its `#` keeps every
/// `$id` from equalling it.
const UNKNOWN_BASE: &str = "/-/-/-/-/#";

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
    let mut bundled = Bundled::new(snapshot);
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

fn check<'a>(field: &'a Node, bundled: &mut Bundled) -> Result<(), Problem<'a>> {
    let mut found = Found {
        resources: vec![(UNKNOWN_BASE.to_owned(), field)],
        ..Found::default()
    };
    found.walk(field, 0)?;
    for &(keyword, value, resource) in &found.references {
        let Node::Text(reference) = value else {
            return Err((value, format!("{keyword} must be a string")));
        };
        // The validator must already know a dialect; a field cannot supply its own.
        let (resolves, here) = if keyword == "$schema" {
            (bundled.has(reference), "")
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
struct Bundled {
    compiler: Compiler,
    compiled: Schemas,
}

impl Bundled {
    fn new(snapshot: &CatalogSnapshot) -> Self {
        let mut compiler = Compiler::new();
        compiler.use_loader(Box::new(CatalogUrlLoader::new(snapshot.clone())));
        Self {
            compiler,
            compiled: Schemas::new(),
        }
    }

    fn has(&mut self, uri: &str) -> bool {
        // The engine would look for a text without a scheme in the current directory.
        let [scheme, ..] = split(uri);
        !scheme.is_empty() && self.compiler.compile(uri, &mut self.compiled).is_ok()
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
    /// Follows a JSON Pointer. As RFC 6901 section 4 says, a repeated member leads nowhere.
    fn at(&self, pointer: &str) -> Option<&Self> {
        let mut escapes = pointer.split('~').skip(1);
        if escapes.any(|escape| !escape.starts_with(['0', '1'])) {
            return None;
        }
        let mut tokens = pointer.split('/').skip(1);
        tokens.try_fold(self, |node, token| match node {
            Self::Object(members) => {
                let name = token.replace("~1", "/").replace("~0", "~");
                match members.get(&name)?.as_slice() {
                    [only] => Some(only),
                    _ => None,
                }
            }
            Self::Array(items) => {
                let index: usize = token.parse().ok()?;
                // "+1" and "01" are numbers but not indices.
                items.get(index).filter(|_| index.to_string() == token)
            }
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

/// What a walk finds wherever Draft 2020-12 or an earlier draft puts a schema.
#[derive(Default)]
struct Found<'a> {
    schemas: BTreeSet<*const Node>,
    /// Address and top of the whole field and of every schema with its own `$id`.
    resources: Vec<(String, &'a Node)>,
    /// The position in `resources` that each `$id` leads to, or `None` if two schemas claim it.
    addresses: BTreeMap<String, Option<usize>>,
    /// The same for each anchor, by the position in `resources` that it counts for and its name.
    anchors: BTreeMap<(usize, &'a str), Option<*const Node>>,
    /// Keyword, value and the position in `resources` that it counts from.
    references: Vec<(&'a str, &'a Node, usize)>,
}

/// Two different schemas with one name leave it to neither.
fn claim<Name: Ord, Schema: Copy + PartialEq>(
    names: &mut BTreeMap<Name, Option<Schema>>,
    name: Name,
    schema: Schema,
) {
    let named = names.entry(name).or_insert(Some(schema));
    *named = named.take().filter(|first| *first == schema);
}

impl<'a> Found<'a> {
    fn walk(&mut self, schema: &'a Node, mut resource: usize) -> Result<(), Problem<'a>> {
        if matches!(schema, Node::Object(_) | Node::Bool) {
            self.schemas.insert(ptr::from_ref(schema));
        }
        let Node::Object(members) = schema else {
            return Ok(());
        };
        match members.get("$id").map(Vec::as_slice) {
            Some([value @ Node::Text(id)]) => {
                // Up to Draft 7, `$id` can also hold an anchor.
                let (uri, anchor) = id.split_once('#').unwrap_or((id, ""));
                if !uri.is_empty() {
                    let address = join(&self.resources[resource].0, uri);
                    if address.len() > LONGEST_ADDRESS {
                        let problem =
                            format!("$id gives an address of more than {LONGEST_ADDRESS} bytes");
                        return Err((value, problem));
                    }
                    resource = self.resources.len();
                    claim(&mut self.addresses, address.clone(), resource);
                    self.resources.push((address, schema));
                }
                claim(&mut self.anchors, (resource, anchor), schema);
            }
            Some([_, second, ..]) => {
                let problem = "A schema with more than one $id gives its references no single base";
                return Err((second, problem.to_owned()));
            }
            _ => {}
        }
        for name in ["$anchor", "$dynamicAnchor"] {
            if let Some([Node::Text(anchor)]) = members.get(name).map(Vec::as_slice) {
                claim(&mut self.anchors, (resource, anchor), schema);
            }
        }
        for (keyword, values) in members {
            for value in values {
                match (keyword.as_str(), value) {
                    ("$ref" | "$dynamicRef" | "$recursiveRef" | "$schema", _) => {
                        self.references.push((keyword, value, resource));
                    }
                    (
                        "$defs" | "definitions" | "dependencies" | "dependentSchemas"
                        | "patternProperties" | "properties",
                        Node::Object(named),
                    ) => {
                        for schema in named.values().flatten() {
                            self.walk(schema, resource)?;
                        }
                    }
                    ("allOf" | "anyOf" | "items" | "oneOf" | "prefixItems", Node::Array(list)) => {
                        for schema in list {
                            self.walk(schema, resource)?;
                        }
                    }
                    (
                        "additionalItems"
                        | "additionalProperties"
                        | "contains"
                        | "contentSchema"
                        | "else"
                        | "if"
                        | "items"
                        | "not"
                        | "propertyNames"
                        | "then"
                        | "unevaluatedItems"
                        | "unevaluatedProperties",
                        schema,
                    ) => self.walk(schema, resource)?,
                    _ => {}
                }
            }
        }
        Ok(())
    }

    fn resolves(&self, reference: &str, resource: usize, bundled: &mut Bundled) -> bool {
        let (uri, place) = reference.split_once('#').unwrap_or((reference, ""));
        let address = join(&self.resources[resource].0, uri);
        let target = match self.addresses.get(&address) {
            Some(Some(target)) => *target,
            Some(None) => return false,
            // The field itself has no address, so it is not in the list.
            None if uri.is_empty() => resource,
            None => return bundled.has(&format!("{address}#{place}")),
        };
        let Some(place) = percent_decode(place) else {
            return false;
        };
        if place.is_empty() || place.starts_with('/') {
            let schema = self.resources[target].1.at(&place);
            schema.is_some_and(|schema| self.schemas.contains(&ptr::from_ref(schema)))
        } else {
            matches!(self.anchors.get(&(target, &place)), Some(Some(_)))
        }
    }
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

/// Resolves a URI reference against a base, as RFC 3986 section 5.2 does. Neither has a fragment.
/// The `url` crate cannot join to a base without a scheme, and this crate does not depend on it.
fn join(base: &str, reference: &str) -> String {
    let [base_scheme, base_authority, base_path, base_query] = split(base);
    let [scheme, authority, path, query] = split(reference);
    if !scheme.is_empty() {
        let path = remove_dot_segments(path);
        return format!("{scheme}{authority}{path}{query}");
    }
    if !authority.is_empty() {
        let path = remove_dot_segments(path);
        return format!("{base_scheme}{authority}{path}{query}");
    }
    if path.is_empty() {
        let query = if query.is_empty() { base_query } else { query };
        return format!("{base_scheme}{base_authority}{base_path}{query}");
    }
    let directory = match base_path.rfind('/') {
        _ if path.starts_with('/') => "",
        Some(end) => &base_path[..=end],
        None if base_authority.is_empty() => "",
        None => "/",
    };
    let path = remove_dot_segments(&format!("{directory}{path}"));
    format!("{base_scheme}{base_authority}{path}{query}")
}

/// RFC 3986 section 5.2.4.
fn remove_dot_segments(path: &str) -> String {
    let mut kept = Vec::new();
    for segment in path.split('/') {
        match segment {
            "." => {}
            ".." if kept.is_empty() => {}
            ".." => {
                kept.pop();
                if kept.is_empty() {
                    kept.push(""); // What follows keeps its slash.
                }
            }
            _ => kept.push(segment),
        }
    }
    if path.ends_with("/.") || path.ends_with("/..") {
        kept.push("");
    }
    kept.join("/")
}

/// Decodes `%XX`. A stray `%` stays as it is, as in the engine.
fn percent_decode(text: &str) -> Option<String> {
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
    String::from_utf8(bytes).ok()
}

#[cfg(test)]
mod tests {
    use super::join;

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
            assert_eq!(join("http://a/b/c/d;p?q", reference), expected);
        }
        // The two examples of section 5.2.4, then cases that follow from its steps.
        for (base, reference, expected) in [
            ("http://a", "/a/b/c/./../../g", "http://a/a/g"),
            ("urn:a", "urn:mid/content=5/../6", "urn:mid/6"),
            ("urn:a", "g", "urn:g"),
            ("urn:a", "../g", "urn:g"),
            ("urn:a/b", "../g", "urn:/g"),
            ("urn:a/b", "..", "urn:/"),
            ("urn:a", "..", "urn:"),
            ("http://a", "g", "http://a/g"),
            ("http://a?q", "", "http://a?q"),
            ("/a/b", "../../g?y", "/g?y"),
            ("http://a/b", "//g/h/../i", "http://g/i"),
            // Only a scheme before the colon makes a reference absolute.
            ("http://a/b", "a+b-c.1:d", "a+b-c.1:d"),
            ("http://a/b", "c/d:e", "http://a/c/d:e"),
            ("http://a/b", "1c:d", "http://a/1c:d"),
        ] {
            assert_eq!(join(base, reference), expected, "{base} {reference}");
        }
    }
}
