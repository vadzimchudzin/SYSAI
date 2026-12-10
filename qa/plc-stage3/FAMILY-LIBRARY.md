# PLC family library: local operator setup and verification

The Hub route `/hub/plc-library` exposes source-observed families and exact revision/variant details. The engineering skill explains selection and project organization. These are not approved generation templates. Every response retains `observed_unqualified` and `generation_allowed: false`.

## Private operator data

The public module contains code and schemas only. Original PLC projects, diagrams, evidence artifacts and synthesized styles must be provisioned separately in a private directory readable by the Hub process. Do not commit them or place them in a public download route.

The private delivery archive has a Russian README and `bootstrap.py`. After extracting it, run that script to verify file hashes and build a registry using the installation's absolute paths. Repeat after moving the directory. Set:

```sh
export SYSAI_PLC_FAMILY_LIBRARY=/absolute/private/library/family-library.json
export SYSAI_PLC_DEEP_EVIDENCE_REGISTRY=/absolute/private/library/registry.json
```

Without both files the Hub displays an explicit unconfigured state. Invalid evidence pins are rejected, private diagnostics are not displayed, and unknown revisions do not fall back to another style.

## Local checks

```sh
bash qa/plc-stage3/run-local.sh [inventory.json scheme-trace.json [behavior.json]]
```

The optional real-library smoke test requires private files:

```sh
SYSAI_REAL_PLC_SMOKE=1 \
SYSAI_REAL_PLC_LIBRARY=/absolute/private/library/family-library.json \
SYSAI_REAL_PLC_REGISTRY=/absolute/private/library/registry.json \
python -m pytest -q -s tests/test_real_local_only.py
```

This tests Hub browsing, exact source citations, clarification responses, unknown revisions and portable module packaging. The regular regression does not require proprietary sources; the smoke test is skipped unless explicitly enabled.

## Optional per-instance plan selection

`plc_mechanism_plan_review` and `plc_mechanism_save_draft` accept an optional `style` on each instance. It contains exact `family`, `variant`, `revision`, `environment`, `language` and `features`. Optional `signals` are assertions checked against actual bound IO; they cannot override point type, direction or polarity. Missing or ambiguous bindings remain unresolved. The existing engineering `contract` is still required and is not replaced by a source-observed style.

The operator must set `SYSAI_PLC_MECHANISM_PROJECT_ID` to the reviewed plan's project ID, in addition to the private library variables. Evidence for another project is not silently reused. Style blockers and questions are retained in each instance's `style_review` and project issues. Unknown revisions, Haiwell ST and invalid pins fail closed. Blocked plans do not publish draft snapshots. Legacy plans without `style` retain their existing behavior.

## Limits

Extraction coverage, source integrity and matching are separate from engineering approval. Some styles have incomplete signal polarity, timing, restart, writer precedence or electrical mappings. Matching preserves these gaps as questions. Multiple source examples are merged only where the recorded behavior supports equivalence.

The family library does not execute vendor compilers, deploy PLC programs, qualify physical safety or generate HMI screens. An approved engineering contract, target-specific compiler integration and controller acceptance remain subsequent work. PR #96 depends on the equipment foundation in PR #95.
