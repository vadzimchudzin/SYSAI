# Offline executable PLC specifications

This adds explicit conveyor and bucket-elevator policy specifications, deterministic scan tracing, and isolated Machine Expert ST draft generation. It does not turn observed library styles into approved engineering contracts.

## Agent tools

- `plc_contract_validate`: validate an inline policy specification.
- `plc_contract_trace`: execute logical input images offline.
- `plc_contract_plan_review`: review explicit policies against the existing plan's controller ownership, typed points, bindings and qualification gaps; return an in-memory draft candidate.
- `plc_contract_generate_draft`: explicitly write a new isolated draft directory. Existing destinations are never overwritten.

See the actual MCP schemas for arguments. A trusted plc-mechanisms companion is needed for plan review. Runtime/schema and generation helpers are included in Hub packaging.

## Semantics and limits

A scan model consumes logical assertions and commits one output image. Stop/fault/reset priorities, mode transitions, start rearming, startup delay, feedback timeout, and explicit warm/cold fault policy are tested locally. Generated drafts declare fixed task periods. Trace comparison must use each controller's exact period; this is not measured target timing.

Plain identifier bindings remain logical signals. Closed `{symbol, invert}` expressions support explicit inversion without accepting arbitrary ST. Plan point semantics can distinguish logical assertions from electrical levels; electrical polarity must be known. Exact per-binding active/inactive assertions allow one contact to provide opposite stop and healthy-permit meanings. Contradictory normalized bindings are rejected.

Multiple controllers retain separate tasks, instances and output directories. Missing bindings, remote physical I/O, duplicate writers, invalid targets and ambiguous polarity block candidate creation. Physical channel assignment, output polarity, vendor-library resolution and transport behavior are not supplied by this draft bridge.

Dostoevo donor replay is separate private evidence: source statement ordering can differ from this policy. Local tracing does not prove donor equivalence, functional safety, deployment approval or successful IDE compilation. Haiwell Happy ST and unsupported LD generation are rejected rather than fabricated.

## Reproduce locally

Run `bash qa/plc-stage3/run-local.sh` or supply the three operator evidence files documented by that runner. The synthetic two-cabinet stdio workflow is in `executable-demo/README.md`.

Final local integrated run: 525 Python tests passed, two skipped, 37 subtests passed; 172 Desktop tests passed; one skill packaging test passed. The skips require company stand files and an opt-in private Hub smoke fixture. Separate source/extracted-bundle demo and stdio checks passed. Independent fixed-period differential checking previously matched 38,640 scans; it is not vendor execution.

Next: qualified source-specific contracts, target physical mappings and actual vendor compilation/error feedback. No compiler or controller was invoked by this block.

## Native Machine Expert assembly

`plccontractnative.package(project, engineering, out_dir)` now assembles one native `.project` per ST contract controller using existing Machine Expert templates or the supported offline kit. Engineering metadata is keyed by unit ID and requires an actual CPU model, ordered modules and explicit BOOL channel bindings. Unit IDs are never treated as hardware models.

Each native project is reopened and checked for hardware, program objects, tasks and supplied I/O bindings before publishing a new output directory. The manifest records template/native hashes, partial kit channel caveats, `assembly=offline_readback_verified` and `compilation=not_run`.

This helper is not yet exposed as an agent MCP tool. Supplied I/O claims are checked but completeness against field drawings, electrical polarity, vendor opening/compilation and commissioning remain separate acceptance steps. Haiwell contract-to-LD lowering is not implemented. Existing Haiwell native authored-spec assembly does not establish contract equivalence.

Focused integrated verification: 33 tests and 18 subtests passed, including 11 native assembly tests and two independent native ST units. These results supplement, rather than replace, the earlier full local runner.
