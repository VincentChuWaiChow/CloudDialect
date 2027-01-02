# Owner decisions on BG-01, 2026-12-31

The owner of CloudDialect decided this in the project thread "Settle the contracts readiness gate".
Shortened here. **The decisions in this table close no gate, start no engine, and allow no release and no native run.**

| | Decision | State |
|---|---|---|
| 1 | Fixture 3.2.46 moves from BG-01 to TASK-014, with a named case and named checks. No temporary storage is built to satisfy the gate. | Approved |
| 2 | The network-disabled half of 3.2.41 becomes a named case of the next gVisor experiment. Each native run needs its own approval for the exact revision. | Approved; the run was approved later, see below |
| 3 | Requirement 11.3 of Spec 1 isn't part of BG-01. Task 16 and unit 2.7 stay open, and so does the dependency on BG-02. | Approved |
| 4 | Spec 1 gets repaired before BG-01 closes: bounded diagnostics, one lookup per reference and call. All independent errors are still collected. The limited process of UD-5 stays mandatory. | Approved |
| 4.4 | Looser versions in `Cargo.toml`, as [proposed in December](../spec1-closure-2026-12-22/final-report.md#decisions-for-the-owner). | Rejected |
| 5 | A failed license scan blocks releases, not BG-01. The seven-license policy stays as it is, and task 26 stays open. | Approved |
| 6 | Final approval of BG-01 | Withheld |

On 2027-01-01 the owner also decided that the **number of errors gets no limit**. The validator reports all
of them, and the limits of its process protect the core.
It rests on LIM-08: should that case ever fail, the question has to go back to the owner.

On 2027-01-02 the owner approved **one** [run](https://github.com/VincentChuWaiChow/CloudDialect/actions/runs/53241722633) of all gVisor cases on commit
`26274ad12647746e56fb316ecce710de12218914`, in the project thread "Write the remaining gVisor cases". The
proposed limits, among them 20 s of CPU time, were allowed for that run only. That approval is used up, and it
accepts neither the limits nor the report.

Also on 2027-01-02, the owner decided on rules for manifests (requirements 5.1, 5.2, 5.4 and 5.5). A manifest
fails if an operation id is empty or repeated, if an operation lacks its list of assumptions or limitations,
if a tool has no name, if a field of `pack`, `source` or `target` is empty, or if `catalog_min` is above
`catalog_max`.

That changed the crate, so the owner approved **one** more [run](https://github.com/VincentChuWaiChow/CloudDialect/actions/runs/53255216339) of all gVisor cases on
`43b2b5f1161e94a0cec45488189e62813634fbe0`, with the same proposed limits for that run only. This approval is used up
too, and it accepts neither the limits nor the report.

Later that day, the owner approved the trial limits, 20 s of CPU time included, as the
[limits of version 1](../../../.kiro/specs/execution-isolation/decisions/UD-5-budgets.md#results). The tolerances of
the experiment aren't approved, and the reports aren't accepted.
