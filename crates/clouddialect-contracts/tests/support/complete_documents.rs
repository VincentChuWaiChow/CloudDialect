use serde_json::{Value, json};

/// Documents that use every declared field, each with the damage its schema tolerates by design.
pub fn complete_documents() -> Vec<(&'static str, Value, &'static str)> {
    let id = "550e8400-e29b-41d4-a716-446655440000";
    let hash = json!({"algorithm":"sha-256","value":"a".repeat(64)});
    let artifact = json!({"identity":"artifact","content_hash":hash});
    let versioned = json!({"id":"tool","version":"1.0.0","content_hash":hash});
    let assumption = json!({"assumption_id":"a1","description":"unknown","reason":"not observed"});
    let dimension = |behavior| json!({"behavior":behavior,"assumption_id":"a1","description":"unknown","reason":"not observed"});
    vec![
        (
            "behavioral-contract",
            json!({
                "$schema":"https://schemas.clouddialect.io/behavioral-contract/1.0.0/schema.json",
                "id":id,"format_version":"1.0.0","required_extensions":["acme"],
                "operation_identity":{"call_site":"pkg.upload","wrapper_chain":["pkg.wrapper"]},
                "inputs":{},"outputs":{},
                "side_effects":[{"description":"writes","evidence_ref":"e1"}],
                "resource_dependencies":[{"identity":"store","permissions":["write"],"configuration":{},
                    "known_behavior":{"ordering":"per key","consistency":"strong"},
                    "unresolved_assumptions":[dimension("retry"),dimension("failure")]},
                    {"identity":"cache","permissions":["read"],"configuration":{},
                    "known_behavior":{"ordering":"none","consistency":"none","retry":"none","failure":"none"}}],
                "obligations":[
                    {"obligation_id":"o1","behavioral_fidelity":"unknown","evidence_refs":["e1"]},
                    {"obligation_id":"o2","behavioral_fidelity":"unknown","unresolved_assumption":assumption}],
                "behavioral_notes":[{"note_type":"etag","description":"checksum","evidence_ref":"e1"}]
            }),
            "absent /$schema /required_extensions /operation_identity/wrapper_chain
                /side_effects/0/evidence_ref /behavioral_notes
             empty /required_extensions /operation_identity/call_site
                /operation_identity/wrapper_chain/0
                /side_effects /side_effects/0/description /side_effects/0/evidence_ref
                /resource_dependencies /resource_dependencies/0/identity
                /resource_dependencies/0/permissions /resource_dependencies/0/permissions/0
                /resource_dependencies/1/identity
                /resource_dependencies/1/permissions /resource_dependencies/1/permissions/0
                /obligations /obligations/0/obligation_id /obligations/0/evidence_refs/0
                /obligations/1/obligation_id /obligations/1/unresolved_assumption/assumption_id
                /obligations/1/unresolved_assumption/description
                /obligations/1/unresolved_assumption/reason
                /behavioral_notes /behavioral_notes/0/note_type
                /behavioral_notes/0/description /behavioral_notes/0/evidence_ref
             repeat /operation_identity/wrapper_chain /side_effects /resource_dependencies
                /resource_dependencies/0/permissions /resource_dependencies/1/permissions
                /resource_dependencies/0/unresolved_assumptions
                /obligations /obligations/0/evidence_refs /behavioral_notes
             extra /operation_identity /inputs /outputs /side_effects/0 /resource_dependencies/0
                /resource_dependencies/0/configuration /resource_dependencies/0/known_behavior
                /resource_dependencies/1
                /resource_dependencies/1/configuration /resource_dependencies/1/known_behavior
                /resource_dependencies/0/unresolved_assumptions/0
                /resource_dependencies/0/unresolved_assumptions/1
                /obligations/0 /obligations/1 /obligations/1/unresolved_assumption
                /behavioral_notes/0",
        ),
        (
            "evidence-record",
            json!({
                "$schema":"https://schemas.clouddialect.io/evidence-record/1.0.0/schema.json",
                "id":id,"format_version":"1.0.0","required_extensions":["acme"],
                "claim":"ordering","classification":"observed",
                "provenance":{"source_artifact_identity":"source","analysis_tool_identity":"tool"},
                "unresolved_assumptions":[assumption]
            }),
            "absent /$schema /required_extensions /unresolved_assumptions
             empty /required_extensions /claim /provenance/source_artifact_identity
                /provenance/analysis_tool_identity /unresolved_assumptions
                /unresolved_assumptions/0/assumption_id /unresolved_assumptions/0/description
                /unresolved_assumptions/0/reason
             repeat /unresolved_assumptions
             extra /provenance /unresolved_assumptions/0",
        ),
        (
            "evidence-record",
            json!({
                "id":id,"format_version":"1.0.0",
                "claim":"ordering","classification":"inferred","reasoning_chain":["step"]
            }),
            "empty /claim /reasoning_chain/0
             repeat /reasoning_chain",
        ),
        (
            "evidence-record",
            json!({
                "id":id,"format_version":"1.0.0",
                "claim":"ordering","classification":"unknown","unresolved_assumptions":[assumption]
            }),
            "empty /claim /unresolved_assumptions/0/assumption_id
                /unresolved_assumptions/0/description /unresolved_assumptions/0/reason
             repeat /unresolved_assumptions
             extra /unresolved_assumptions/0",
        ),
        (
            "verification-result",
            json!({
                "$schema":"https://schemas.clouddialect.io/verification-result/1.0.0/schema.json",
                "id":id,"format_version":"1.0.0","required_extensions":["acme"],
                "candidate":artifact,"pack":versioned,"toolchain":versioned,"configuration":artifact,
                "binding":{"tenant_id":"tenant","project_id":"project","run_id":"run",
                    "attempt_id":"attempt","input":artifact,"dependencies":artifact,
                    "suite":artifact,"oracle":artifact,"policy":artifact,"obligation_ids":["o1"]},
                "tests":[
                    {"test_id":"t1","obligation_ids":["o1"],"outcome":"pass","origin_identity":"claim"},
                    {"test_id":"t2","obligation_ids":["o1"],"outcome":"fail","origin_identity":"claim",
                        "failure_description":{"detail":"mismatch"}}],
                "acceptance":{"approver_identities":["owner"],"timestamp":"2026-10-22T00:00:00Z",
                    "verification_result":{"id":id,"format_version":"1.0.0"},
                    "approval_evidence":artifact}
            }),
            "absent /$schema /required_extensions /acceptance
             empty /required_extensions
             repeat /tests",
        ),
        (
            "catalog-index",
            json!({
                "$schema":"https://schemas.clouddialect.io/catalog-index/1.0.0/schema.json",
                "format_version":"1.0.0","required_extensions":["acme"],
                "schemas":[{"schema_id":"https://example.test/schema","document_type":"evidence-record",
                    "format_version":"1.0.0","catalog_path":"schemas/x.json",
                    "status":"end-of-life-declared","end_of_life_date":"2027-10-22"}],
                "resolver_resources":[{"schema_id":"https://example.test/meta","catalog_path":"support/x.json"}]
            }),
            "absent /$schema /required_extensions
             empty /required_extensions /resolver_resources /schemas/0/schema_id
                /schemas/0/catalog_path
             repeat /schemas /resolver_resources
             extra / /schemas/0",
        ),
        (
            "extension-registry",
            json!({
                "$schema":"https://schemas.clouddialect.io/extension-registry/1.0.0/schema.json",
                "format_version":"1.0.0","required_extensions":["acme"],
                "extensions":[{"namespace_prefix":"acme","owner":"owner","purpose":"metadata",
                    "registration_date":"2026-10-22"}]
            }),
            "absent /$schema /required_extensions
             empty /required_extensions /extensions /extensions/0/owner /extensions/0/purpose
             repeat /extensions
             extra / /extensions/0",
        ),
    ]
}
/// The JSON pointers of `value` and everything inside it.
pub fn pointers(value: &Value, at: &str) -> Vec<String> {
    let inner: Vec<_> = match value {
        Value::Object(fields) => fields.iter().map(|(k, v)| (k.clone(), v)).collect(),
        Value::Array(items) => (0..).map(|i: usize| i.to_string()).zip(items).collect(),
        _ => vec![],
    };
    let below = inner
        .into_iter()
        .flat_map(|(key, child)| pointers(child, &format!("{at}/{key}")));
    std::iter::once(at.to_owned()).chain(below).collect()
}
