# Documentation

Every Markdown document in the repository's `docs/` folder and top level is listed here exactly once. Registration records and historical reports are kept byte for byte; where they disagree with a current guide, the current guide and the generated results win.

## Start here

- [Project README](../README.md): what the study is, headline status, quickstart, citation
- [Architecture and fairness rules](architecture.md)
- [Contributing, including the frozen-code rule](../CONTRIBUTING.md)
- [Changelog](../CHANGELOG.md)
- [Code of conduct](../CODE_OF_CONDUCT.md)
- [Security policy](../SECURITY.md)
- [Authors](../AUTHORS.md) · [Citation metadata](../CITATION.cff)
- [Code licence (MIT)](../LICENSE) · [Data and documentation licence (CC BY 4.0)](../LICENSE-DATA.md)

## Method

- [Direct encoding](methods/direct.md)
- [Validity-filtered direct encoding (`direct_v`)](methods/direct_v.md)
- [Neural cellular automaton (`nca`)](methods/nca.md)
- [Rule-based development (`rule_based`, `rule_based_monotone`)](methods/rule_based.md)
- [Rule language specification](rule-language-spec.md)
- [EvoGym technical reference](evogym_technical_reference.md)
- [Adding an encoder](adding-an-encoder.md)
- [Module ownership](module-ownership.md)

## Experiments and pre-registration

- [Experimental design (E1–E5)](experiments.md)
- [Pre-registration timeline and provenance](preregistration.md)
- [Threats to validity](threats_to_validity.md)
- [Analysis protocol (registered)](analysis-protocol.md)
- [Decisions log (registered)](decisions.md)
- [Final decisions (registered)](final_decisions.md)
- [Paper manifest](paper-manifest.md)
- Extension and Amendment 2: [pre-registration](campaign_prep/ext/PREREGISTRATION_EXT.md) · [extension decisions](campaign_prep/ext/EXT_DECISIONS.md) · [Amendment 2 decisions](campaign_prep/ext/A2_DECISIONS.md) · [Amendment 2 gates report](campaign_prep/ext/A2_GATES_REPORT.md)
- Amendment 3: [3](campaign_prep/a3/AMENDMENT_3.md) · [3.1](campaign_prep/a3/AMENDMENT_3_1.md) · [3.2](campaign_prep/a3/AMENDMENT_3_2.md) · [3.3](campaign_prep/a3/AMENDMENT_3_3.md) · [A3.3a analysis note](campaign_prep/a3/ANALYSIS_NOTE_A3_3a.md)
- Amendment 3 decision records: [grid study (E5)](campaign_prep/a3/A3_GRID_DECISIONS.md) · [a3-lab](campaign_prep/a3/A3_LAB_DECISIONS.md) · [a3-lab-wx](campaign_prep/a3/A3_LAB_WX_DECISIONS.md) · [a3-lab2](campaign_prep/a3/A3_LAB2_DECISIONS.md) · [a3-lab2-post](campaign_prep/a3/A3_LAB2_POST_DECISIONS.md) · [a3-acer](campaign_prep/a3/A3_ACER_DECISIONS.md) · [a3-acer-r2](campaign_prep/a3/A3_ACER_R2_DECISIONS.md) · [a3-msi](campaign_prep/a3/A3_MSI_DECISIONS.md) · [a3-lenovo](campaign_prep/a3/A3_LENOVO_DECISIONS.md)

The machine-readable records sit next to these files (`*_DECISIONS.json`, `a3_registration.json`, `a3_analysis_note.json`, `A3_LEDGER.json`, `A3_UNITS.json`, `final_estimate_*.json`).

## Results

- [Results index and status board](results/README.md) (generated)
- [E1 primary endpoint and data integrity](results/e1_main.md)
- [Champion re-evaluation and robustness](results/reliability.md)
- [Search dynamics](results/dynamics.md)
- [Champion morphology](results/morphology.md)
- [E5 encoding study](results/e5_encoding.md)
- [Mutation step size and calibration](results/mutation_step.md)
- [Registered hypotheses and verdicts](results/hypotheses.md)
- [Campaign status and arrival checks (PENDING items)](results/pending.md)
- [Paper facts, provenance IDs and required disclosures](results/paper_facts.md)

## Operations

- [Operating the research release](OPERATIONS.md)
- [Launcher scheduling decision record](adr/launcher-scheduling.md)
- [Linux lab machine setup record](LAB_MACHINE_SETUP.md)
- [Native Windows setup](campaign_prep/a3/WINDOWS_SETUP.md)
- [Amendment 3 team guide](campaign_prep/a3/TEAM_GUIDE.md)
- [Amendment 3 code map](campaign_prep/a3/CODE_MAP.md)
- [Extension campaign runbook](campaign_prep/ext/RUNBOOK_EXT.md)
- [Extension lab prompts](campaign_prep/ext/LAB_PROMPTS.md)

## Reproduce and data

- [Reproduction guide](../REPRODUCE.md)
- [Data package](../DATA.md)
- [Linux lab environment report (2026-09-19; the recorded library versions the Amendment 2 launch checks compare against)](../ENVIRONMENT_REPORT.md)
- [Mac environment record](campaign_prep/a3/ENV_MAC.md)
- [Commit hash map](provenance/COMMIT_HASH_MAP.md)

## Archive (historical)

These documents describe the repository, methods or plans at the time they were written. Several are cited by registration records or recorded results and therefore stay at their original paths. For current results use the generated results index under **Results** above.

Moved: `docs/notification_audit.md` is now `docs/archive/notification_audit.md`.

- Repository snapshots: [REPO_INVENTORY_REPORT](../REPO_INVENTORY_REPORT.md) · [ARCHITECTURE_SNAPSHOT](ARCHITECTURE_SNAPSHOT.md) · [CODE_STRUCTURE_REFERENCE](CODE_STRUCTURE_REFERENCE.md) · [RULE_BASED_MODULARIZATION](RULE_BASED_MODULARIZATION.md)
- Early plans and readiness: [evodevo-implementation-roadmap](evodevo-implementation-roadmap.md) · [evodevo-finalization-prompts](evodevo-finalization-prompts.md) · [READY_TO_RUN](READY_TO_RUN.md) · [PRE_PARALLELIZATION_READINESS](PRE_PARALLELIZATION_READINESS.md) · [PREFLIGHT_READINESS](../PREFLIGHT_READINESS.md) · [PROJECT_LOOSE_ENDS_RESOLVED](PROJECT_LOOSE_ENDS_RESOLVED.md)
- Early results and incidents: [BENCHMARK_REPORT](../results/BENCHMARK_REPORT.md) · [RESULTS_EXPLAINED](RESULTS_EXPLAINED.md) · [FINAL_SMOKE_TEST](FINAL_SMOKE_TEST.md) · [INCIDENT_VALIDITY_FAILURE](INCIDENT_VALIDITY_FAILURE.md) · [notification_audit](archive/notification_audit.md)
- Original campaign preparation: [Production launch readiness (original campaign)](../CAMPAIGN_READINESS.md) · [CAMPAIGN_PREP_P1](campaign_prep/CAMPAIGN_PREP_P1.md) · [CAMPAIGN_PREP_P2](campaign_prep/CAMPAIGN_PREP_P2.md) · [CAPACITY_PLANNING_REPORT](campaign_prep/CAPACITY_PLANNING_REPORT.md) · [PRODUCTION_LAUNCH_20260930](campaign_prep/PRODUCTION_LAUNCH_20260930.md) · [PROVENANCE_20260922T122730Z_4be8402b](campaign_prep/PROVENANCE_20260922T122730Z_4be8402b.md) · [campaign_prep/CAMPAIGN_READINESS (redirect)](campaign_prep/CAMPAIGN_READINESS.md)
- Amendment 3 implementation rules and reports: [AGENT_RULES](campaign_prep/a3/AGENT_RULES.md) · [I0](campaign_prep/a3/reports/I0.md) · [I0b](campaign_prep/a3/reports/I0b.md) · [I1](campaign_prep/a3/reports/I1.md) · [I2](campaign_prep/a3/reports/I2.md) · [I3](campaign_prep/a3/reports/I3.md) · [I4](campaign_prep/a3/reports/I4.md) · [I5](campaign_prep/a3/reports/I5.md) · [I6a](campaign_prep/a3/reports/I6a.md) · [I6b](campaign_prep/a3/reports/I6b.md) · [I7](campaign_prep/a3/reports/I7.md) · [I8_REVIEW](campaign_prep/a3/reports/I8_REVIEW.md) · [I8b](campaign_prep/a3/reports/I8b.md) · [M1](campaign_prep/a3/reports/M1.md) · [F1](campaign_prep/a3/reports/F1.md) · [F2](campaign_prep/a3/reports/F2.md) · [F3](campaign_prep/a3/reports/F3.md) · [F4](campaign_prep/a3/reports/F4.md) · [F5](campaign_prep/a3/reports/F5.md) · [F6](campaign_prep/a3/reports/F6.md) · [F7](campaign_prep/a3/reports/F7.md) · [F8_REVIEW](campaign_prep/a3/reports/F8_REVIEW.md) · [F8b](campaign_prep/a3/reports/F8b.md) · [F9](campaign_prep/a3/reports/F9.md) · [F10](campaign_prep/a3/reports/F10.md) · [F11](campaign_prep/a3/reports/F11.md) · [A1_AUDIT](campaign_prep/a3/reports/A1_AUDIT.md) · [RA1](campaign_prep/a3/reports/RA1.md) · [OPS](campaign_prep/a3/reports/OPS.md) · [A3_2](campaign_prep/a3/reports/A3_2.md)

Older experiment outputs under `results/` (inspection, calibration and benchmark readouts) are recorded data, not documentation; the reports that cite them are listed above.
