---
name: plc-equipment
kind: mcp
description: Read-only PLC and expansion module catalog with exact SKU lookup and evidence-gated configuration checks.
version: 1.0.0
run: python server.py
platform: any
tools: plc_equipment_search, plc_equipment_lookup, plc_equipment_review_bom, plc_equipment_compare_substitution
requires: python>=3.11
---
# PLC equipment catalog

Run `python hub/seed/plc-equipment/server.py` with an MCP stdio client.
The server needs the sibling `plc-kit/catalog` PLC JSON files, not Hostless, a network connection, or an IDE.

- `plc_equipment_search({query})`: exact SKU and aliases first, then up to 50 unapproved family or prefix hints. No nearest-SKU guessing.
- `plc_equipment_lookup({model})`: direct lookup only. A variant card includes a stable catalog ID, original row reference facts, artifact digest and row locator. A `catalog_reference` is not a verified hardware spec. A vendor-qualified SKU is a lookup alias, not a different order code.
- `plc_equipment_review_bom({configuration})`: validates one line/cabinet scope and returns checks per controller and per module instance, retaining each explicit slot and instance ID. Example:

```json
{
  "configuration": {
    "line_id": "line-1", "cabinet_id": "cabinet-1",
    "environment": "Machine Expert", "language": "ST",
    "controller": {"instance_id": "cpu-1", "model": "TM241C24R"},
    "modules": [{"instance_id": "io-1", "model": "TM3DI16", "slot": 1}]
  }
}
```

Runtime enforces the JSON Schema published in `tools/list`. The direct Python API is
`EquipmentCatalog.search_equipment`, `.get_equipment`, `.validate_configuration`, and `.compare_substitution`.

`needs_evidence` means compatibility is not established. `incompatible` means a
hard check failed or applicable evidence conflicts; a conflict is not proof of
physical incompatibility. See the per-instance check reasons and claim IDs.
Haiwell Happy is LD-only in this workflow. Electrical, bus, power and safety
requirements never pass from a SKU match, legacy I/O counts, or family hints.
There are no reviewed field-level manufacturer claims shipped in this stage.
The Python constructor has a local integration/test seam for reviewed claims
(`claim_id`, `predicate`, `value`, `status`, `scope`); the scope must match the full
configuration, instance ID and catalog revision. A passing claim must be
approved, `reviewed_primary`, explicitly true, and include artifact, locator,
publisher and reviewer. Draft and superseded records are ignored. MCP callers cannot supply claims or
project memory as evidence. Neither the original BOM nor the legacy catalog is
modified. No replacement or savings recommendation is generated.

## Result contract

Tool results are provided as both JSON text in `content` and an object in
`structuredContent`. Invalid arguments return `isError: true`; a valid request
with an unknown SKU is a normal result, not an MCP error.

| Tool | Result fields |
| --- | --- |
| `plc_equipment_lookup` | `catalog_revision`, `status` (`exact`, `alias`, `unknown`, `ambiguous`), nullable `card`, `candidate_ids` |
| `plc_equipment_search` | Same fields plus `hints`; adds `family_hint` to the possible statuses. Hints are not variant selections. |
| `plc_equipment_review_bom` | `catalog_revision`, line/cabinet IDs, environment/language, `status` (`needs_evidence`, `incompatible`, `compatible`), `approved`, `controller`, `modules`, `replacement_recommendations` |

Each configuration instance returns the submitted identity, `catalog_match`,
nullable `variant_id`, its own `status`, and `checks`. A check contains `check`,
`status` (`unknown`, `conflict`, `incompatible`, `pass`), `reason` and `claim_ids`.
Slots are positive and unique per controller; instance IDs are unique within
the line/cabinet configuration. The response preserves input order; physical
position is represented by the explicit `slot`, not inferred from array order.

From a source checkout, keep `plc-equipment` and `plc-kit` as siblings. A ZIP
made by archiving only the raw `plc-equipment` seed directory is not portable.
The Hub-generated install archive includes the two PLC catalog JSON files at
`plc-kit/catalog/` and puts the MCP under `plc-equipment/`. Its root `TOOL.md`
launches `python plc-equipment/server.py` from the install directory. The
installed server reads the bundled catalogs using paths relative to the
script, independent of the working directory. No HMI catalogs are included.
The default launch does not load a reviewed claim bundle.

`plc_equipment_compare_substitution({configuration, instance_id, candidate_model})`
returns the original and hypothetical BOM reviews, candidate lookup, eligibility,
evidence gaps and cost status. It never mutates the BOM. With the current
unreviewed source, substitution remains blocked and no savings claim is issued.
Grouped order-code labels are ambiguous, not exact variants; suffixes and
lookalike characters are never silently rewritten. BOM quantities must be
represented as explicit instances with slots, not unchecked quantity tokens.

## Local reviewed claims

An operator may start the server with `--claim-bundle /absolute/reviewed.json`.
It reads the file once, without writing it or following claim artifact URIs.
Keep the file under operator control and restart after reviewed updates. An
invalid explicit bundle prevents startup. Bundle format is an object with
`version: 1`, the exact `catalog_revision` returned by lookup, and `claims`.
Each record has `claim_id`, `predicate`, `status`, boolean `value`, `scope`,
`artifact`, `artifact_sha256`, `locator`, `publisher`, `reviewer`,
`document_revision`, and `trust: "reviewed_primary"`. The digest describes
an operator-reviewed artifact, not independent verification by the server.
Scopes contain `catalog_revision`, full `configuration`, and `instance_id`.
Substitution comparison claims also contain `original_configuration`.
Both configurations must specify exact `hardware_revision` and `firmware`
for every instance. Missing or changed versions cannot reuse a claim.
Responses expose `claim_bundle_revision`, the SHA-256 of the loaded snapshot,
or null when none was supplied.

## Computed physical review

Supply `configuration.requirements` with `placements`, `rails` and `segments`.
Placements identify an instance, a bus segment, its required safety class and
channel groups. Groups specify `active`, `reserve`, `signal`, `output_type`,
`polarity`, `voltage_mv`, `connector`, and occupied `terminals` under `group_id`.
Rail budgets and reviewed draws use integer milliamps (`ma`); voltage uses
integer millivolts. A segment specifies its interface and module count limit.

Supply operator-reviewed `physical_facts` records through the claim bundle.
Values contain channel groups with `capacity` rather than active/reserve, draw
by rail, supported bus interfaces, controller segment limits and safety class.
Both the original and hypothetical configurations are checked independently
against the same project requirements. Legacy boolean checks are diagnostic
only and cannot establish compatibility without computed physical checks.
`substitution_cost` accepts both total quotes with currency, integer minor
units, and ISO timestamps with offsets. Only same-currency, same-timestamp
quotes yield a delta, which is not a savings recommendation. No real facts
or quotes are bundled. This models a direct retained-terminal substitution,
not rewiring, firmware commissioning, or machine safety authorization.

Five exact SKU cards also show `manufacturer_candidates`: field observations
from official source extracts with document, digest and locator. These are
pending engineering review, separate from operator-reviewed bundle facts and
never used for compatibility. The candidate snapshot has its own digest.

The numerical model does not cover load per channel/group, common/isolation
mapping, timing, environment or functional safety. Each is a separate gate:
`load_limits`, `common_and_isolation`, `timing`, `environment`, and
`functional_safety`. Without evidence it stays unknown; a reviewer can record
`{"decision":"not_applicable","rationale":"..."}` with full provenance and
exact configuration scope only when genuinely inapplicable. If a constraint
applies, this version cannot clear it. A computed safety-class match alone is
not functional safety evidence. Neither the MCP caller nor nominal catalog
fields can waive these gates.
