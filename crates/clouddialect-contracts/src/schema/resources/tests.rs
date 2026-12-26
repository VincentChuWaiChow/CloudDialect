//! The rules for a catalog against the pinned engine. It follows references in random order, and one
//! of them can make it read names that it did not know before. So what a reference means must not
//! depend on which others the engine has followed.

use std::{collections::BTreeMap, thread};

use boon::{CompileError, Compiler, Schemas};
use serde_json::{Value, json};

use super::CatalogSchemas;

/// The engine checks no schema on this host against its meta-schema, so every shape gets through.
const HOMES: [&str; 2] = [
    "https://json-schema.org/home.json",
    "https://json-schema.org/other.json",
];
const FREE: &str = "https://example.com/free";
const DRAFTS: [&str; 5] = [
    "http://json-schema.org/draft-04/schema",
    "http://json-schema.org/draft-06/schema",
    "http://json-schema.org/draft-07/schema",
    "https://json-schema.org/draft/2019-09/schema",
    "https://json-schema.org/draft/2020-12/schema",
];
/// Every keyword that holds schemas in one of these drafts, and one that does so in none.
const KEYWORDS: [&str; 23] = [
    "$defs",
    "additionalItems",
    "additionalProperties",
    "allOf",
    "anyOf",
    "components",
    "contains",
    "contentSchema",
    "definitions",
    "dependencies",
    "dependentSchemas",
    "else",
    "if",
    "items",
    "not",
    "oneOf",
    "patternProperties",
    "prefixItems",
    "properties",
    "propertyNames",
    "then",
    "unevaluatedItems",
    "unevaluatedProperties",
];

type Catalog = BTreeMap<&'static str, Value>;

fn admit(schemas: &Catalog) -> Result<(), String> {
    let texts = schemas.values().map(Value::to_string).collect::<Vec<_>>();
    let texts = texts.iter().map(String::as_bytes);
    CatalogSchemas::new(schemas.keys().copied().zip(texts)).check()
}

fn engine(schemas: &Catalog) -> Compiler {
    let mut engine = Compiler::new();
    for (address, schema) in schemas {
        engine.add_resource(address, schema.clone()).unwrap();
    }
    engine
}

/// What the schema at a place finds wrong with zero, or `None` if the engine cannot use it. An error
/// means that two schemas share a name or that a name cannot be read.
fn answer(engine: &mut Compiler, place: &str) -> Result<Option<String>, String> {
    let zero = Value::from(0);
    let mut schemas = Schemas::new();
    match engine.compile(place, &mut schemas) {
        Ok(schema) => {
            let wrong = schemas.validate(&zero, schema).err();
            Ok(Some(
                wrong.map_or(String::new(), |error| format!("{error:#}")),
            ))
        }
        Err(
            error @ (CompileError::DuplicateId { .. }
            | CompileError::DuplicateAnchor { .. }
            | CompileError::ParseIdError { .. }
            | CompileError::ParseAnchorError { .. }),
        ) => Err(error.to_string()),
        Err(_) => Ok(None),
    }
}

/// The answers of an engine that starts at each place, and of one that has seen all of them.
fn answers(schemas: &Catalog, places: &[String]) -> Result<[Vec<Option<String>>; 2], String> {
    let mut experienced = engine(schemas);
    for place in places {
        answer(&mut experienced, place)?;
    }
    let first = places
        .iter()
        .map(|place| answer(&mut engine(schemas), place));
    let later = places.iter().map(|place| answer(&mut experienced, place));
    Ok([
        first.collect::<Result<_, _>>()?,
        later.collect::<Result<_, _>>()?,
    ])
}

/// One schema has a name, one reference leads to the place where it stands and one uses the name.
/// Counts the catalogs that must be admitted, because the engine always finds the name, and lists
/// those with the wrong verdict.
fn try_every_place(draft: &str) -> (usize, Vec<String>) {
    let id = if draft == DRAFTS[0] { "id" } else { "$id" };
    let [mut right, mut wrong] = [(); 2].map(|()| Vec::new());
    for (name, value, reference) in [
        (id, FREE, FREE),
        (id, HOMES[1], HOMES[1]),
        (id, "#name", "#name"),
        ("$anchor", "name", "#name"),
        ("$dynamicAnchor", "name", "#name"),
    ] {
        let named = json!({name: value});
        for schema in [
            named.clone(),
            json!({"allOf": [named]}),
            json!({name: value, "$ref": "#"}),
            json!({"$ref": "#/data"}),
            json!({"$dynamicRef": "#/data"}),
            json!({"$recursiveRef": "#/data"}),
            // The same `$id` twice, or the same anchor under two addresses.
            json!({"allOf": [named, {id: "https://example.com/a", name: value}]}),
        ] {
            for keyword in KEYWORDS {
                for (step, held) in [
                    ("", schema.clone()),
                    ("/a", json!({"a": schema})),
                    ("/0", json!({"0": schema})),
                    ("/0", json!([schema])),
                ] {
                    let probes = if keyword == "anyOf" { "oneOf" } else { "anyOf" };
                    let document = json!({
                        "$schema": draft,
                        "data": named,
                        keyword: held,
                        probes: [
                            {"$ref": format!("#/{keyword}{step}")},
                            {"$ref": reference},
                        ],
                    });
                    let text = document.to_string();
                    let schemas = [(HOMES[0], document), (HOMES[1], json!(false))].into();
                    let places = [0, 1].map(|n| format!("{}#/{probes}/{n}", HOMES[0]));
                    let always_found = answers(&schemas, &places)
                        .is_ok_and(|[first, later]| first == later && first[1].is_some());
                    // The other schema keeps its address, whatever the engine does.
                    let expected = always_found && value != HOMES[1];
                    if admit(&schemas).is_ok() != expected {
                        wrong.push(format!("must be admitted: {expected}, {text}"));
                    } else if expected {
                        right.push(text);
                    }
                }
            }
        }
    }
    (right.len(), wrong)
}

#[test]
fn a_name_is_admitted_where_the_engine_always_finds_it() {
    thread::scope(|scope| {
        let runs = DRAFTS.map(|draft| (draft, scope.spawn(move || try_every_place(draft))));
        for (draft, run) in runs {
            let (admitted, wrong) = run.join().unwrap();
            println!("{draft}: {admitted} catalogs are rightly admitted");
            assert!(
                wrong.is_empty(),
                "{} wrong:\n{}",
                wrong.len(),
                wrong.join("\n")
            );
            assert!(admitted > 0, "{draft}");
        }
    });
}

/// Raise this for a larger run.
const RANDOM_CATALOGS: usize = 1000;
/// One keyword of each kind, from an old and from a new draft.
const KINDS: [&str; 7] = [
    "$defs",
    "allOf",
    "components",
    "items",
    "not",
    "prefixItems",
    "properties",
];
const REFERENCES: [&str; 4] = ["$ref", "$ref", "$dynamicRef", "$recursiveRef"];
const NAMES: [&str; 8] = [
    FREE,
    "https://example.com/a",
    "a",
    "a#a",
    "#a",
    "#b",
    HOMES[1],
    "",
];

struct Dice(u64);

impl Dice {
    /// SplitMix64, so that a number gives the same catalog everywhere.
    fn roll(&mut self, sides: usize) -> usize {
        self.0 = self.0.wrapping_add(0x9e37_79b9_7f4a_7c15);
        let mut mixed = (self.0 ^ (self.0 >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
        mixed = (mixed ^ (mixed >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
        ((mixed ^ (mixed >> 31)) % sides as u64) as usize
    }

    fn pick<T: Clone>(&mut self, options: &[T]) -> T {
        options[self.roll(options.len())].clone()
    }

    /// A schema that holds others, some where no keyword puts one. The engine's answers show which
    /// of them it has used.
    fn schema(&mut self, depth: usize) -> Value {
        let mut schema = json!({"minimum": 1 + self.roll(1_000_000)});
        if self.roll(4) == 0 {
            schema[self.pick(&["$id", "$id", "$id", "id"])] = self.pick(&NAMES).into();
        }
        if self.roll(8) == 0 {
            schema[self.pick(&["$anchor", "$dynamicAnchor"])] = self.pick(&["a", "b"]).into();
        }
        // Only the one at the top of a document counts.
        if self.roll(8) == 0 {
            schema["$schema"] = self.pick(&DRAFTS).into();
        }
        for _ in 0..self.roll(4 - depth) {
            let inner = self.schema(depth + 1);
            schema[self.pick(&KINDS)] = match self.roll(4) {
                0 => inner,
                1 => json!({"a": inner}),
                2 => json!({"0": inner}),
                _ => json!([inner]),
            };
        }
        schema
    }

    /// Puts some of these references into the objects of a document.
    fn refer(&mut self, value: &mut Value, references: &[String]) {
        match value {
            Value::Object(members) => {
                members
                    .values_mut()
                    .for_each(|value| self.refer(value, references));
                if self.roll(4) == 0 {
                    members.insert(
                        self.pick(&REFERENCES).to_owned(),
                        self.pick(references).into(),
                    );
                }
            }
            Value::Array(items) => items
                .iter_mut()
                .for_each(|item| self.refer(item, references)),
            _ => {}
        }
    }
}

/// A JSON Pointer to every value in a document that may hold others.
fn pointers(value: &Value, here: String, all: &mut Vec<String>) {
    let mut inner = |step: &str, value| pointers(value, format!("{here}/{step}"), all);
    match value {
        Value::Object(members) => members.iter().for_each(|(name, value)| inner(name, value)),
        Value::Array(items) => {
            for (index, item) in items.iter().enumerate() {
                inner(&index.to_string(), item);
            }
        }
        _ => return,
    }
    all.push(here);
}

/// Two schemas with names, references and further schemas at random. Every reference to a name or a
/// place that is admitted has to mean the same to an engine that has not seen anything else.
#[test]
fn a_reference_in_an_admitted_catalog_has_one_meaning() {
    let [mut admitted, mut working] = [0, 0];
    for number in 0..RANDOM_CATALOGS {
        let mut dice = Dice((number as u64) << 32);
        let mut schemas: Catalog = HOMES.map(|home| (home, dice.schema(0))).into();
        let mut references = Vec::new();
        for (home, schema) in &mut schemas {
            // The engine uses these only if it starts there. A reference that leads nowhere would
            // otherwise keep it from using the others.
            schema["definitions"] = json!({});
            let mut places = Vec::new();
            pointers(schema, String::new(), &mut places);
            references.extend(places.iter().map(|place| format!("{home}#{place}")));
        }
        for schema in schemas.values_mut() {
            dice.refer(schema, &references);
            schema["$schema"] = dice.pick(&DRAFTS).into();
        }
        references.extend(NAMES.map(str::to_owned));
        if admit(&schemas).is_err() {
            continue;
        }
        admitted += 1;
        let probed = |references: &[&String]| {
            let probes = references.iter().enumerate();
            let mut schemas = schemas.clone();
            schemas.get_mut(HOMES[0]).unwrap()["definitions"] = probes
                .map(|(number, text)| (number.to_string(), json!({"$ref": text})))
                .collect();
            schemas
        };
        let probes: Vec<_> = references
            .iter()
            .filter(|reference| admit(&probed(&[*reference])).is_ok())
            .collect();
        let schemas = probed(&probes);
        admit(&schemas).unwrap();
        let mut places = HOMES.map(str::to_owned).to_vec();
        places.extend((0..probes.len()).map(|probe| format!("{}#/definitions/{probe}", HOMES[0])));
        let answers = answers(&schemas, &places);
        let is_steady = matches!(&answers, Ok([first, later]) if first == later);
        assert!(is_steady, "{answers:#?}\n{}", json!(schemas));
        working += answers.unwrap()[0].iter().flatten().count();
    }
    println!("{admitted} of {RANDOM_CATALOGS} catalogs are admitted, {working} places work");
    assert!(admitted > RANDOM_CATALOGS / 10 && working > admitted);
    // The engine does not judge here what is refused, so only these counts show a rule that has
    // become too strict. If they should change, do a larger run before you write down new ones.
    if RANDOM_CATALOGS == 1000 {
        assert_eq!((admitted, working), (152, 1095));
    }
}
