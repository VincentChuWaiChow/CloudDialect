//! Bundled schema catalog loading and resolution.

mod addresses;
mod catalog;
mod embedded;
mod loader;
mod resources;
mod snapshot;

pub(crate) use addresses::{
    NEWEST_DRAFT, engine_without_catalog, is_dialect, percent_decode, split_fragment,
};
pub use catalog::{CatalogEntry, CatalogIndex, ResolverResource};
pub use embedded::get_embedded_schema;
pub use loader::CatalogUrlLoader;
pub(crate) use resources::{CatalogSchemas, Found, Node, Problem, is_marked, read_json};
pub use snapshot::CatalogSnapshot;
