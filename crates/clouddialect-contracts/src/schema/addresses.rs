//! Addresses of JSON Schemas: when two count as one, how a relative one is completed, and which ones
//! the pinned engine has built in.

use std::{error::Error, io};

use boon::{CompileError, Compiler, Schemas, UrlLoader};
use serde_json::Value;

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

pub(crate) const NEWEST_DRAFT: &str = "draft/2020-12";

/// The draft that the document at this address belongs to, named like its directory. These names
/// sort by age. The address without a draft means the newest one.
pub(super) fn draft_of(address: &str) -> Option<&'static str> {
    let mut prefixes = DIALECT_PREFIXES.iter();
    let path = prefixes.find_map(|prefix| address.strip_prefix(prefix))?;
    let dialect = DIALECTS.iter().find(|dialect| **dialect == path)?;
    let end = dialect.find("/schema").or(dialect.find("/meta/"));
    Some(end.map_or(NEWEST_DRAFT, |end| &dialect[..end]))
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
/// of a letter from A to Z, percent-encoding and an empty query make another address.
pub(crate) fn identity(address: &str) -> Vec<u8> {
    let mut bytes = percent_decode(address).to_ascii_lowercase();
    if matches!(bytes.as_slice(), [path @ .., b'?'] if !path.contains(&b'?')) {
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

/// The address and what follows `#`. Either can be empty.
pub(crate) fn split_fragment(reference: &str) -> (&str, &str) {
    reference.split_once('#').unwrap_or((reference, ""))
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
/// stays as it is. A relative one is completed as in RFC 3986, section 5.2.2, if the base has the
/// scheme `http` or `https`; otherwise there is no base, or one that implementations read
/// differently.
pub(super) fn join(base: &str, reference: &str) -> Option<String> {
    let [scheme, authority, path, query] = split(reference);
    if !scheme.is_empty() {
        return Some(reference.to_owned());
    }
    let [base_scheme, base_authority, base_path, base_query] = split(base);
    if !matches!(base_scheme, "http:" | "https:") {
        return None;
    }
    if !authority.is_empty() {
        let path = remove_dot_segments(path)?;
        return Some(format!("{base_scheme}{authority}{path}{query}"));
    }
    if path.is_empty() {
        let query = if query.is_empty() { base_query } else { query };
        return Some(format!("{base_scheme}{base_authority}{base_path}{query}"));
    }
    let path = if path.starts_with('/') {
        remove_dot_segments(path)?
    } else {
        let directory = base_path.rfind('/').map_or("/", |last| &base_path[..=last]);
        remove_dot_segments(&format!("{directory}{path}"))?
    };
    Some(format!("{base_scheme}{base_authority}{path}{query}"))
}

/// RFC 3986, section 5.2.4, for a path that is empty or starts with a slash. `None` if `..` takes
/// back a segment that the engine reads in its own way, such as `%2E`, `C:` or one with a tab.
/// Every other segment is in the result, so there its normal form shows the difference.
fn remove_dot_segments(path: &str) -> Option<String> {
    let is_plain = |byte: u8| byte.is_ascii_alphanumeric() || b"-._~!$&'()*+,;=@".contains(&byte);
    let mut kept = Vec::<&str>::new();
    for segment in path.split('/').skip(1) {
        match segment {
            "." => {}
            ".." => {
                if !kept.pop().unwrap_or_default().bytes().all(is_plain) {
                    return None;
                }
            }
            _ => kept.push(segment),
        }
    }
    if path.ends_with("/.") || path.ends_with("/..") {
        kept.push("");
    }
    Some(kept.iter().map(|segment| format!("/{segment}")).collect())
}

#[cfg(test)]
mod tests {
    use boon::{CompileError, Schemas};
    use serde_json::json;

    use super::{
        NEWEST_DRAFT, dialect_addresses, draft_of, engine_without_catalog, external_address, join,
        remove_dot_segments,
    };

    #[test]
    fn a_dialect_belongs_to_the_draft_that_the_engine_uses_for_it() {
        // Each draft finds one of these anchors that the drafts before it do not.
        let anchors = [
            ("draft-04", "not", json!({"id": "#a"})),
            ("draft-06", "not", json!({"$id": "#a"})),
            ("draft-07", "if", json!({"$id": "#a"})),
            ("draft/2019-09", "not", json!({"$anchor": "a"})),
            (NEWEST_DRAFT, "not", json!({"$dynamicAnchor": "a"})),
        ];
        for address in dialect_addresses() {
            let newest = anchors.iter().rfind(|(_, keyword, named)| {
                let schema = json!({"$schema": address, *keyword: named});
                let mut engine = engine_without_catalog();
                engine.add_resource("https://a/", schema).unwrap();
                engine.compile("https://a/#a", &mut Schemas::new()).is_ok()
            });
            let theirs = newest.map(|(draft, ..)| *draft);
            assert_eq!(draft_of(&address), theirs, "{address}");
        }
    }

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
            let ours = remove_dot_segments(&path).map(|path| format!("https://a{path}"));
            assert_eq!(
                external_address(&format!("https://a{path}")),
                ours,
                "{path}"
            );
        }
    }

    /// Where the engine would complete an address in another way, ours is `None` or not in normal
    /// form, so that no schema can have it.
    #[test]
    fn a_relative_reference_is_completed_as_in_the_engine_or_not_at_all() {
        let pieces = [
            "a", ".", "..", "/", "//", "?", ":", "|", "\\", "%2e", "%2E%2e", "C:", "c|", "%",
            "%C3%A9", "\u{e9}", " ", "\t", "@", ";=",
        ];
        let mut texts = vec![String::new()];
        for from in 0..421 {
            texts.extend(pieces.map(|piece| format!("{}{piece}", texts[from])));
        }
        assert_eq!(texts.last().unwrap(), ";=;=;=");
        let bases = [
            "https://example.com/a/b?q",
            "http://a:b@h:8/C:/",
            "https://h/%C3%A9/c|/a",
        ];
        let mut completed = 0;
        for (base, text) in bases
            .iter()
            .flat_map(|base| texts.iter().map(move |t| (base, t)))
        {
            let Some(ours) = join(base, text) else {
                continue;
            };
            if external_address(&ours).as_ref() != Some(&ours) {
                continue;
            }
            // The engine loads what `$ref` leads to, except the schema itself. Unlike later drafts,
            // Draft 4 allows any text there.
            let draft_4 = "http://json-schema.org/draft-04/schema#";
            let schema = json!({"$schema": draft_4, "$ref": text});
            let mut engine = engine_without_catalog();
            engine.add_resource(base, schema).unwrap();
            let theirs = match engine.compile(base, &mut Schemas::new()) {
                Err(CompileError::LoadUrlError { url, .. }) => url,
                result => result.map(|_| (*base).to_owned()).unwrap(),
            };
            assert_eq!(ours, theirs, "{base} {text}");
            completed += 1;
        }
        assert!(completed > 5_000, "{completed}");
    }

    #[test]
    fn a_relative_reference_needs_a_base_on_the_web() {
        for base in [
            "",
            "urn:a",
            "urn:a/b",
            "a:/b",
            "a:///b",
            "a://b/c",
            "file://b/c",
        ] {
            for reference in ["g", "/g", "../g", "?y", "", "."] {
                assert_eq!(join(base, reference), None, "{base} {reference}");
            }
            assert_eq!(join(base, "a:b/../c").as_deref(), Some("a:b/../c"));
        }
    }
}
