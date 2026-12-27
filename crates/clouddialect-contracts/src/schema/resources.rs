//! What a JSON Schema document holds: its schemas, their addresses and anchors, and its references.

use std::{
    cell::OnceCell,
    collections::{BTreeMap, BTreeSet, btree_map::Entry},
    fmt, iter, ptr,
};

use boon::InstanceToken;
use serde::{
    Deserialize, Deserializer,
    de::{Error, MapAccess, SeqAccess, Visitor},
};
use serde_json::Value;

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

/// The engine calls itself for each step from a schema to the one that its `$schema` names, so a
/// long chain would overflow the stack.
const MOST_DIALECT_STEPS: usize = 16;

/// `serde_json` puts the JSON in the text of a member with this name in place of the object around
/// it. A `Value` would then hold what no other reader finds.
const REPLACED_BY_ITS_TEXT: &str = "$serde_json::private::RawValue";

/// The value at fault and what is wrong with it.
pub(crate) type Problem<'a> = (&'a Node, String);

/// Reads a document as it is written and as the engine sees it. Of a repeated member the engine
/// sees the last copy. Otherwise both hold the same.
pub(crate) fn read_json(bytes: &[u8]) -> serde_json::Result<(Node, Value)> {
    Ok((
        serde_json::from_slice(bytes)?,
        serde_json::from_slice(bytes)?,
    ))
}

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
                let mut members = BTreeMap::<String, Vec<_>>::new();
                while let Some(name) = map.next_key()? {
                    if name == REPLACED_BY_ITS_TEXT {
                        return Err(A::Error::custom("this member would hide JSON"));
                    }
                    members.entry(name).or_default().push(map.next_value()?);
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
    pub(crate) fn at(&self, pointer: &str) -> Option<&Self> {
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

    /// The address in `$schema`.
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

/// Whether `is_marked` takes a value below a keyword for a schema, though the keyword holds none
/// there.
fn misleads(how: &Holds, value: &Node) -> bool {
    match (how, value) {
        (Holds::Named, Node::Array(list)) => !list.is_empty(),
        (Holds::Listed | Holds::OneOrListed, Node::Object(members)) => {
            members.keys().any(|name| index(name).is_some())
        }
        _ => false,
    }
}

/// What a walk finds in a document, wherever a keyword puts a schema.
pub(crate) struct Found<'a> {
    /// The draft whose rules count for names.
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
    /// A keyword that misleads `is_marked`.
    misleading: Option<&'a str>,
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
            misleading: None,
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
        place.resource = self.names(schema, members, place)?;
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
                if misleads(&how, value) {
                    self.misleading = Some(keyword);
                }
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

    /// Records the names that a schema gives itself. Returns the position in `resources` that
    /// whatever it holds counts from.
    fn names(
        &mut self,
        schema: &'a Node,
        members: &'a BTreeMap<String, Vec<Node>>,
        mut place: Place,
    ) -> Result<usize, Problem<'a>> {
        let id = if self.draft == "draft-04" {
            "id"
        } else {
            "$id"
        };
        for keyword in [id, "$id", "$anchor", "$dynamicAnchor", "$schema"] {
            if let Some([_, second, ..]) = members.get(keyword).map(Vec::as_slice) {
                let problem = format!("A schema with more than one {keyword} is ambiguous");
                return Err((second, problem));
            }
        }
        let in_catalog = !self.resources[0].0.is_empty();
        // Up to Draft 7, nothing counts beside a `$ref`.
        let is_read = place.read && (self.draft > "draft-07" || !members.contains_key("$ref"));
        for keyword in [id, "$anchor", "$dynamicAnchor"] {
            let Some([value @ Node::Text(text)]) = members.get(keyword).map(Vec::as_slice) else {
                continue;
            };
            let is_id = keyword == id;
            let (uri, anchor) = if is_id {
                split_fragment(text)
            } else {
                ("", text.as_str())
            };
            if is_id && in_catalog && ptr::eq(schema, self.resources[0].1) {
                let (address, _) = &self.resources[0];
                if uri == address && anchor.is_empty() {
                    continue;
                }
                let problem = format!("{text:?} is not its address in the index");
                return Err((value, problem));
            }
            let is_known = match keyword {
                "$anchor" => self.draft >= "draft/2019-09",
                "$dynamicAnchor" => self.draft >= "draft/2020-12",
                // Up to Draft 7, `$id` can also hold an anchor. A contract can use every form.
                _ => anchor.is_empty() || self.draft <= "draft-07" || !in_catalog,
            };
            if !is_read || !is_known {
                let draft = self.draft;
                let problem =
                    format!("{draft}, which counts here, does not read {keyword} {text:?}");
                return Err((value, problem));
            }
            if is_id && (!uri.is_empty() || anchor.is_empty()) {
                let address = self
                    .new_address(text, uri, place.resource)
                    .map_err(|problem| (value, problem))?;
                place.resource = self.resources.len();
                self.addresses.insert(identity(&address), place.resource);
                self.resources.push((address, schema));
            }
            if is_id && anchor.is_empty() {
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
        Ok(place.resource)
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

    /// What would let the engine read other names in a catalog schema than this walk does. It reads
    /// those below the target of any JSON Pointer.
    fn unsafe_reference(&self) -> Option<String> {
        if let Some(keyword) = self.misleading {
            return Some(format!(
                "A JSON Pointer could take a value below this {keyword} for a schema"
            ));
        }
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

    /// Where the `$schema` of a schema leads, step by step.
    fn dialects<'b>(&'b self, top: &'b Node) -> impl Iterator<Item = &'b str> {
        iter::successors(top.dialect(), |address| self.top(address)?.dialect())
    }

    /// The draft that a schema names, maybe through other schemas of the catalog. The engine uses
    /// no schema that leads elsewhere.
    fn draft(&self, top: &Node) -> &'static str {
        self.dialects(top)
            .take(MOST_DIALECT_STEPS)
            .find_map(draft_of)
            .unwrap_or(NEWEST_DRAFT)
    }

    /// Whether the engine always finds the same names in these schemas. It follows references in
    /// random order. Whether one leads anywhere is not looked at.
    pub(crate) fn check(&self) -> Result<(), String> {
        for address in self.schemas.keys() {
            if let Some(problem) = self.problem(address) {
                return Err(format!(
                    "Catalog schema {address} has no clear resource identity: {problem}"
                ));
            }
        }
        Ok(())
    }

    fn problem(&self, address: &str) -> Option<String> {
        if address.len() > LONGEST_ADDRESS {
            return Some(format!("Its address has more than {LONGEST_ADDRESS} bytes"));
        }
        if self
            .dialects(self.top(address)?)
            .nth(MOST_DIALECT_STEPS)
            .is_some()
        {
            return Some(format!(
                "Its $schema leads to no draft in {MOST_DIALECT_STEPS} steps"
            ));
        }
        match self.read(address)? {
            Err((_, problem)) => Some(problem),
            Ok(found) => found.unsafe_reference(),
        }
    }
}

#[cfg(test)]
mod tests;
