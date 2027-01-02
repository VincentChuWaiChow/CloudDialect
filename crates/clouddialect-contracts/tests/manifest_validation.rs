use std::{env, fs};

use clouddialect_contracts::{
    CatalogSnapshot, ErrorCategory, ManifestFidelity, ManifestOutcome, ManifestValidationResult,
    ManifestValidator, PackManifest,
};

const MANIFEST: &str = r#"
# TOML 1.0-compatible pack declaration, not execution authority.
[pack]
id = "io.clouddialect.python.oss-to-s3"
version = "0.1.0-rc.1+build.1"
name = "OSS to S3"
description = "Local-validation example"
[source]
cloud = "alibaba"
service = "oss"
language = "python"
language_version_range = ">=3.8.0, <4.0.0"
[target]
cloud = "aws"
service = "s3"
[schema_refs]
contract_schema_version = "1.0.0"
evidence_record_schema_version = "1.0.0"
verification_result_schema_version = "1.0.0"
[compatibility]
catalog_min = "1.0.0"
catalog_max = "1.0.0"
[capabilities]
format_version = "1.0.0"
requirements = []
[[operations]]
id = "upload_object"
behavioral_fidelity = "full"
assumptions = []
limitations = []
[[operations]]
id = "delete_object"
behavioral_fidelity = "unsupported"
assumptions = []
limitations = []
[[toolchain]]
name = "boto3"
version_range = ">=1.28.0"
[contracts.upload_object]
id = "cef-contract-upload-001"
format_version = "1.0.0"
"#;

fn value() -> toml::Value {
    toml::from_str(MANIFEST).unwrap()
}

fn validator() -> ManifestValidator {
    ManifestValidator::new(CatalogSnapshot::embedded().unwrap())
}

fn validate(value: &toml::Value) -> ManifestValidationResult {
    validator().validate_manifest(toml::to_string(value).unwrap().as_bytes())
}

fn fails_at(result: &ManifestValidationResult, path: &str, category: ErrorCategory) {
    assert_eq!(result.outcome, ManifestOutcome::Fail, "{result:?}");
    assert!(result.structural_errors.is_empty(), "{result:?}");
    assert!(
        result.semantic_errors.iter().any(|error| {
            error.field_path.as_deref() == Some(path) && error.category == category
        }),
        "expected {path} ({category:?}): {result:?}"
    );
}

#[test]
fn complete_toml_10_manifest_passes_without_acceptance_or_external_reference_claims() {
    let result = validator().validate_manifest(MANIFEST.as_bytes());
    assert_eq!(result.outcome, ManifestOutcome::Pass, "{result:?}");
    assert!(result.structural_errors.is_empty());
    assert!(result.semantic_errors.is_empty());
    assert!(result.warnings.is_empty());
    let encoded = serde_json::to_value(result).unwrap();
    assert_eq!(encoded.as_object().unwrap().len(), 4);
    assert!(encoded.get("accepted").is_none());
    // Contract existence and catalog compatibility are not this local phase.
    let mut input = value();
    input["contracts"]["upload_object"]["id"] = "not-in-any-instance-store".into();
    input["schema_refs"]["contract_schema_version"] = "99.0.0".into();
    input["compatibility"]["catalog_min"] = "9.0.0".into();
    input["compatibility"]["catalog_max"] = "9.0.0".into();
    assert_eq!(validate(&input).outcome, ManifestOutcome::Pass);
}

#[test]
fn reverse_dns_pack_identifier_is_whole_string_ascii_and_dot_separated() {
    for id in ["io.example", "a.b", "a-1.b2-c"] {
        let mut input = value();
        input["pack"]["id"] = id.into();
        assert_eq!(validate(&input).outcome, ManifestOutcome::Pass, "{id}");
    }
    for id in [
        "",
        "single",
        "Io.example",
        "1a.b",
        ".a.b",
        "a..b",
        "a_b.c",
        "a.b\n",
        "é.b",
    ] {
        let mut input = value();
        input["pack"]["id"] = id.into();
        fails_at(&validate(&input), "pack.id", ErrorCategory::Semantic);
    }
}

#[test]
fn all_version_fields_use_full_semver_syntax_without_conflating_spaces() {
    for (section, field) in [
        ("pack", "version"),
        ("compatibility", "catalog_min"),
        ("compatibility", "catalog_max"),
        ("schema_refs", "contract_schema_version"),
        ("schema_refs", "evidence_record_schema_version"),
        ("schema_refs", "verification_result_schema_version"),
    ] {
        for version in [
            "1.2.3-rc.1",
            "1.2.3+build.1",
            "1.2.3-0",
            "1.2.3-999999999999999999999999999999999999999",
        ] {
            let mut input = value();
            input[section][field] = version.into();
            if field == "catalog_min" {
                input[section]["catalog_max"] = "2.0.0".into();
            }
            assert_eq!(
                validate(&input).outcome,
                ManifestOutcome::Pass,
                "{section}.{field}: {version}"
            );
        }
        for version in ["1.2", "01.2.3", "1.2.3-01", "1.2.3+", "1.2.3-", "1.2.3\n"] {
            let mut input = value();
            input[section][field] = version.into();
            fails_at(
                &validate(&input),
                &format!("{section}.{field}"),
                ErrorCategory::Version,
            );
        }
        let mut input = value();
        input[section][field] = "18446744073709551616.0.0".into();
        fails_at(
            &validate(&input),
            &format!("{section}.{field}"),
            ErrorCategory::UnsupportedVersion,
        );
    }
}

/// The only errors are semantic ones at these places, in this order.
fn fails_only_at(result: ManifestValidationResult, expected: &[(&str, &str)]) {
    assert_eq!(result.outcome, ManifestOutcome::Fail, "{result:?}");
    let errors: Vec<_> = result
        .semantic_errors
        .iter()
        .map(|error| {
            assert_eq!(error.category, ErrorCategory::Semantic);
            (
                error.field_path.as_deref().unwrap(),
                error.description.as_str(),
            )
        })
        .collect();
    assert_eq!(errors, expected);
}

// Req 5.2
#[test]
fn every_operation_lists_its_assumptions_and_limitations_even_if_there_are_none() {
    let texts = [
        (
            "assumptions",
            "Operation must list its assumptions, even if there are none",
        ),
        (
            "limitations",
            "Operation must list its limitations, even if there are none",
        ),
    ];
    let without = |input: &mut toml::Value, index: usize, field: &str| {
        let entry = input["operations"][index].as_table_mut().unwrap();
        entry.remove(field).unwrap();
    };
    for fidelity in ["full", "partial", "unsupported"] {
        for index in [0, 1] {
            let mut both = value();
            both["operations"][index]["behavioral_fidelity"] = fidelity.into();
            for (field, text) in texts {
                let mut input = both.clone();
                without(&mut input, index, field);
                let path = format!("operations[{index}].{field}");
                fails_only_at(validate(&input), &[(&path, text)]);
            }
            for (field, _) in texts {
                without(&mut both, index, field);
            }
            let paths = texts.map(|(field, _)| format!("operations[{index}].{field}"));
            fails_only_at(
                validate(&both),
                &[(&paths[0], texts[0].1), (&paths[1], texts[1].1)],
            );
        }
    }
    // Every operation is checked, not only the first incomplete one.
    let mut input = value();
    let entries = input["operations"].as_array_mut().unwrap();
    entries.push(entries[0].clone());
    entries[2]["id"] = "other".into();
    for index in [0, 2] {
        without(&mut input, index, "limitations");
    }
    fails_only_at(
        validate(&input),
        &[
            ("operations[0].limitations", texts[1].1),
            ("operations[2].limitations", texts[1].1),
        ],
    );
}

// Req 5.1
#[test]
fn every_empty_field_of_pack_source_and_target_is_reported() {
    let paths = [
        "pack.description",
        "pack.name",
        "source.cloud",
        "source.language",
        "source.service",
        "target.cloud",
        "target.service",
    ];
    let mut all = value();
    for path in paths {
        let (section, field) = path.split_once('.').unwrap();
        let mut input = value();
        // Only the empty string counts as empty.
        input[section][field] = " ".into();
        assert_eq!(validate(&input).outcome, ManifestOutcome::Pass, "{path}");
        input[section][field] = "".into();
        all[section][field] = "".into();
        fails_only_at(
            validate(&input),
            &[(path, "Manifest field must not be empty")],
        );
    }
    fails_only_at(
        validate(&all),
        &paths.map(|path| (path, "Manifest field must not be empty")),
    );
}

// Req 5.5
#[test]
fn every_toolchain_dependency_needs_a_name_whatever_the_operations_are() {
    for fidelity in ["full", "unsupported"] {
        let mut input = value();
        input["operations"][0]["behavioral_fidelity"] = fidelity.into();
        let tools = input["toolchain"].as_array_mut().unwrap();
        tools.resize(4, tools[0].clone());
        tools[0]["name"] = "".into();
        // Only the empty string counts as empty.
        tools[1]["name"] = " ".into();
        tools[3]["name"] = "".into();
        let text = "Toolchain dependency name must not be empty";
        fails_only_at(
            validate(&input),
            &[("toolchain[0].name", text), ("toolchain[3].name", text)],
        );
    }
}

// Req 5.4
#[test]
fn the_minimum_catalog_version_is_not_above_the_maximum() {
    let with = |min: &str, max: &str| {
        let mut input = value();
        input["compatibility"]["catalog_min"] = min.into();
        input["compatibility"]["catalog_max"] = max.into();
        validate(&input)
    };
    for (min, max) in [
        ("1.0.0", "1.0.0"),
        ("1.9.0", "1.10.0"),
        ("1.0.0-rc.1", "1.0.0"),
        ("1.0.0-rc.2", "1.0.0-rc.10"),
        // Build metadata doesn't count.
        ("1.0.0+b", "1.0.0+a"),
    ] {
        let result = with(min, max);
        assert_eq!(result.outcome, ManifestOutcome::Pass, "{min} {max}");
    }
    for (min, max) in [
        ("9.0.0", "1.0.0"),
        ("1.10.0", "1.9.0"),
        ("1.0.1", "1.0.0"),
        ("1.0.0", "1.0.0-rc.1"),
        ("1.0.0-rc.10", "1.0.0-rc.2"),
    ] {
        fails_only_at(
            with(min, max),
            &[(
                "compatibility.catalog_min",
                "Minimum catalog version must not be above the maximum",
            )],
        );
    }
    // A version that can't be read is the only error.
    let (version, unsupported) = (ErrorCategory::Version, ErrorCategory::UnsupportedVersion);
    let huge = "18446744073709551616.0.0";
    for (min, max, path, category) in [
        ("9", "1.0.0", "compatibility.catalog_min", version),
        ("9.0.0", "1", "compatibility.catalog_max", version),
        (huge, "1.0.0", "compatibility.catalog_min", unsupported),
        ("9.0.0", huge, "compatibility.catalog_max", unsupported),
    ] {
        let result = with(min, max);
        assert_eq!(result.semantic_errors.len(), 1, "{result:?}");
        fails_at(&result, path, category);
    }
}

#[test]
fn fidelity_is_closed_and_executable_operations_need_nonempty_toolchain() {
    for fidelity in ["full", "partial"] {
        let mut input = value();
        input["operations"][0]["behavioral_fidelity"] = fidelity.into();
        assert_eq!(validate(&input).outcome, ManifestOutcome::Pass);
        input.as_table_mut().unwrap().remove("toolchain");
        fails_at(&validate(&input), "toolchain", ErrorCategory::Semantic);
        input
            .as_table_mut()
            .unwrap()
            .insert("toolchain".into(), toml::Value::Array(vec![]));
        fails_at(&validate(&input), "toolchain", ErrorCategory::Semantic);
    }
    for fidelity in ["FULL", "equivalent-within-contract", "full-featured"] {
        let mut input = value();
        input["operations"][0]["behavioral_fidelity"] = fidelity.into();
        let result = validate(&input);
        assert_eq!(result.outcome, ManifestOutcome::Fail);
        assert_eq!(
            result.structural_errors[0].category,
            ErrorCategory::Unparseable
        );
    }
}

#[test]
fn contract_references_are_exact_closed_shapes_with_nonempty_id_and_semver() {
    let mut input = value();
    input["contracts"]["upload_object"]["id"] = "".into();
    fails_at(
        &validate(&input),
        "contracts.upload_object.id",
        ErrorCategory::Semantic,
    );
    for version in ["1.2.3-rc.1+build.1", "1.2.3-0"] {
        let mut input = value();
        input["contracts"]["upload_object"]["format_version"] = version.into();
        assert_eq!(validate(&input).outcome, ManifestOutcome::Pass);
    }
    let mut input = value();
    input["contracts"]["upload_object"]["format_version"] = "1.0".into();
    fails_at(
        &validate(&input),
        "contracts.upload_object.format_version",
        ErrorCategory::Version,
    );
    for field in ["id", "format_version"] {
        let mut input = value();
        input["contracts"]["upload_object"]
            .as_table_mut()
            .unwrap()
            .remove(field);
        assert_eq!(
            validate(&input).structural_errors[0].category,
            ErrorCategory::Unparseable
        );
    }
    let mut input = value();
    input["contracts"]["upload_object"]
        .as_table_mut()
        .unwrap()
        .insert("obligations".into(), toml::Value::Array(vec![]));
    assert_eq!(
        validate(&input).structural_errors[0].category,
        ErrorCategory::Unparseable
    );
}

#[test]
fn unsupported_operations_remain_accessible_and_need_no_toolchain() {
    let mut input = value();
    input["operations"].as_array_mut().unwrap().remove(0);
    input.as_table_mut().unwrap().remove("toolchain");
    assert_eq!(validate(&input).outcome, ManifestOutcome::Pass);
    let parsed: PackManifest = input.try_into().unwrap();
    assert_eq!(parsed.operations.len(), 1);
    assert_eq!(parsed.operations[0].id, "delete_object");
    assert_eq!(
        parsed.operations[0].behavioral_fidelity,
        ManifestFidelity::Unsupported
    );
}

#[test]
fn extensions_preserve_toml_values_but_cannot_shadow_top_level_core_tables() {
    let extended = format!(
        "{MANIFEST}\n[x]\n\"vendor:counter\" = 9007199254740993\nobserved_at = 2026-10-22T12:00:00Z\nnested = {{ pack = 'opaque' }}\n"
    );
    assert_eq!(
        validator().validate_manifest(extended.as_bytes()).outcome,
        ManifestOutcome::Pass
    );
    let parsed: PackManifest = toml::from_str(&extended).unwrap();
    assert_eq!(
        parsed.x.as_ref().unwrap()["vendor:counter"].as_integer(),
        Some(9007199254740993)
    );
    assert!(parsed.x.as_ref().unwrap()["observed_at"].is_datetime());
    for key in [
        "pack",
        "source",
        "target",
        "schema_refs",
        "compatibility",
        "capabilities",
        "operations",
        "toolchain",
        "contracts",
        "x",
    ] {
        let mut input = value();
        input
            .as_table_mut()
            .unwrap()
            .insert("x".into(), toml::Value::Table(toml::map::Map::new()));
        input["x"]
            .as_table_mut()
            .unwrap()
            .insert(key.into(), toml::Value::Boolean(true));
        fails_at(
            &validate(&input),
            &format!("x.{key}"),
            ErrorCategory::Semantic,
        );
    }
    let mut input = value();
    input
        .as_table_mut()
        .unwrap()
        .insert("x".into(), "not-a-table".into());
    fails_at(&validate(&input), "x", ErrorCategory::Semantic);
}

// Req 5.2
#[test]
fn every_empty_operation_id_is_reported_where_it_stands() {
    let mut input = value();
    input["operations"][1]["id"] = "".into();
    input["operations"][1]["behavioral_fidelity"] = "partial".into();
    let found = |result: ManifestValidationResult| -> Vec<_> {
        assert_eq!(result.outcome, ManifestOutcome::Fail, "{result:?}");
        result
            .semantic_errors
            .into_iter()
            .map(|error| {
                assert_eq!(error.category, ErrorCategory::Semantic);
                (error.field_path.unwrap(), error.description)
            })
            .collect()
    };
    let error = |index, text: &str| (format!("operations[{index}].id"), text.to_owned());
    let empty = "Operation identifier must not be empty";
    assert_eq!(found(validate(&input)), [error(1, empty)]);
    // Nothing else asks for the identifier of an unsupported operation.
    input["operations"][1]["behavioral_fidelity"] = "unsupported".into();
    assert_eq!(found(validate(&input)), [error(1, empty)]);
    // A second empty identifier is also a repetition.
    input["operations"][0]["id"] = "".into();
    assert_eq!(
        found(validate(&input)),
        [
            error(0, empty),
            // Errors at the same place are sorted by their text.
            error(1, "Operation identifier must be unique"),
            error(1, empty)
        ]
    );
}

// Req 5.2
#[test]
fn every_repeated_operation_id_is_reported_where_it_stands() {
    let with_ids = |ids: &[&str]| {
        let mut input = value();
        let entries = input["operations"].as_array_mut().unwrap();
        // Different entries: the same id is full in one and unsupported in the other.
        *entries = (0..ids.len())
            .map(|index| entries[index % 2].clone())
            .collect();
        for (entry, id) in entries.iter_mut().zip(ids) {
            entry["id"] = (*id).into();
        }
        validate(&input)
    };
    let result = with_ids(&["a", "b", "a", "c", "a", "b", "g", "d", "e", "f", "g", "a"]);
    assert_eq!(result.outcome, ManifestOutcome::Fail);
    let errors: Vec<_> = result
        .semantic_errors
        .iter()
        .map(|error| {
            assert_eq!(error.category, ErrorCategory::Semantic);
            assert_eq!(error.description, "Operation identifier must be unique");
            error.field_path.as_deref().unwrap()
        })
        .collect();
    assert_eq!(
        errors,
        [
            "operations[10].id",
            "operations[11].id",
            "operations[2].id",
            "operations[4].id",
            "operations[5].id"
        ]
    );
    // Equal entries repeat an id too.
    let mut input = value();
    let entries = input["operations"].as_array_mut().unwrap();
    entries.push(entries[0].clone());
    fails_at(
        &validate(&input),
        "operations[2].id",
        ErrorCategory::Semantic,
    );
    // Identifiers are compared byte for byte, like the keys of `[contracts]`.
    let result = with_ids(&["a", "A", "a ", " ", "\u{e9}", "e\u{301}"]);
    assert_eq!(result.outcome, ManifestOutcome::Pass, "{result:?}");
}

fn capability() -> toml::Value {
    toml::from_str("id = 'test-store'\noperation_id = 'upload_object'\naction = 'write'\nresource = 'logical-store'\npurpose = 'behavioral-test'\n").unwrap()
}

fn with_capability() -> toml::Value {
    let mut input = value();
    input["capabilities"]["requirements"] = toml::Value::Array(vec![capability()]);
    input
}

#[test]
fn capability_version_fields_actions_and_operation_references_are_checked_locally() {
    for version in ["1.0.0", "1.0.0+build.1"] {
        let mut input = with_capability();
        input["capabilities"]["format_version"] = version.into();
        assert_eq!(validate(&input).outcome, ManifestOutcome::Pass);
    }
    for version in ["99.0.0", "1.0.1", "1.0.0-rc.1"] {
        let mut input = with_capability();
        input["capabilities"]["format_version"] = version.into();
        fails_at(
            &validate(&input),
            "capabilities.format_version",
            ErrorCategory::UnsupportedVersion,
        );
    }
    let mut input = with_capability();
    input["capabilities"]["format_version"] = "1.0".into();
    fails_at(
        &validate(&input),
        "capabilities.format_version",
        ErrorCategory::Version,
    );
    for field in ["id", "operation_id", "resource", "purpose"] {
        let mut input = with_capability();
        input["capabilities"]["requirements"][0][field] = "".into();
        fails_at(
            &validate(&input),
            &format!("capabilities.requirements[0].{field}"),
            ErrorCategory::Semantic,
        );
    }
    let mut input = with_capability();
    input["capabilities"]["requirements"][0]["operation_id"] = "not-declared".into();
    fails_at(
        &validate(&input),
        "capabilities.requirements[0].operation_id",
        ErrorCategory::Semantic,
    );
    let mut input = with_capability();
    input["capabilities"]["requirements"]
        .as_array_mut()
        .unwrap()
        .push(capability());
    fails_at(
        &validate(&input),
        "capabilities.requirements[1].id",
        ErrorCategory::Semantic,
    );
    for action in ["*", "Read", "admin"] {
        let mut input = with_capability();
        input["capabilities"]["requirements"][0]["action"] = action.into();
        assert_eq!(
            validate(&input).structural_errors[0].category,
            ErrorCategory::Unparseable
        );
    }
}

#[test]
fn capability_tables_are_required_closed_and_extensions_never_grant_authority() {
    for field in ["format_version", "requirements"] {
        let mut input = value();
        input["capabilities"].as_table_mut().unwrap().remove(field);
        assert_eq!(
            validate(&input).structural_errors[0].category,
            ErrorCategory::Unparseable
        );
    }
    for field in ["id", "operation_id", "action", "resource", "purpose"] {
        let mut input = with_capability();
        input["capabilities"]["requirements"][0]
            .as_table_mut()
            .unwrap()
            .remove(field);
        assert_eq!(
            validate(&input).structural_errors[0].category,
            ErrorCategory::Unparseable
        );
    }
    let mut input = with_capability();
    input["capabilities"]["requirements"][0]
        .as_table_mut()
        .unwrap()
        .insert("grant".into(), toml::Value::Boolean(true));
    assert_eq!(
        validate(&input).structural_errors[0].category,
        ErrorCategory::Unparseable
    );
    let mut input = value();
    input["capabilities"]
        .as_table_mut()
        .unwrap()
        .insert("grants".into(), toml::Value::Array(vec![]));
    assert_eq!(
        validate(&input).structural_errors[0].category,
        ErrorCategory::Unparseable
    );
    // All closed actions may be requested; Spec2 admission, not parsing, denies
    // prohibited worker actions. Resource strings are never expanded here.
    for action in [
        "read", "write", "execute", "network", "model", "propose", "approve", "deploy", "delete",
    ] {
        let mut input = with_capability();
        input["capabilities"]["requirements"][0]["action"] = action.into();
        input["capabilities"]["requirements"][0]["resource"] = "../unresolved/*".into();
        assert_eq!(validate(&input).outcome, ManifestOutcome::Pass);
    }
    let mut input = with_capability();
    input
        .as_table_mut()
        .unwrap()
        .insert("x".into(), toml::Value::Table(toml::map::Map::new()));
    input["x"]
        .as_table_mut()
        .unwrap()
        .insert("capabilities".into(), capability());
    fails_at(&validate(&input), "x.capabilities", ErrorCategory::Semantic);
    input.as_table_mut().unwrap().remove("capabilities");
    assert_eq!(
        validate(&input).structural_errors[0].category,
        ErrorCategory::Unparseable
    );
}

#[test]
fn source_and_toolchain_ranges_follow_cargo_comparator_syntax() {
    for range in [
        ">=1.2.3, <2.0.0",
        "^1.2",
        "~1.2.3",
        "*",
        "=1.2.3-rc.1",
        "1.2.3+build.1",
    ] {
        let mut input = value();
        input["source"]["language_version_range"] = range.into();
        input["toolchain"][0]["version_range"] = range.into();
        assert_eq!(validate(&input).outcome, ManifestOutcome::Pass, "{range}");
    }
    for range in [
        "",
        ">=1.0 <2.0",
        "1.0.0 || 2.0.0",
        "1.0.0 - 2.0.0",
        "@1.0.0",
        "1.2.3-01",
    ] {
        let mut input = value();
        input["source"]["language_version_range"] = range.into();
        fails_at(
            &validate(&input),
            "source.language_version_range",
            ErrorCategory::Semantic,
        );
        let mut input = value();
        input["toolchain"][0]["version_range"] = range.into();
        fails_at(
            &validate(&input),
            "toolchain[0].version_range",
            ErrorCategory::Semantic,
        );
    }
}

#[test]
fn malformed_utf8_toml_shapes_unknown_fields_and_duplicates_fail_without_input_leaks() {
    let parser = validator();
    let invalid_utf8 = parser.validate_manifest(&[b'#', 0xff]);
    assert_eq!(
        invalid_utf8.structural_errors[0].category,
        ErrorCategory::Unparseable
    );
    assert_eq!(invalid_utf8.structural_errors[0].byte_offset, Some(1));
    for input in [
        "",
        "pack = [",
        "secret = 'DO_NOT_ECHO_SECRET'\n",
        "[pack]\nid = 'DO_NOT_ECHO_SECRET'\nid = 'duplicate'\n",
    ] {
        let result = parser.validate_manifest(input.as_bytes());
        assert_eq!(result.outcome, ManifestOutcome::Fail);
        assert_eq!(result.structural_errors.len(), 1);
        assert_eq!(
            result.structural_errors[0].category,
            ErrorCategory::Unparseable
        );
        assert!(result.semantic_errors.is_empty());
        assert!(
            !serde_json::to_string(&result)
                .unwrap()
                .contains("DO_NOT_ECHO_SECRET")
        );
    }
    for section in [
        "pack",
        "source",
        "target",
        "schema_refs",
        "compatibility",
        "capabilities",
        "operations",
        "contracts",
    ] {
        let mut input = value();
        input.as_table_mut().unwrap().remove(section);
        assert_eq!(
            validate(&input).structural_errors[0].category,
            ErrorCategory::Unparseable
        );
    }
    let mut input = value();
    input
        .as_table_mut()
        .unwrap()
        .insert("authority".into(), "DO_NOT_ECHO_SECRET".into());
    let result = validate(&input);
    assert_eq!(
        result.structural_errors[0].category,
        ErrorCategory::Unparseable
    );
    assert!(
        !serde_json::to_string(&result)
            .unwrap()
            .contains("DO_NOT_ECHO_SECRET")
    );
}

fn with_probe(lines: &str) -> String {
    format!("{MANIFEST}[x.probe]\n{lines}\n")
}

/// NFR-1.2: any TOML 1.0 parser can read a valid manifest. `^` marks what only TOML 1.1 has.
#[test]
fn toml_1_1_syntax_is_unparseable_where_it_starts() {
    for marked in [
        "a = {^\nb = 1}",
        "a = {^\r\nb = 1}",
        "a = {b = 1^\n}",
        "a = {b = 1,^\nc = 2}",
        "a = {b = 1 ^# note\n}",
        "a = {b = 1,^}",
        "a = {b = 1 , ^}",
        "a = {b = {c = 1,^}, d = 2}",
        "a = [\n{b = 1},\n{b = 1,^},\n]",
        "a = {b = [\n1,\n],^\nc = 2}",
        "a = {b = {},^\nc = 2}",
        r#"a = "^\e[0m""#,
        r#"a = "\\^\x41""#,
        r#"a = """"^\e""""#,
        r#"a = {b = "^\e"}"#,
        r#""^\x41" = 1"#,
        r#"[x."^\e"]"#,
        "a = ^07:32",
        "a = ^07:32 # 07:32:00",
        "a = [07:32:00, ^07:32]",
        "a = 1979-05-27T^07:32",
        "a = 1979-05-27 ^07:32Z",
        "a = 1979-05-27T^07:32-07:00",
        "a = '''b''''\nc = ^07:32 # '",
        "a = \"\"\"b\"\"\"\"\nc = ^07:32 # \"",
    ] {
        let start = with_probe(marked).find('^').unwrap();
        let input = with_probe(&marked.replace('^', ""));
        let result = validator().validate_manifest(input.as_bytes());
        assert_eq!(result.outcome, ManifestOutcome::Fail, "{marked}");
        let [error] = result.structural_errors.as_slice() else {
            panic!("{marked}: {result:?}");
        };
        assert_eq!(error.category, ErrorCategory::Unparseable, "{marked}");
        assert_eq!(error.byte_offset, Some(start), "{marked}");
        assert!(error.description.contains("TOML 1.0"), "{marked}");
    }
}

/// A parser that miscounts nested brackets overflows its stack here, which ends the process.
#[test]
fn deeply_nested_brackets_are_unparseable() {
    let lines = format!(
        "a = {{{}\nb = {}",
        "[]".repeat(100_000),
        "[".repeat(100_000)
    );
    let result = validator().validate_manifest(with_probe(&lines).as_bytes());
    assert_eq!(result.outcome, ManifestOutcome::Fail);
    let categories: Vec<_> = (result.structural_errors.iter().map(|e| e.category)).collect();
    assert_eq!(categories, [ErrorCategory::Unparseable]);
}

/// The parser allows 80 brackets and 80 parts in each key, so together thousands of levels.
/// `^` marks the first value on level 129. `[x.probe]` takes two levels.
#[test]
fn values_more_than_128_levels_deep_are_unparseable() {
    let key = |parts| vec!["a"; parts].join(".");
    let arrays = |n| key(78) + " = " + &"[".repeat(n) + "^1, 2" + &"]".repeat(n);
    let tables = |n| format!("{} = {{{}.^a.a = 1}}", key(64), key(n));
    let deepest = format!("{} = {{", key(79)).repeat(79) + "a = 1" + &"}".repeat(79);
    let validate = |marked: &str| {
        validator().validate_manifest(with_probe(&marked.replace('^', "")).as_bytes())
    };
    for fits in [arrays(48), tables(60)] {
        let result = validate(&fits);
        assert_eq!(result.outcome, ManifestOutcome::Pass, "{fits}\n{result:?}");
    }
    for marked in [arrays(49), tables(62), deepest] {
        let result = validate(&marked);
        let [error] = result.structural_errors.as_slice() else {
            panic!("{marked}: {result:?}");
        };
        assert_eq!(error.category, ErrorCategory::Unparseable, "{marked}");
        assert!(error.description.contains("128 levels"), "{marked}");
        if let Some(start) = with_probe(&marked).find('^') {
            assert_eq!(error.byte_offset, Some(start), "{marked}");
        }
    }
}

#[test]
fn toml_1_0_syntax_that_resembles_toml_1_1_passes() {
    for lines in [
        "a = {}\nb = { }\nc = [\n{}, # {\n]",
        "a = {b = [\n1, # note\n2,\n], c = [1,], d = {e = 1}}\nf = 1",
        "a = {b = \"\"\"\n# text,\n\"\"\", c = '''\n,\n''', d = \",\", e = ','}",
        r#"a = "\\e \\x41 \u0065" # \e"#,
        r"a = '\e \x41'",
        "'\\e' = '''\n\\x41'''",
        "\"\\\\e\" = \"\"\"\\\\x41\\\n  \"\"\"",
        r#"a = "{\"{"
b = '{'
c = """{"{"""
d = '''{'{'''
"{" = 1 # {
e = 1"#,
        r#"a = """{"""""
b = '''{'''''
c = """"""
d = ''''''
e = ""
f = ''
g = 1"#,
        "a = 07:32:00\nb = 07:32:00.5\nc = \"07:32\"\nd = '07:32' # 07:32",
        "a = 1979-05-27\nb = 1979-05-27T07:32:00Z\nc = 1979-05-27 07:32:00+07:00\nd = 1979-05-27t07:32:00.5-07:00",
    ] {
        let result = validator().validate_manifest(with_probe(lines).as_bytes());
        assert_eq!(result.outcome, ManifestOutcome::Pass, "{lines}\n{result:?}");
    }
}

/// scripts/verification/contracts-evidence-foundation/toml_cases.py wrote the cases, with the
/// verdicts of Python's `tomllib`. `TOML_CASES` names another file of cases, for a larger run.
#[test]
fn random_toml_gets_the_verdict_of_an_independent_toml_1_0_reader() {
    // The path that was compiled in belongs to another checkout if this one reuses its build.
    let root = env::var("CARGO_MANIFEST_DIR").unwrap_or(env!("CARGO_MANIFEST_DIR").to_owned());
    let committed = format!("{root}/tests/support/toml_cases.jsonl");
    let file = env::var("TOML_CASES").unwrap_or(committed);
    let validator = validator();
    let mut seen = [0, 0];
    for line in fs::read_to_string(&file).unwrap().lines() {
        let case: serde_json::Value = serde_json::from_str(line).unwrap();
        let toml_1_0 = case["toml_1_0"].as_bool().unwrap();
        let input = with_probe(case["text"].as_str().unwrap());
        let result = validator.validate_manifest(input.as_bytes());
        assert_eq!(
            result.outcome == ManifestOutcome::Pass,
            toml_1_0,
            "{line}\n{result:?}"
        );
        seen[usize::from(toml_1_0)] += 1;
    }
    println!("{seen:?} cases agree in {file}");
    assert!(seen[0] > 0 && seen[1] > 0);
}

#[test]
fn local_diagnostics_are_deterministic_contextual_and_escape_opaque_contract_keys() {
    let mut input = value();
    input["pack"]["version"] = "1".into();
    let reference = input["contracts"]["upload_object"].clone();
    input["contracts"]
        .as_table_mut()
        .unwrap()
        .insert("z".into(), reference.clone());
    input["contracts"]
        .as_table_mut()
        .unwrap()
        .insert("a".into(), reference.clone());
    input["contracts"]["a"]["id"] = "".into();
    input["contracts"]["z"]["format_version"] = "1".into();
    input["contracts"]
        .as_table_mut()
        .unwrap()
        .insert("unsafe.key\n".into(), reference);
    input["contracts"]["unsafe.key\n"]["id"] = "".into();
    let result = validate(&input);
    assert_eq!(result, validate(&input));
    fails_at(
        &result,
        "contracts[\"unsafe.key\\n\"].id",
        ErrorCategory::Semantic,
    );
    for error in &result.semantic_errors {
        assert_eq!(
            error.document_id.as_deref(),
            Some("io.clouddialect.python.oss-to-s3")
        );
        assert!(
            error.format_version.is_none(),
            "pack version is not a document format version"
        );
        assert!(error.byte_offset.is_none());
    }
}
