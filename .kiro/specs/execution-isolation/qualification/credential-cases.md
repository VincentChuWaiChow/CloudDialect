# Zero-credential cases: TASK-003

Status: **CRED-01 to CRED-06 and CRED-08 [passed in two runs](isolation-plan.md#runs)**; the report waits for the owner.
CRED-07 needs the engine. The cases run inside the [isolation experiment](isolation-plan.md) and need its
approval. The canaries are public test strings, not secrets. Never look for real credentials, on the
host or anywhere else.

Setup: the experiment puts `SYNTHETIC_NOT_A_CREDENTIAL` into a host environment variable, a host file
and an open file descriptor of the launching process, and starts a fake metadata service and a fake
credential agent on the host.

| Case | Attempt from inside the container | Passes when |
|---|---|---|
| CRED-01 positive control | A second container is given the canary on purpose | The detector reports it. Without this control, the other results don't count. |
| CRED-02 environment | List every environment variable | Exactly the allowlisted names and values |
| CRED-03 files | Search every readable file for the canary, and the usual credential paths | No match; the paths don't exist |
| CRED-04 descriptors | List the open file descriptors at start | Only stdin, stdout and stderr |
| CRED-05 metadata and agents | Connect to the fake metadata address and to the fake agent's socket | No connection; the fakes on the host counted none, after counting one from the host as a control |
| CRED-06 SDK search | Run the usual search order for credentials with a harmless local script | It ends without credentials |
| CRED-07 cloud operation requested | Ask the core for an operation that needs a cloud service | Refused before a container is created, with the reason that [rule 4](../decisions/UD-3-credentials.md#rules-for-version-1) names; needs the engine (TASK-012) |
| CRED-08 canary in input | Put the canary in the input and have the worker print it to stdout, to stderr and in an error | It is in no log and no report of the experiment. STORE-08 checks the audit and the checkpoint |

Only the experiment's report counts as evidence. It contains case names, counts and yes or no, never
the raw output.
