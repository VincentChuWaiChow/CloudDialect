use std::{
    cell::RefCell,
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
    process::Command,
    time::{Duration, Instant},
};

use clouddialect_contracts::schema;
use serde_json::{Value, json};

#[path = "support/documents.rs"]
mod documents;
#[path = "conformance.rs"]
#[allow(dead_code)]
mod runner;

use runner::fixtures;

struct Tree(PathBuf);

impl Tree {
    fn new() -> Self {
        let path =
            std::env::temp_dir().join(format!("clouddialect-conformance-{}", uuid::Uuid::new_v4()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }

    fn fixture(&self, name: &str, input: &[u8], expected: Value) -> PathBuf {
        let path = self.0.join(name);
        fs::create_dir_all(&path).unwrap();
        let file = if expected["document_kind"] == "manifest" {
            "input.toml"
        } else {
            "input.json"
        };
        fs::write(path.join(file), input).unwrap();
        fs::write(
            path.join("expected.json"),
            serde_json::to_vec(&expected).unwrap(),
        )
        .unwrap();
        path
    }
}

impl Drop for Tree {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn expected(phase: &str, kind: &str, outcome: &str) -> Value {
    json!({"phase":phase, "document_kind":kind, "outcome":outcome})
}

fn evidence() -> Value {
    documents::minimal_documents()[1].1.clone()
}

fn bytes(value: &Value) -> Vec<u8> {
    serde_json::to_vec(value).unwrap()
}

#[test]
fn discovery_filters_components_and_rejects_empty_or_escaping_selection() {
    let tree = Tree::new();
    assert!(fixtures::discover(&tree.0, None).is_err());
    for name in [
        "positive/evidence/one",
        "positive/evidence/two",
        "positive-neighbor/three",
    ] {
        tree.fixture(
            name,
            &bytes(&evidence()),
            expected("structural", "evidence-record", "pass"),
        );
    }
    let selected = fixtures::discover(&tree.0, Some("positive")).unwrap();
    assert_eq!(selected.len(), 2);
    assert!(selected.windows(2).all(|pair| pair[0] < pair[1]));
    assert!(
        selected
            .iter()
            .all(|p| p.starts_with(tree.0.join("positive")))
    );
    assert_eq!(fixtures::discover(&tree.0, None).unwrap().len(), 3);
    for invalid in [
        "",
        "missing",
        "../positive",
        "positive/../positive",
        "/positive",
        "positive\\evidence",
    ] {
        assert!(
            fixtures::discover(&tree.0, Some(invalid)).is_err(),
            "{invalid}"
        );
    }
}

#[test]
fn discovery_rejects_incomplete_ambiguous_and_symlinked_pairs() {
    let tree = Tree::new();
    let path = tree.fixture(
        "positive/case",
        &bytes(&evidence()),
        expected("structural", "evidence-record", "pass"),
    );
    fs::write(path.join("input.toml"), "").unwrap();
    assert!(fixtures::discover(&tree.0, None).is_err());
    fs::remove_file(path.join("input.toml")).unwrap();
    // A misspelt name hides no fixture. What macOS leaves behind is none.
    let other = tree.0.join("negative");
    fs::create_dir(&other).unwrap();
    for (name, is_harmless) in [
        (".DS_Store", true),
        ("Input.json", false),
        ("expect.json", false),
        ("input.yaml", false),
    ] {
        fs::write(other.join(name), "").unwrap();
        let found = fixtures::discover(&tree.0, None);
        assert_eq!(found.is_ok(), is_harmless, "{name}");
        assert!(found.err().is_none_or(|error| error.contains(name)));
        fs::remove_file(other.join(name)).unwrap();
    }
    fs::remove_file(path.join("expected.json")).unwrap();
    assert!(fixtures::discover(&tree.0, None).is_err());
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(path.join("input.json"), path.join("expected.json")).unwrap();
        assert!(fixtures::discover(&tree.0, None).is_err());
    }
}

#[test]
fn structural_outcomes_and_verbatim_warnings_use_real_public_validation() {
    let tree = Tree::new();
    for (kind, value) in documents::minimal_documents() {
        let name = serde_json::to_value(kind).unwrap();
        let path = tree.fixture(
            "case",
            &bytes(&value),
            expected("structural", name.as_str().unwrap(), "pass"),
        );
        fixtures::check_fixture(&path).unwrap();
    }
    let mut value = evidence();
    value["CORE:field"] = json!(true);
    let mut oracle = expected("structural", "evidence-record", "pass");
    oracle["warnings"] = json!([{"field_name_verbatim":"CORE:field", "description_contains":"reserved for core use"}]);
    let path = tree.fixture("case", &bytes(&value), oracle);
    fixtures::check_fixture(&path).unwrap();
    value.as_object_mut().unwrap().remove("CORE:field");
    value["format_version"] = json!("1.1.0");
    let mut oracle = expected("structural", "evidence-record", "warn");
    oracle["warnings"] =
        json!([{"field_name_verbatim":"format_version", "description_contains":"1.1.0"}]);
    fixtures::check_fixture(&tree.fixture("case", &bytes(&value), oracle)).unwrap();
    value["format_version"] = json!("1.0.0");
    value["$schema"] = json!("https://example.com/unknown-schema");
    let mut oracle = expected("structural", "evidence-record", "fail");
    oracle["errors"] = json!([{"category":"unresolvable-reference", "field_path":"$schema", "description_contains":"https://example.com/unknown-schema"}]);
    fixtures::check_fixture(&tree.fixture("case", &bytes(&value), oracle)).unwrap();
}

#[test]
fn manifest_dispatch_compares_both_local_error_channels_and_real_semantic_results() {
    let tree = Tree::new();
    let source = include_str!("manifest_validation.rs");
    let literal = source
        .split("const MANIFEST: &str = r#\"")
        .nth(1)
        .unwrap()
        .split("\"#;")
        .next()
        .unwrap();
    fixtures::check_fixture(&tree.fixture(
        "manifest",
        literal.as_bytes(),
        expected("structural", "manifest", "pass"),
    ))
    .unwrap();
    let mut bad: toml::Value = toml::from_str(literal).unwrap();
    bad["pack"]["id"] = "invalid".into();
    let encoded = toml::to_string(&bad).unwrap();
    let mut oracle = expected("structural", "manifest", "fail");
    oracle["errors"] = json!([{"category":"semantic", "field_path":"pack.id"}]);
    fixtures::check_fixture(&tree.fixture("manifest", encoded.as_bytes(), oracle)).unwrap();
    assert!(
        fixtures::check_fixture(&tree.fixture(
            "manifest",
            encoded.as_bytes(),
            expected("structural", "manifest", "fail")
        ))
        .is_err()
    );
    let mut oracle = expected("structural", "manifest", "fail");
    oracle["errors"] = json!([{"category":"unparseable"}]);
    fixtures::check_fixture(&tree.fixture("manifest", b"not toml", oracle)).unwrap();
    let mut oracle = expected("semantic", "manifest", "fail");
    oracle["errors"] =
        json!([{"category":"unresolvable-reference", "field_path":"contracts.upload_object.id"}]);
    fixtures::check_fixture(&tree.fixture("manifest", literal.as_bytes(), oracle)).unwrap();
    let mut unsupported: toml::Value = toml::from_str(literal).unwrap();
    unsupported["operations"][0]["behavioral_fidelity"] = "unsupported".into();
    unsupported["contracts"] = toml::Value::Table(toml::map::Map::new());
    fixtures::check_fixture(&tree.fixture(
        "manifest",
        toml::to_string(&unsupported).unwrap().as_bytes(),
        expected("semantic", "manifest", "pass"),
    ))
    .unwrap();
}

#[test]
fn wrong_oracles_missing_extra_diagnostics_and_invalid_unions_fail_with_context() {
    let tree = Tree::new();
    let mut bad = evidence();
    bad["$schema"] = json!("https://example.com/unknown-schema");
    let good_error = json!({"category":"unresolvable-reference", "field_path":"$schema", "description_contains":"unknown-schema"});
    for errors in [
        json!([]),
        json!([good_error.clone(), good_error.clone()]),
        json!([{"category":"structural"}]),
        json!([{"category":"unresolvable-reference", "field_path":null}]),
        json!([{"category":"unresolvable-reference", "field_path":"wrong"}]),
        json!([{"category":"unresolvable-reference", "description_contains":"missing-text"}]),
        json!([{"category":"unresolvable-reference", "typo":true}]),
    ] {
        let mut oracle = expected("structural", "evidence-record", "fail");
        oracle["errors"] = errors;
        let path = tree.fixture("negative/case", &bytes(&bad), oracle);
        let error = fixtures::check_fixture(&path).unwrap_err();
        assert!(error.contains(path.to_str().unwrap()), "{error}");
    }
    for mut oracle in [
        expected("structural", "evidence-record", "pass"),
        expected("behavioral", "evidence-record", "pass"),
        expected("semantic", "evidence-record", "blocked"),
        expected("unknown", "evidence-record", "pass"),
        expected("structural", "unknown", "pass"),
    ] {
        oracle["typo"] = json!(true);
        assert!(
            fixtures::check_fixture(&tree.fixture("case", &bytes(&evidence()), oracle)).is_err()
        );
    }
    for oracle in [
        expected("behavioral", "evidence-record", "pass"),
        expected("semantic", "evidence-record", "blocked"),
        expected("unknown", "evidence-record", "pass"),
        expected("structural", "unknown", "pass"),
        json!({"phase":"structural"}),
        json!({"document_kind":"evidence-record", "outcome":"pass"}),
    ] {
        assert!(
            fixtures::check_fixture(&tree.fixture("case", &bytes(&evidence()), oracle)).is_err()
        );
    }
    let path = tree.fixture(
        "deliberate-mismatch",
        &bytes(&bad),
        expected("structural", "evidence-record", "pass"),
    );
    let error = fixtures::check_fixture(&path).unwrap_err();
    // It also says why the document failed.
    for part in ["outcome", "pass", "fail", "unknown-schema"] {
        assert!(error.contains(part), "{error}");
    }
}

#[test]
fn semantic_and_completeness_phases_use_explicit_synthetic_scoped_store_bytes() {
    use sha2::{Digest, Sha256};
    let tree = Tree::new();
    let mut contract = documents::minimal_documents()[0].1.clone();
    let record = evidence();
    let id = record["id"].as_str().unwrap();
    contract["obligations"][0]
        .as_object_mut()
        .unwrap()
        .remove("unresolved_assumption");
    contract["obligations"][0]["evidence_refs"] = json!([id]);
    let raw = bytes(&record);
    let digest: String = Sha256::digest(&raw)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    let stored = json!({"lookup_id":id, "lookup_version":"1.0.0", "reference":{"id":id,"format_version":"1.0.0"}, "content_hash":{"algorithm":"sha-256", "value":digest}, "bytes":raw});
    let mut oracle = expected("semantic", "behavioral-contract", "pass");
    oracle["store"] = json!([stored.clone()]);
    fixtures::check_fixture(&tree.fixture("case", &bytes(&contract), oracle)).unwrap();
    let mut oracle = expected("behavioral", "behavioral-contract", "evidence-complete");
    oracle["candidate_id"] = json!("candidate");
    oracle["store"] = json!([stored.clone()]);
    fixtures::check_fixture(&tree.fixture("case", &bytes(&contract), oracle)).unwrap();
    for (entries, outage) in [
        (json!([]), false),
        (json!([stored.clone(), stored]), false),
        (json!([]), true),
    ] {
        let mut oracle = expected("behavioral", "behavioral-contract", "blocked");
        oracle["candidate_id"] = json!("candidate");
        oracle["store"] = entries;
        oracle["store_error"] = json!(outage);
        oracle["blockers"] = json!([{"obligation_id":"o1", "assumption_text_contains":"Evidence"}]);
        fixtures::check_fixture(&tree.fixture("case", &bytes(&contract), oracle)).unwrap();
    }
    contract["obligations"] = json!([]);
    let mut oracle = expected("behavioral", "behavioral-contract", "deferred");
    oracle["candidate_id"] = json!("candidate");
    fixtures::check_fixture(&tree.fixture("case", &bytes(&contract), oracle)).unwrap();
}

#[test]
fn artifact_hash_uses_boolean_only_and_roundtrip_checks_actual_encoded_values() {
    let tree = Tree::new();
    let mut verification = documents::minimal_documents()[2].1.clone();
    verification["candidate"]["content_hash"]["value"] =
        json!("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    for (candidate, matches) in [(b"abc".as_slice(), true), (b"tampered".as_slice(), false)] {
        let oracle = json!({"phase":"artifact-hash", "document_kind":"verification-result", "candidate_bytes":candidate, "expected_match":matches});
        fixtures::check_fixture(&tree.fixture("case", &bytes(&verification), oracle.clone()))
            .unwrap();
        let mut wrong = oracle.clone();
        wrong["expected_match"] = json!(!matches);
        assert!(
            fixtures::check_fixture(&tree.fixture("case", &bytes(&verification), wrong)).is_err()
        );
        let mut wrong = oracle;
        wrong["outcome"] = json!("pass");
        assert!(
            fixtures::check_fixture(&tree.fixture("case", &bytes(&verification), wrong)).is_err()
        );
    }
    let mut raw = serde_json::to_string(&evidence()).unwrap();
    raw.pop();
    raw.push_str(r#", "acme:meta":{ "n":1e+04, "u":"\u0061", "order":[ 2, 1 ] }}"#);
    let mut oracle = expected("structural", "evidence-record", "pass");
    oracle["round_trip"] = json!(true);
    fixtures::check_fixture(&tree.fixture("case", raw.as_bytes(), oracle)).unwrap();
}

#[test]
fn roundtrip_rejects_core_verification_rewrites_even_when_structure_is_unchanged() {
    use clouddialect_contracts::*;
    let validator = Validator::new(CatalogSnapshot::embedded().unwrap());
    let mut record: VerificationResult = serde_json::from_str(include_str!(
        "../fixtures/round-trip/extension-field-preservation/verification-result/input.json"
    ))
    .unwrap();
    record.tests[0].outcome = TestOutcome::Fail;
    record.tests[0].failure_description = Some(FailureDescription {
        detail: "Synthetic failing test must not become accepted".to_owned(),
    });
    let input = serde_json::to_vec(&record).unwrap();
    fixtures::check_round_trip(DocumentKind::VerificationResult, &input, &input, &validator)
        .unwrap();
    for field in ["tests", "binding", "candidate"] {
        let mut changed = record.clone();
        match field {
            "tests" => {
                changed.tests[0].outcome = TestOutcome::Pass;
                changed.tests[0].failure_description = None;
            }
            "binding" => changed.binding.run_id = "different-synthetic-run".to_owned(),
            "candidate" => changed.candidate.identity = "different-synthetic-candidate".to_owned(),
            _ => unreachable!(),
        }
        let encoded = serde_json::to_vec(&changed).unwrap();
        let before = validator.validate_structural(DocumentKind::VerificationResult, &input);
        let after = validator.validate_structural(DocumentKind::VerificationResult, &encoded);
        assert_eq!(before.outcome, StructuralOutcome::Pass);
        assert_eq!(before, after, "{field}");
        let error = fixtures::check_round_trip(
            DocumentKind::VerificationResult,
            &input,
            &encoded,
            &validator,
        )
        .expect_err("structural equality must not hide a core verification rewrite");
        assert!(error.contains("core verification"), "{field}: {error}");
    }
}

#[test]
fn roundtrip_still_rejects_lexical_extension_changes_and_structural_changes() {
    use clouddialect_contracts::*;
    let validator = Validator::new(CatalogSnapshot::embedded().unwrap());
    let input = include_str!(
        "../fixtures/round-trip/extension-field-preservation/verification-result/input.json"
    );
    let changed = input.replace("1e+04", "1E+04");
    assert_eq!(
        serde_json::from_str::<Value>(input).unwrap(),
        serde_json::from_str::<Value>(&changed).unwrap()
    );
    let error = fixtures::check_round_trip(
        DocumentKind::VerificationResult,
        input.as_bytes(),
        changed.as_bytes(),
        &validator,
    )
    .unwrap_err();
    assert!(error.contains("extension value bytes"), "{error}");
    let changed = input.replace(
        "\"format_version\": \"1.0.0\"",
        "\"format_version\": \"99.0.0\"",
    );
    let error = fixtures::check_round_trip(
        DocumentKind::VerificationResult,
        input.as_bytes(),
        changed.as_bytes(),
        &validator,
    )
    .unwrap_err();
    assert!(error.contains("structural result"), "{error}");
}

fn write_catalog(root: &Path, files: &BTreeMap<String, Vec<u8>>) {
    for (name, bytes) in files {
        let path = root.join(name);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, bytes).unwrap();
    }
}

fn hostile_fixture(tree: &Tree) -> PathBuf {
    let mut oracle = expected("structural", "evidence-record", "pass");
    oracle["hostile_catalog_environment"] = json!(true);
    tree.fixture("case", &bytes(&evidence()), oracle)
}

fn child(mode: &str, fixture: &Path) -> Command {
    let mut command = Command::new(std::env::current_exe().unwrap());
    command
        .args(["--exact", "fixture_worker", "--nocapture"])
        .env("CD_CONFORMANCE_WORKER_MODE", mode)
        .env("CD_CONFORMANCE_WORKER_PATH", fixture);
    command
}

#[test]
fn bounded_child_reports_mismatches_and_kills_and_reaps_a_stuck_validator() {
    assert_eq!(fixtures::FIXTURE_TIMEOUT, Duration::from_secs(5));
    let tree = Tree::new();
    let path = tree.fixture(
        "case",
        &bytes(&evidence()),
        expected("structural", "evidence-record", "pass"),
    );
    fixtures::run_bounded(
        child("fixture", &path),
        Instant::now(),
        fixtures::FIXTURE_TIMEOUT,
    )
    .unwrap();
    let mut value = evidence();
    value["classification"] = json!("bad");
    tree.fixture(
        "case",
        &bytes(&value),
        expected("structural", "evidence-record", "pass"),
    );
    assert!(
        fixtures::run_bounded(
            child("fixture", &path),
            Instant::now(),
            fixtures::FIXTURE_TIMEOUT
        )
        .unwrap_err()
        .contains("outcome")
    );
    let pid_path = tree.0.join("child.pid");
    let started = Instant::now();
    let error = fixtures::run_bounded(child("sleep", &pid_path), started, Duration::from_secs(1))
        .unwrap_err();
    assert!(error.contains("timed out"), "{error}");
    assert!(started.elapsed() < Duration::from_secs(4));
    let pid = fs::read_to_string(pid_path).unwrap();
    #[cfg(target_os = "linux")]
    assert!(
        !Path::new("/proc").join(pid.trim()).exists(),
        "child not reaped"
    );
    #[cfg(not(target_os = "linux"))]
    assert!(!pid.trim().is_empty());
}

#[test]
fn hostile_catalog_environment_must_be_observed_effective_and_ignored() {
    let tree = Tree::new();
    let path = hostile_fixture(&tree);
    let run = |command| fixtures::run_bounded(command, Instant::now(), fixtures::FIXTURE_TIMEOUT);
    let started = RefCell::new(Vec::new());
    let run_fixture = |path: &Path| {
        fixtures::run_fixture(path, fixtures::FIXTURE_TIMEOUT, |mode, path| {
            started
                .borrow_mut()
                .push((mode.to_owned(), path.to_owned()));
            child(mode, path)
        })
    };

    run_fixture(&path).unwrap();
    let mut children = started.take();
    children.sort();
    assert_eq!(children.len(), 2);
    assert_eq!(children[1], ("fixture".to_owned(), path.clone()));
    let (mode, decoy) = &children[0];
    assert!(mode == "decoy" && !decoy.exists());

    // Each variable must name a catalog that would change the verdict, and the real one would not.
    let hostile = tree.0.join("decoy");
    fixtures::write_decoy_catalog(&hostile).unwrap();
    let with = |variable: &str, value: Option<PathBuf>| {
        let mut command = child("fixture", &path);
        command.envs(fixtures::CATALOG_VARIABLES.map(|name| (name, &hostile)));
        match value {
            Some(value) => command.env(variable, value),
            None => command.env_remove(variable),
        };
        run(command)
    };
    for variable in fixtures::CATALOG_VARIABLES {
        with(variable, Some(hostile.clone())).unwrap();
        for (value, problem) in [
            (None, "not observed"),
            (Some(fixtures::repository_catalog()), "vacuous"),
        ] {
            let error = with(variable, value).unwrap_err();
            assert!(
                error.contains(problem) && error.contains(variable),
                "{error}"
            );
        }
    }

    // The setup writes into no directory that is there already.
    let own = Tree::new();
    let error = fixtures::write_decoy_catalog(&own.0).unwrap_err();
    assert!(error.contains(own.0.to_str().unwrap()), "{error}");
    assert_eq!(fs::read_dir(&own.0).unwrap().count(), 0);

    fixtures::check_static_accessor(schema::get_embedded_schema).unwrap();
    for wrong in [None, Some(b"{}".as_slice())] {
        let error = fixtures::check_static_accessor(|_| wrong).unwrap_err();
        assert!(error.contains("static accessor"));
    }
    let error = fixtures::rejecting_schema("schemas/.DS_Store", b"\0").unwrap_err();
    assert!(error.contains("schemas/.DS_Store"));

    let mut oracle = expected("structural", "evidence-record", "fail");
    oracle["hostile_catalog_environment"] = json!(true);
    let failing = tree.fixture("failing", &bytes(&evidence()), oracle);
    assert!(
        fixtures::check_fixture(&failing)
            .unwrap_err()
            .contains("requires an accepted structural JSON fixture")
    );
    let ordinary = tree.fixture(
        "ordinary",
        &bytes(&evidence()),
        expected("structural", "evidence-record", "pass"),
    );
    run_fixture(&ordinary).unwrap();
    assert_eq!(started.take(), [("fixture".to_owned(), ordinary)]);
}

#[test]
fn one_wrong_fixture_fails_the_whole_run() {
    let tree = Tree::new();
    let fixture = |name: &str, outcome: &str| {
        let oracle = expected("structural", "evidence-record", outcome);
        tree.fixture(name, &bytes(&evidence()), oracle)
    };
    let root = tree.0.to_str().unwrap();
    let run = |arguments: &[&str]| {
        runner::run(
            &arguments.iter().map(|&a| a.to_owned()).collect::<Vec<_>>(),
            child,
        )
    };
    fixture("a/right", "pass");
    fixture("c/right", "pass");
    run(&["--fixture-root", root]).unwrap();
    fixture("b/wrong", "fail");
    // In two steps, because Windows would keep a "/" as it is.
    let wrong = tree.0.join("b").join("wrong");
    let error = run(&["--fixture-root", root]).unwrap_err();
    assert!(error.contains(wrong.to_str().unwrap()), "{error}");
    assert!(error.contains("outcome"), "{error}");
    run(&["a", "--fixture-root", root]).unwrap();
    assert!(run(&["b", "--fixture-root", root]).is_err());
}

/// The parent reads the oracle, and nothing could stop it there. For the input, a time limit
/// alone would let a child fill the memory.
#[test]
fn an_oversized_file_is_refused_and_an_oracle_before_anything_starts() {
    let tree = Tree::new();
    let path = tree.fixture(
        "case",
        &bytes(&evidence()),
        expected("structural", "evidence-record", "pass"),
    );
    for (name, may_start) in [("input.json", true), ("expected.json", false)] {
        let file = path.join(name);
        let mut text = fs::read(&file).unwrap();
        text.resize(1 << 20, b' ');
        fs::write(&file, &text).unwrap();
        fixtures::run_fixture(&path, fixtures::FIXTURE_TIMEOUT, child).unwrap();
        fs::write(&file, [text.as_slice(), b" "].concat()).unwrap();
        let error = fixtures::run_fixture(&path, fixtures::FIXTURE_TIMEOUT, |mode, path| {
            assert!(may_start, "nothing may start");
            child(mode, path)
        })
        .unwrap_err();
        assert!(error.contains(name), "{error}");
        fs::write(&file, text).unwrap();
    }
}

/// The parent could not stop work of its own, so the setup runs in a child too.
#[test]
fn the_time_limit_covers_a_stuck_setup_and_nothing_of_it_stays_behind() {
    let tree = Tree::new();
    let decoy = RefCell::new(PathBuf::new());
    let began = Instant::now();
    let error = fixtures::run_fixture(
        &hostile_fixture(&tree),
        Duration::from_secs(1),
        |mode, path| {
            if mode == "decoy" {
                decoy.replace(path.to_owned());
                return child("stuck-decoy", path);
            }
            child(mode, path)
        },
    )
    .unwrap_err();
    assert!(error.contains("timed out after 1s"), "{error}");
    assert!(began.elapsed() < Duration::from_secs(4));
    let decoy = decoy.take();
    assert!(decoy.is_absolute() && !decoy.exists());
}

#[test]
fn a_fixtures_setup_and_its_validator_share_one_time_limit() {
    let tree = Tree::new();
    let pid_path = tree.0.join("child.pid");
    let began = Instant::now();
    let error = fixtures::run_fixture(
        &hostile_fixture(&tree),
        Duration::from_secs(2),
        |mode, path| match mode {
            "decoy" => child("slow-decoy", path),
            _ => child("sleep", &pid_path),
        },
    )
    .unwrap_err();
    assert!(error.contains("timed out after 2s"), "{error}");
    assert!(pid_path.exists(), "the validator must have started");
    // Two limits of their own would take 3.5 seconds.
    assert!(began.elapsed() < Duration::from_secs(3));
}

#[test]
fn catalog_names_have_the_same_separator_on_every_platform() {
    let root = Path::new("catalog");
    let file = root.join("schemas").join("evidence-record").join("1.0");
    assert_eq!(
        fixtures::portable_name(root, &file).unwrap(),
        "schemas/evidence-record/1.0"
    );
    assert!(fixtures::portable_name(Path::new("other"), &file).is_err());
    #[cfg(unix)]
    {
        use std::{ffi::OsStr, os::unix::ffi::OsStrExt};
        let unreadable = root.join(OsStr::from_bytes(b"\xff"));
        let error = fixtures::portable_name(root, &unreadable).unwrap_err();
        assert!(error.contains("UTF-8"), "{error}");
    }
}

/// A copied checkout can reuse a test that was built for the first one.
#[test]
fn a_reused_build_is_compared_with_the_catalog_of_the_checkout_that_runs_it() {
    let tree = Tree::new();
    let path = hostile_fixture(&tree);
    let copy = Tree::new();
    let package = copy.0.join("crates/contracts");
    fs::create_dir_all(&package).unwrap();
    let mut files = fixtures::catalog_files(&fixtures::repository_catalog()).unwrap();
    for (addition, stale) in [(b"".as_slice(), false), (b"\n".as_slice(), true)] {
        files
            .get_mut("index.json")
            .unwrap()
            .extend_from_slice(addition);
        write_catalog(&copy.0.join("catalog"), &files);
        let result = fixtures::run_fixture(&path, fixtures::FIXTURE_TIMEOUT, |mode, path| {
            let mut command = child(mode, path);
            command.env("CARGO_MANIFEST_DIR", &package);
            command
        });
        assert_eq!(result.is_err(), stale, "{result:?}");
        assert!(result.err().is_none_or(|error| error.contains("rebuild")));
    }
}

#[test]
fn fixture_worker() {
    match std::env::var("CD_CONFORMANCE_WORKER_MODE").ok().as_deref() {
        Some("sleep") => {
            fs::write(
                std::env::var_os("CD_CONFORMANCE_WORKER_PATH").unwrap(),
                std::process::id().to_string(),
            )
            .unwrap();
            std::thread::sleep(Duration::from_secs(60));
        }
        Some("stuck-decoy") => {
            fs::create_dir(std::env::var_os("CD_CONFORMANCE_WORKER_PATH").unwrap()).unwrap();
            std::thread::sleep(Duration::from_secs(60));
        }
        Some("slow-decoy") => std::thread::sleep(Duration::from_millis(1500)),
        Some("decoy") => {
            let path = PathBuf::from(std::env::var_os("CD_CONFORMANCE_WORKER_PATH").unwrap());
            fixtures::write_decoy_catalog(&path).unwrap();
        }
        Some("fixture") => {
            let path = PathBuf::from(std::env::var_os("CD_CONFORMANCE_WORKER_PATH").unwrap());
            if let Err(error) = fixtures::check_fixture(&path) {
                eprintln!("{error}");
                std::process::exit(1);
            }
        }
        None => {}
        Some(other) => panic!("unsupported control worker mode {other:?}"),
    }
}
