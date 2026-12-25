//! Req 1.3 for the two JSON Schemas that a behavioral contract holds, `inputs` and `outputs`.
//!
//! The policy stands in docs/compatibility-policy.md under "References in inputs and outputs". In
//! short: a field is a JSON Schema document without an address, every address belongs to one
//! schema, and a reference must lead to a schema in the field, in the catalog or in a JSON Schema
//! dialect that the pinned engine has built in. Nothing is fetched.
//!
//! The engine decides what an address is and looks up the schemas outside the field. It never
//! compiles a field, because it stops at its first error, skips definitions that nothing uses,
//! refuses valid patterns that Rust cannot run, and takes quadratic time.

use std::{
    collections::{BTreeMap, BTreeSet},
    fmt, ptr,
    rc::Rc,
};

use boon::{CompileError, Compiler, InstanceToken, Schemas};
use serde::{
    Deserialize, Deserializer,
    de::{MapAccess, SeqAccess, Visitor},
};

use super::structural::instance_path;
use crate::{
    CatalogSnapshot, CatalogUrlLoader,
    schema::{external_address, is_dialect},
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

fn check<'a, 's: 'a>(field: &'a Node, bundled: &mut Bundled<'s>) -> Result<(), Problem<'a>> {
    let mut found = Found {
        snapshot: bundled.snapshot,
        schemas: BTreeSet::new(),
        resources: vec![("".into(), field)],
        addresses: BTreeMap::new(),
        anchors: BTreeMap::new(),
        references: Vec::new(),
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
struct Bundled<'s> {
    snapshot: &'s CatalogSnapshot,
    compiler: Compiler,
    compiled: Schemas,
}

impl<'s> Bundled<'s> {
    fn new(snapshot: &'s CatalogSnapshot) -> Self {
        let mut compiler = Compiler::new();
        compiler.use_loader(Box::new(CatalogUrlLoader::new(snapshot.clone())));
        Self {
            snapshot,
            compiler,
            compiled: Schemas::new(),
        }
    }

    fn has(&mut self, reference: &str) -> bool {
        let (address, fragment) = reference.split_once('#').unwrap_or((reference, ""));
        // Left alone, the engine accepts other spellings of an address, and it completes a relative
        // one from the current directory.
        if self.snapshot.schema_bytes(address).is_none() && !is_dialect(address) {
            return false;
        }
        let Some(place) = percent_decode(fragment).filter(|place| is_marked(place)) else {
            return false;
        };
        if self
            .compiler
            .compile(reference, &mut self.compiled)
            .is_err()
        {
            return false;
        }
        // Up to Draft 2019-09 a list can stand in place of a schema. The engine takes it for one.
        let first = self
            .compiler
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

/// What a walk finds in a field, wherever a keyword puts a schema.
struct Found<'a> {
    snapshot: &'a CatalogSnapshot,
    schemas: BTreeSet<*const Node>,
    /// Address and top of the field itself, which has none, and of each schema with its own `$id`.
    resources: Vec<(Rc<str>, &'a Node)>,
    /// The position in `resources` that each `$id` leads to.
    addresses: BTreeMap<Rc<str>, usize>,
    /// The schema that each anchor names, by the position in `resources` that it counts for.
    anchors: BTreeMap<(usize, &'a str), &'a Node>,
    /// Keyword, value and the position in `resources` that it counts from.
    references: Vec<(&'a str, &'a Node, usize)>,
}

impl<'a> Found<'a> {
    fn walk(&mut self, schema: &'a Node, mut resource: usize) -> Result<(), Problem<'a>> {
        if matches!(schema, Node::Object(_) | Node::Bool) {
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
            let mut anchor = text;
            if keyword == "$id" {
                // Up to Draft 7, `$id` can also hold an anchor.
                let (uri, after) = text.split_once('#').unwrap_or((text, ""));
                anchor = after;
                if !uri.is_empty() || anchor.is_empty() {
                    let address = self.new_address(text, uri, resource);
                    let address: Rc<str> = address.map_err(|problem| (value, problem))?.into();
                    resource = self.resources.len();
                    self.addresses.insert(address.clone(), resource);
                    self.resources.push((address, schema));
                }
            }
            if !anchor.is_empty()
                && let Some(other) = self.anchors.insert((resource, anchor), schema)
                && !ptr::eq(other, schema)
            {
                let problem = format!("{anchor:?} already names another schema of this address");
                return Err((value, problem));
            }
        }
        for (keyword, values) in members {
            for value in values {
                if matches!(
                    keyword.as_str(),
                    "$ref" | "$dynamicRef" | "$recursiveRef" | "$schema"
                ) {
                    self.references.push((keyword, value, resource));
                }
                match (holds(keyword), value) {
                    (Some(Holds::Named), Node::Object(named)) => {
                        for schema in named.values().flatten() {
                            self.walk(schema, resource)?;
                        }
                    }
                    (Some(Holds::Listed | Holds::OneOrListed), Node::Array(list)) => {
                        for schema in list {
                            self.walk(schema, resource)?;
                        }
                    }
                    (Some(Holds::One | Holds::OneOrListed), schema) => {
                        self.walk(schema, resource)?;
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
        if self.addresses.contains_key(address.as_str()) {
            return Err(format!(
                "{address:?} is already the address of another schema in this field"
            ));
        }
        match external_address(&address) {
            Some(normal) if normal != address => Err(format!(
                "The address of this $id must be written {normal:?}"
            )),
            Some(_) if self.snapshot.schema_bytes(&address).is_none() => Ok(address),
            _ => Err(format!(
                "{address:?} belongs to the bundled catalog or to a built-in JSON Schema dialect, or it is not an address"
            )),
        }
    }

    fn resolves(&self, reference: &str, resource: usize, bundled: &mut Bundled) -> bool {
        let (uri, fragment) = reference.split_once('#').unwrap_or((reference, ""));
        let target = if uri.is_empty() {
            resource
        } else {
            let Some(address) = join(&self.resources[resource].0, uri) else {
                return false;
            };
            match self.addresses.get(address.as_str()) {
                Some(target) => *target,
                None => return bundled.has(&format!("{address}#{fragment}")),
            }
        };
        let Some(place) = percent_decode(fragment) else {
            return false;
        };
        if place.is_empty() || place.starts_with('/') {
            let schema = self.resources[target].1.at(&place);
            schema.is_some_and(|schema| self.schemas.contains(&ptr::from_ref(schema)))
        } else {
            self.anchors.contains_key(&(target, &place))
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

/// The absolute address that a URI reference gives. Neither text has a fragment. An absolute one
/// stays as it is. A relative one is completed as in RFC 3986, section 5.2.2, if the base has a
/// host; otherwise there is no base, or one that implementations read differently.
fn join(base: &str, reference: &str) -> Option<String> {
    let [scheme, authority, path, query] = split(reference);
    if !scheme.is_empty() {
        return Some(reference.to_owned());
    }
    let [base_scheme, base_authority, base_path, base_query] = split(base);
    if base_authority.is_empty() {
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
        for base in ["", "urn:a", "urn:a/b", "a:/b"] {
            for reference in ["g", "/g", "../g", "?y", "", "."] {
                assert_eq!(join(base, reference), None, "{base} {reference}");
            }
            assert_eq!(join(base, "a:b/../c").as_deref(), Some("a:b/../c"));
        }
    }
}
