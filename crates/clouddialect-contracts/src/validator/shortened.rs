//! Req 11.1: identifiers and versions of unlimited length, made short enough for an error.

use std::borrow::Cow;

const LONGEST: usize = 128;
const KEPT: usize = 96;

/// A longer value keeps its start and gets its full length, which leaves it below `LONGEST`.
/// Two different values can look the same afterwards, so this is never an identity.
pub(crate) fn shortened(value: &str) -> Cow<'_, str> {
    if value.len() <= LONGEST {
        return Cow::Borrowed(value);
    }
    let start = &value[..value.floor_char_boundary(KEPT)];
    Cow::Owned(format!("{start}… [{} bytes]", value.len()))
}

/// The same for an optional field of an error.
pub(crate) fn shortened_field(value: Option<&str>) -> Option<String> {
    value.map(|value| shortened(value).into_owned())
}
