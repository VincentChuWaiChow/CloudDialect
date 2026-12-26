//! What a JSON Schema document holds: its schemas, their addresses and anchors, and its references.

use std::{
    cell::OnceCell,
    collections::{BTreeMap, BTreeSet, btree_map::Entry},
    fmt, iter, ptr,
};

use boon::InstanceToken;
use serde::{
    Deserialize, Deserializer,
    de::{MapAccess, SeqAccess, Visitor},
};

use super::addresses::{
    NEWEST_DRAFT, dialect_addresses, draft_of, external_address, identity, join, percent_decode,
    split_fragment,
};

/// Every relative address is joined to a copy of its base, so without a limit a small document
/// could take gigabytes. The catalog's own addresses have about 70 bytes.
const LONGEST_ADDRESS: usize = 512;

/// `serde_json` reads no document that nests deeper, so a JSON Pointer with more steps leads
/// nowhere. The engine recurses for each step and would overflow the stack.
const DEEPEST_PLACE: usize = 128;

/// The value at fault and what is wrong with it.
pub(crate) type Problem<'a> = (&'a Node, String);

/// A JSON value that keeps repeated members, so that one cannot hide another.
pub(crate) enum Node {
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

    /// The address in `$schema`. The last copy of a repeated member counts, as in the engine.
    fn dialect(&self) -> Option<&str> {
        let Self::Object(members) = self else {
            return None;
        };
        match members.get("$schema")?.last()? {
            Self::Text(uri) => Some(split_fragment(uri).0),
            _ => None,
        }
    }

    /// The tokens that lead to `wanted`, the last one first.
    pub(crate) fn path_to(&self, wanted: &Self) -> Option<Vec<InstanceToken<'_>>> {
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

/// How a keyword holds schemas.
enum Holds {
    One,
    Named,
    Listed,
    OneOrListed,
}

/// Every keyword up to Draft 2020-12 that holds schemas, with the first draft that has it. The
/// pinned engine keeps the older ones.
fn holds(keyword: &str) -> Option<(Holds, &'static str)> {
    Some(match keyword {
        "definitions" | "dependencies" | "patternProperties" | "properties" => {
            (Holds::Named, "draft-04")
        }
        "allOf" | "anyOf" | "oneOf" => (Holds::Listed, "draft-04"),
        "items" => (Holds::OneOrListed, "draft-04"),
        "additionalItems" | "additionalProperties" | "not" => (Holds::One, "draft-04"),
        "contains" | "propertyNames" => (Holds::One, "draft-06"),
        "else" | "if" | "then" => (Holds::One, "draft-07"),
        "$defs" | "dependentSchemas" => (Holds::Named, "draft/2019-09"),
        "contentSchema" | "unevaluatedItems" | "unevaluatedProperties" => {
            (Holds::One, "draft/2019-09")
        }
        "prefixItems" => (Holds::Listed, "draft/2020-12"),
        _ => return None,
    })
}

/// Whether keywords mark this place as a schema. Draft 2020-12, section 9.4.2, calls other targets
/// undefined or says not to rely on them. An anchor always names a schema.
pub(crate) fn is_marked(place: &str) -> bool {
    let mut steps = place.split('/').skip(1).peekable();
    while let Some(keyword) = steps.next() {
        let marked = match holds(keyword).map(|(how, _)| how) {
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

/// What a walk finds in a document, wherever a keyword puts a schema.
pub(crate) struct Found<'a> {
    /// The draft whose rules count for `$id`.
    draft: &'static str,
    /// The identity of each address that belongs to a schema elsewhere.
    taken: &'a BTreeSet<Vec<u8>>,
    /// The schemas that a reference can lead to. None is below a repeated member, because readers
    /// keep different copies of one.
    schemas: BTreeSet<*const Node>,
    /// Address and top of the document itself, and of each schema with its own `$id`. A field of a
    /// contract has no address.
    resources: Vec<(String, &'a Node)>,
    /// The position in `resources` that each `$id` leads to, by the identity of the address.
    addresses: BTreeMap<Vec<u8>, usize>,
    /// The schema that each anchor names, by the position in `resources` that it counts for.
    anchors: BTreeMap<(usize, String), &'a Node>,
    /// Keyword, value and the position in `resources` that it counts from.
    pub(crate) references: Vec<(&'a str, &'a Node, usize)>,
}

/// What the way to a schema decides about it.
#[derive(Clone, Copy)]
struct Place {
    /// The position in `Found::resources` that it counts from.
    resource: usize,
    /// No repeated member is on the way.
    kept: bool,
    /// Every keyword on the way belongs to the draft.
    read: bool,
}

impl<'a> Found<'a> {
    pub(crate) fn new(
        address: &str,
        top: &'a Node,
        taken: &'a BTreeSet<Vec<u8>>,
        draft: &'static str,
    ) -> Result<Self, Problem<'a>> {
        let mut found = Self {
            draft,
            taken,
            schemas: BTreeSet::new(),
            resources: vec![(address.to_owned(), top)],
            addresses: BTreeMap::new(),
            anchors: BTreeMap::new(),
            references: Vec::new(),
        };
        let place = Place {
            resource: 0,
            kept: true,
            read: true,
        };
        found.walk(top, place)?;
        Ok(found)
    }

    fn walk(&mut self, schema: &'a Node, mut place: Place) -> Result<(), Problem<'a>> {
        if place.kept && matches!(schema, Node::Object(_) | Node::Bool) {
            self.schemas.insert(ptr::from_ref(schema));
        }
        let Node::Object(members) = schema else {
            return Ok(());
        };
        let id = if self.draft == "draft-04" {
            "id"
        } else {
            "$id"
        };
        // Up to Draft 7, nothing counts beside a `$ref`.
        let is_read = place.read && (self.draft > "draft-07" || !members.contains_key("$ref"));
        for keyword in [id, "$anchor", "$dynamicAnchor"] {
            let (value, text) = match members.get(keyword).map(Vec::as_slice) {
                Some([value @ Node::Text(text)]) => (value, text.as_str()),
                Some([_, second, ..]) => {
                    let problem = format!("A schema with more than one {keyword} is ambiguous");
                    return Err((second, problem));
                }
                _ => continue,
            };
            // Up to Draft 7, `$id` can also hold an anchor.
            let is_id = keyword == id;
            let (uri, anchor) = if is_id {
                split_fragment(text)
            } else {
                ("", text)
            };
            // A catalog schema states the address that the index gives it.
            let (known, top) = &self.resources[place.resource];
            let repeats = !uri.is_empty() && uri == known && ptr::eq(schema, *top);
            if repeats && anchor.is_empty() {
                continue;
            }
            if !is_read {
                let draft = self.draft;
                let problem = format!("{draft}, which counts here, does not read this {keyword}");
                return Err((value, problem));
            }
            if is_id && !repeats && (!uri.is_empty() || anchor.is_empty()) {
                let address = self
                    .new_address(text, uri, place.resource)
                    .map_err(|problem| (value, problem))?;
                place.resource = self.resources.len();
                self.addresses.insert(identity(&address), place.resource);
                self.resources.push((address, schema));
            }
            if anchor.is_empty() {
                continue;
            }
            let decoded = is_id.then(|| String::from_utf8(percent_decode(anchor)).ok());
            let anchor = decoded.flatten().unwrap_or_else(|| anchor.to_owned());
            match self.anchors.entry((place.resource, anchor)) {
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
            let kept = place.kept && values.len() == 1;
            for value in values {
                if matches!(
                    keyword.as_str(),
                    "$ref" | "$dynamicRef" | "$recursiveRef" | "$schema"
                ) {
                    self.references.push((keyword, value, place.resource));
                }
                let Some((how, first_draft)) = holds(keyword) else {
                    continue;
                };
                let read = place.read && first_draft <= self.draft;
                let inner = Place {
                    kept,
                    read,
                    ..place
                };
                match (how, value) {
                    (Holds::Named, Node::Object(named)) => {
                        for schemas in named.values() {
                            for schema in schemas {
                                let kept = kept && schemas.len() == 1;
                                self.walk(schema, Place { kept, ..inner })?;
                            }
                        }
                    }
                    (Holds::Listed | Holds::OneOrListed, Node::Array(list)) => {
                        for schema in list {
                            self.walk(schema, inner)?;
                        }
                    }
                    (Holds::One | Holds::OneOrListed, schema) => self.walk(schema, inner)?,
                    _ => {}
                }
            }
        }
        Ok(())
    }

    /// The address that an `$id` gives, or why it cannot give one. No other schema that its
    /// document can see may have it, and it has one spelling, so that two schemas cannot hide that
    /// they share it.
    fn new_address(&self, id: &str, uri: &str, resource: usize) -> Result<String, String> {
        let Some(address) = join(&self.resources[resource].0, uri) else {
            return Err(format!(
                "{id:?} is a relative address, and the nearest $id around it, if any, cannot complete it"
            ));
        };
        let normal = external_address(&address);
        if address.len().max(normal.as_ref().map_or(0, String::len)) > LONGEST_ADDRESS {
            return Err(format!(
                "$id gives an address of more than {LONGEST_ADDRESS} bytes"
            ));
        }
        if let Some(normal) = normal.as_ref().filter(|normal| **normal != address) {
            return Err(format!(
                "The address of this $id must be written {normal:?}"
            ));
        }
        let identity = identity(&address);
        let owner = if self.addresses.contains_key(&identity) {
            "another schema in this document"
        } else if self.taken.contains(&identity) {
            "the bundled catalog or a built-in JSON Schema dialect"
        } else if normal.is_some() {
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

    /// What would let the engine read other addresses in a catalog schema than this walk does.
    fn unsafe_reference(&self) -> Option<String> {
        let dialect = self.resources[0].1.dialect().filter(|address| {
            draft_of(address).is_none() && external_address(address).as_deref() != Some(address)
        });
        if let Some(address) = dialect {
            return Some(format!(
                "$schema must give an address in its normal form, not {address:?}"
            ));
        }
        self.references.iter().find_map(|(keyword, value, _)| {
            let Node::Text(reference) = value else {
                return None;
            };
            let place = percent_decode(split_fragment(reference).1);
            let leads_to_data = *keyword != "$schema"
                && place.starts_with(b"/")
                && !String::from_utf8(place).is_ok_and(|place| is_marked(&place));
            leads_to_data
                .then(|| format!("{reference:?} leads to a place where no keyword puts a schema"))
        })
    }

    /// Whether a reference leads to a schema. `elsewhere` answers this for an address and a
    /// fragment outside this document.
    pub(crate) fn resolves(
        &self,
        reference: &str,
        resource: usize,
        elsewhere: impl FnOnce(&str, &str) -> bool,
    ) -> bool {
        let (uri, fragment) = split_fragment(reference);
        if uri.is_empty() {
            return self.has(resource, fragment);
        }
        let Some(address) = join(&self.resources[resource].0, uri) else {
            return false;
        };
        match self.addresses.get(&identity(&address)) {
            Some(target) => self.resources[*target].0 == address && self.has(*target, fragment),
            None => elsewhere(&address, fragment),
        }
    }

    /// Whether a fragment leads to a schema from the top of a resource. The first one is the
    /// document itself.
    pub(crate) fn has(&self, resource: usize, fragment: &str) -> bool {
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

/// The schemas of a catalog by address. Each is read by the rules of its own draft, as the pinned
/// engine reads it.
pub(crate) struct CatalogSchemas<'a> {
    /// The identity of each of their addresses and of each dialect's.
    pub(crate) taken: BTreeSet<Vec<u8>>,
    /// A schema is parsed when something first leads there.
    schemas: BTreeMap<&'a str, (&'a [u8], OnceCell<Node>)>,
}

impl<'a> CatalogSchemas<'a> {
    /// Each schema with its address. All of them must be JSON.
    pub(crate) fn new(schemas: impl Iterator<Item = (&'a str, &'a [u8])>) -> Self {
        let schemas: BTreeMap<_, _> = schemas
            .map(|(address, bytes)| (address, (bytes, OnceCell::new())))
            .collect();
        let mut taken: BTreeSet<_> = schemas.keys().map(|address| identity(address)).collect();
        taken.extend(dialect_addresses().map(|address| identity(&address)));
        Self { taken, schemas }
    }

    /// What the schema at this address holds or what is wrong with it, if there is one.
    pub(crate) fn read(&self, address: &str) -> Option<Result<Found<'_>, Problem<'_>>> {
        let top = self.top(address)?;
        Some(Found::new(address, top, &self.taken, self.draft(top)))
    }

    fn top(&self, address: &str) -> Option<&Node> {
        let (bytes, parsed) = self.schemas.get(address)?;
        Some(parsed.get_or_init(|| serde_json::from_slice(bytes).expect("it is JSON")))
    }

    /// The draft that a schema names, maybe through other schemas of the catalog. The engine uses
    /// no schema that leads elsewhere or in a circle.
    fn draft(&self, top: &Node) -> &'static str {
        iter::successors(top.dialect(), |address| self.top(address)?.dialect())
            .take(self.schemas.len() + 1)
            .find_map(draft_of)
            .unwrap_or(NEWEST_DRAFT)
    }

    /// Whether the engine always finds the same addresses in these schemas. It takes the target of a
    /// JSON Pointer for a schema, reads its addresses only then, and follows references in random
    /// order. Whether a reference leads anywhere is not looked at.
    pub(crate) fn check(&self) -> Result<(), String> {
        for address in self.schemas.keys() {
            let found = self.read(address).expect("one of these schemas");
            let problem = match found {
                Err((_, problem)) => problem,
                Ok(found) => match found.unsafe_reference() {
                    Some(problem) => problem,
                    None => continue,
                },
            };
            return Err(format!(
                "Catalog schema {address} has no clear resource identity: {problem}"
            ));
        }
        Ok(())
    }
}
