# UD-2: one request, one answer

Status: **OPEN**. The owner [decided](README.md) on 2026-12-28; the cases passed in the [prototype](../qualification/ipc-cases.md#report) and, for IPC-20, in [two runs](../qualification/isolation-plan.md#runs). Both reports wait for the owner. TASK-002.
REQ-001, REQ-003, REQ-006, REQ-010; DES-001, DES-006, DES-010.

The core and a container exchange exactly two messages, in a strict subset of
[JSON-RPC 2.0](https://www.jsonrpc.org/specification). There is no handshake, no callback, no
progress message and no cancel message.

## Procedure

1. The core starts the container ([UD-1](UD-1-isolation.md)), writes one request to stdin and closes
   stdin. The `method` says whether the container works (`worker.execute`) or verifies
   (`worker.verify`). Files come only through the mounts.
2. At the same time it reads stdout and stderr. Doing these one after the other can deadlock, because
   a full pipe blocks the writer.
3. The answer is everything on stdout until end of file. That is the whole framing: no length, no
   line rule. A second message is trailing data and makes the answer invalid.
4. Bytes of stderr are counted and thrown away. Logs belong there; nobody stores or shows them.
5. When the program ends, breaks a rule, reaches a limit or is cancelled, the core stops the whole
   container. Only after confirmed cleanup, with exit status 0 and before any earlier stop order,
   does it look at the answer. A cancellation during the cleanup counts too.
6. The core checks the answer in this order: size, UTF-8, strict JSON, **`protocol`**, `id`, the rest.
   Any failure is `[PROTOCOL_VIOLATION]`, and nothing of the answer is used.

## Rules

- **Version (REQ-001.4).** The core starts an image only if the operator's entry for its digest names
  a supported protocol version. The answer is the worker's first message, and its version is checked
  before anything else in it counts. The version stands in `params`, `result` and `error.data`,
  because JSON-RPC has no place for it at the top.
- **Identity.** `id` is a new UUID per container. The core has stored it with tenant, project, run,
  attempt and purpose (work or verify). The right to answer comes from the pipe of that container,
  not from the `id`; the echo only finds mix-ups and old messages.
- **Strictness.** Objects only, no unknown and no duplicate member, also not in nested objects, no
  batch, no notification, no `null` or numeric `id`. JSON-RPC demands a `null` id if the request
  can't be read; the core rejects that too, so this is a subset and not full JSON-RPC.
- **Output.** `result.output` holds the candidate or the observations, as base64. No file leaves the
  container in another way. Everything that worker and verifier print shares one output limit, so a
  candidate has to be smaller than about 780 KB. If too little is left for the verifier, the run ends
  as `[BUDGET_EXHAUSTED]`.
- **Meaning.** `result` says that the worker finished, not that its work is right. Every `error` is a
  failed attempt. `error.message` is never stored or shown.

## Limits

| What | Limit |
|---|---|
| Answer and stderr together | The output limit in [UD-5](UD-5-budgets.md) |
| Nesting | 3 objects; the schema has no arrays and nothing deeper |
| `operation` | 128 characters |
| `error.message` | 64 characters |
| Time | The wall clock in UD-5; there is no other timeout |

128 and 64 are proposed here. They only bound parsing and are part of what the owner accepts when this
gate closes. The request needs no limit of its own: with 128 characters it stays below 2 KiB.

## Messages

`operation` is the ID of an operation in the admitted manifest. Error codes: four of the five of
JSON-RPC, and 1 for "operation failed". The fifth, -32700, would need a `null` id; a worker that can't
read the request ends with a status other than 0. What the core refuses by itself never crosses the pipe.

<!-- offline-proposal: ipc-schema -->
```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:clouddialect:offline-proposal:worker-ipc:1",
  "oneOf": [
    {"$ref": "#/$defs/request"},
    {"$ref": "#/$defs/success"},
    {"$ref": "#/$defs/failure"}
  ],
  "$defs": {
    "id": {"type": "string", "maxLength": 36, "pattern": "^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$"},
    "protocol": {"const": "clouddialect-worker/1"},
    "request": {
      "type": "object",
      "additionalProperties": false,
      "required": ["jsonrpc", "id", "method", "params"],
      "properties": {
        "jsonrpc": {"const": "2.0"},
        "id": {"$ref": "#/$defs/id"},
        "method": {"enum": ["worker.execute", "worker.verify"]},
        "params": {
          "type": "object",
          "additionalProperties": false,
          "required": ["protocol", "operation"],
          "properties": {
            "protocol": {"$ref": "#/$defs/protocol"},
            "operation": {"type": "string", "minLength": 1, "maxLength": 128}
          }
        }
      }
    },
    "success": {
      "type": "object",
      "additionalProperties": false,
      "required": ["jsonrpc", "id", "result"],
      "properties": {
        "jsonrpc": {"const": "2.0"},
        "id": {"$ref": "#/$defs/id"},
        "result": {
          "type": "object",
          "additionalProperties": false,
          "required": ["protocol", "output"],
          "properties": {
            "protocol": {"$ref": "#/$defs/protocol"},
            "output": {
              "type": "string",
              "maxLength": 1048576,
              "pattern": "^([A-Za-z0-9+/]{4})*([A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$"
            }
          }
        }
      }
    },
    "failure": {
      "type": "object",
      "additionalProperties": false,
      "required": ["jsonrpc", "id", "error"],
      "properties": {
        "jsonrpc": {"const": "2.0"},
        "id": {"$ref": "#/$defs/id"},
        "error": {
          "type": "object",
          "additionalProperties": false,
          "required": ["code", "message", "data"],
          "properties": {
            "code": {"enum": [-32600, -32601, -32602, -32603, 1]},
            "message": {"type": "string", "maxLength": 64},
            "data": {
              "type": "object",
              "additionalProperties": false,
              "required": ["protocol"],
              "properties": {"protocol": {"$ref": "#/$defs/protocol"}}
            }
          }
        }
      }
    }
  }
}
```

The schema can't see duplicate members, broken UTF-8, trailing data, half a surrogate pair, `1.0` in
place of `1`, or whether the version is checked first. The cases of the second table in [ipc-cases.md](../qualification/ipc-cases.md) cover those.

For the later Rust code: a derived serde struct also accepts an array in place of an object, and
`serde_json::Value` keeps the last of two duplicate members. Both need the kind of strict reader that
the contracts crate has in `src/documents/raw_objects.rs`.

## Closure

The gate closes when a throwaway prototype has passed all [cases](../qualification/ipc-cases.md), IPC-20
through Docker with gVisor included, and the owner has accepted the report and the limits above. The
Rust code has to pass them again.

Superseded: the [draft](https://github.com/VincentChuWaiChow/CloudDialect/blob/460f317735aadec4dad9e5922ba094c0b6c20ce2/.kiro/specs/execution-isolation/decisions/UD-2-ipc.md)
with a handshake, tool calls and a cancel message.
