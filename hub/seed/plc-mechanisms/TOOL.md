---
name: plc-mechanisms
kind: mcp
description: Read-only PLC mechanism contracts with exact variant and revision selection, provenance checks, and cabinet-scoped applicability.
version: 1.1.0
run: python server.py
platform: any
tools: plc_mechanism_search, plc_mechanism_detail, plc_mechanism_review, plc_mechanism_applicability, plc_mechanism_observation, plc_mechanism_family_list, plc_mechanism_style_detail, plc_mechanism_style_review, plc_mechanism_implementation_plan, plc_mechanism_implementation_choices
requires: python>=3.11
---
# PLC mechanism style library

Run `python hub/seed/plc-mechanisms/server.py` with an MCP stdio client. No IDE,
network, or external Python dependencies are needed. `tools/list` exposes the
runtime-enforced request schemas. Results are returned in `structuredContent`
and mirrored in text content. Bad input has `isError`; an unknown pin is a
normal `needs_clarification` outcome, never a fallback.

| Tool | Request |
| --- | --- |
| `plc_mechanism_search` | `{family, variant?, features:[{id,value}]}`. Compares exact documented feature IDs and values. Omitting variant lists distinct candidates, without selecting one. |
| `plc_mechanism_detail` | `{family, variant, revision}`. Reads the exact version. |
| `plc_mechanism_review` | `{family, variant, revision}`. Checks provenance and contract gaps, never writes or approves. |
| `plc_mechanism_applicability` | Same exact key plus `line_id`, `cabinet_id`, `controller_id`, `instance_id`, `environment`, `language`, `features`, `bindings` and `dependencies`. |

Bindings repeat the line/cabinet/controller IDs and identify a role, device
instance ID, slot, direction, channel, type and polarity. Edges repeat scope
and identify the contract dependency, other mechanism instance and relationship.
Use canonical physical channel IDs from the equipment inventory: the local gate
can catch duplicate addresses within one request, not arbitrary engineering alias
spellings or cross-request collisions. It does not establish equipment identity,
physical wiring, or graph integrity across the entire project.

`draft` templates are not evidence. `observed` means a source describes a
literal fact, not that behavior or physical polarity has been qualified.
`reviewed` records a separately traceable human review of a revision. The seed
ships no reviewed contracts. Ordinary and Z-noria remain separate drafts. The
Rodina observation is an export declaration, not a geometry classification or
proof of source pin edges. A local operator may provide `--source-map` with a
JSON object mapping evidence source IDs to absolute artifact paths; this is
not accepted from tool callers. Review compares SHA-256 and resolves either
`line:<one-based line>` or a JSON Pointer to a string containing the exact
literal. A matching hash/locator proves a literal, not engineering interpretation.

Hard conflicts are `blocked` even when clarification is also required.
`structural_status: structural_candidate` only means the local structural checks found no known
blocker; it is not generation approval. `generation_allowed` stays false. No
adapter, code generator, vendor compilation, physical verification, or human
approval is performed. The existing naming-style and generic generator paths
are not changed or connected by this module.

Local tests: `python -m unittest discover -s tests -p test_plc_mechanism_mcp.py -v`.

## Donor inventory

Provision the inventory and its referenced extracts on the MCP host, then start:

```sh
python hub/seed/plc-mechanisms/server.py --inventory /home/user/stage3-source-inventory.json
```

Only the operator can configure the inventory path. v1.0.0 accepts unqualified
observations only. Referenced extract hashes and every locator/literal pair are
checked before publishing any row. Available absolute native source paths are
also hashed. Missing native bytes remain explicitly unverified; a mismatched
native hash, missing referenced source/extract, conflicting locator, or variant
collision rejects the inventory. No archive is unpacked by the service.

Inventory rows are startup snapshots, keyed separately from draft variant names.
`detail` and `review` return `source_observations`, `inventory_sha256`, and
`inventory_gaps`. The inventory digest identifies the loaded snapshot; restart
with a new inventory to refresh it. `verification` refers to file bytes and
locator/literal agreement, not a PLC program's behavior. A POU, mnemonic network,
manual, or simulator reference stays labeled with its own evidence kind. A
malformed Bugry XML cannot supply observations through its separate native project.
Inventoried clauses remain source observations rather than becoming contract
features, electrical polarities, executable dependencies, or reviewed behavior.

Review and applicability now expose `structural_status` separately from `status`.
Even a `structural_candidate` returns `needs_clarification`: the module has no
trusted verifier for sign-off, claim coverage, the authoritative project graph,
or actual reset semantics. `review_verified` is always false. A reviewed label
and a matching literal cannot satisfy those gates. The optional structured
`behavior.reset_semantics` declares standing-fault treatment, reset run requests
and post-reset rearm. Missing or unknown declarations ask for clarification;
explicit clearing under a standing fault, issuing a run request at reset or
resuming a previous run blocks. Declarations never substitute for target tests.

An operator can also pass `--scheme-trace /path/to/stage3-scheme-trace.json`
with `--inventory`. The trace is pinned to the inventory digest. The drawing,
native project, input/output binding extract, ST extract and evidence rasters
are hash-checked; BIND literals, typed pins and pixel bounds are checked locally.
Linked donor records retain `scheme_trace` in detail, review and applicability.
Disagreement between the drawing's stop position and the native variable name
blocks review and applicability. The visual trace is still an observation: the
server does not independently interpret the drawing raster, establish field
polarity, resolve ordinary/Z geometry or test the hardwired stop circuit.

`scheme-coverage.json` independently pins the inventory snapshot, native and
PDF revisions, referenced observations, required drawing pages and exact trace
SHA-256. A trace cannot declare its own completeness. Omitting a required page
rejects the trace at startup; omitting the entire trace blocks linked records.
A new evidence revision requires a separately reviewed coverage manifest update.
The manifest covers only the named pages, not the entire drawing or project.

Coverage lookup uses a separate canonical JSON inventory content digest, so
reformatting or reordering object keys does not change coverage. The original
inventory byte digest still identifies the exact inventory cited by the pinned
trace, and the trace's own byte digest remains mandatory. Changed inventory
content cannot inherit the pin; known native project records stay blocked until
coverage is independently re-established.

## Когда применять

Для поиска версии контракта механизма, сравнения документированных признаков и
проверки привязок шкафа, зависимостей и источников. Модуль не утверждает
контракты, не генерирует PLC-код и не заменяет проверку в среде производителя.

## Как запускать

Из корня репозитория запустите MCP-сервер через stdio:
`python hub/seed/plc-mechanisms/server.py`. Для чтения донорских наблюдений
добавьте `--inventory /path/to/inventory.json`. Для проверки закреплённой
трассировки схемы дополнительно укажите `--scheme-trace /path/to/trace.json`.

## Ошибки

Неверные аргументы инструмента возвращают `isError: true`. Неизвестная версия
контракта возвращает `needs_clarification`, а выявленный конфликт — `blocked`.
Если переданный инвентарь или файл трассировки не проходит проверку, сервер
пишет причину в stderr и завершается с кодом 2.

`--behavior-evidence /path/to/behavior.json` optionally loads the independently
pinned Dostoevo observation with `--inventory`. Results for the matching observed
Noria_class expose `behavior_evidence` separately from the contract. The reader
checks native and extract hashes and ST literals against the extract. Other
locators are pinned producer observations, not independently resolved. Rules
retain their source observations separately from inferences. This does not
satisfy a coverage, safety, approval, compilation or generation gate.

## Private deep PLC observations

Start `server.py --deep-evidence-registry "$REGISTRY"` with a trusted local
operator registry. The registry and native sources are not shipped. Each
`projects` entry contains `project_id`, `path`, `sha256` (artifact bytes), and
`source_paths` (an exact source ID to absolute local path map). The artifact
must follow `deep-evidence.schema.json`. Publication requires matching artifact
and source bytes. Metadata paths in artifact `sources` are not used or returned.
Do not include sensitive data or full source in returned mechanism payloads.

Use `plc_mechanism_observation {project_id, mechanism_id}` for an exact instance.
No family fallback is attempted. Additional mechanism metadata, ordered rules,
locators, evidence kinds, and gaps remain producer observations. Matching hashes
are not validation of an instruction decoder, evidence literal, task execution,
physical signals, applicability, or engineering intent.

Set `links: []` if legacy inventory links are not needed. Optional `donors`
entries pin `family`, `variant`, `revision`, `project_id`, `mechanism_id`,
`source_family` (exact artifact label), `source_sha256`, `artifact_sha256`, and `source_locator_sha256`. The locator hash
is SHA-256 of its canonical JSON (sorted keys, ASCII escapes, no whitespace).
They add separate observed revisions, without inferring any contract fields.
The optional legacy inventory links instead contain `family`, `variant`,
`revision`, `project_id`, `mechanism_id`, `source_sha256`, `source_locator_sha256`,
`inventory_locator`, and `inventory_content_sha256`. They require a matching
existing exact inventory observation. The legacy `--behavior-evidence` snapshot
and drawing gates are unchanged. All these are startup snapshots; restart to
load a new explicitly pinned revision.

## Source-observed family styles

Provision `--family-library "$LIBRARY"` alongside the private evidence registry.
The JSON root is `{schema_version:"1.0.0", families:[...]}`. Families supply
`family`, `revision`, `status:"observed_unqualified"` and `variants`. Variants
supply `id`, `distinguishing_features`, `donors`, `clauses`, `dependencies`,
`differences`, `gaps` and optionally `targets` and `signals`. Donors supply
`id`, `project_id`, `mechanism_id`, `artifact_sha256`, `source_locator_sha256`.
Claims cite `citations:[{donor_id,evidence_ids}]`. Features have `id,value`;
clauses have `id,phase,guard,effects` (ordered); dependencies and differences
have `id,description`; gaps are strings. Targets have `environment,language`;
signals have `id,direction,plc_type,polarity`. `family_library.py` defines the
validated shapes and accepted values.

Use `plc_mechanism_family_list {}` to list exact keys and
`plc_mechanism_style_detail {family,revision,variant}` to read a style.
`plc_mechanism_style_review` adds `environment,language,features,signals`.
Contradictions block; unknowns and gaps remain questions. A matching input
cannot establish engineering qualification, and no style authorizes generation.

## Exact reviewed implementation plan

`plc_mechanism_implementation_plan` accepts `{plan, targets}`. `plan` is the
project binding plan v1 from `plc_mechanism_plan_review`; `targets` gives one
exact `{controller, environment, language}` per controller. The tool returns
an all-or-nothing offline `draft_candidate` or `blocked` with structured
issues. An observation, a matching family name, or a caller assertion never
qualifies a donor. No default approved registry ships with the tool.

The local operator may provision a confidential project implementation
registry with **both** `--implementation-registry /absolute/path` and
`--implementation-registry-sha256 <trusted raw-byte digest>`. Never accept
those values as request arguments. Keep the evidence and registry outside Git
and share the same trust root across review and generation. To consume the
plan and provision the registry, see `implementation_plan.py` and the
`plc-mechanism-engineering` skill's implementation reference. The existing
standalone MCP configuration supports Machine Expert ST offline plans only.
A managed consumer may enable an exact LD target only by supplying a trusted
policy validator from its qualified semantic adapter and a project-pinned
registry record with the exact LD style and review evidence. ST review is not
LD evidence. Haiwell Happy ST is unsupported. No compiler, physical wiring,
hardware safety, or donor equivalence is verified by this plan.

`plc_mechanism_implementation_choices` takes `project_id`, `instance`, `line`,
`cabinet`, `controller`, `contract_pin`, `environment`, and `language`. It lists
only exact reviewed style choices for this scope without authorizing generation.
Managed consumers should open the operator-pinned exact project map as described
in the skill; do not choose evidence by folders or cabinet names.
