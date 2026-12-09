# Package-time PLC equipment review

Use `plcequipmentgate.review(project_dir, binding=current_binding, unit=current_unit)`
from the local package readiness gate. Call it again in the final readiness
recheck; do not reuse a cached card, an approval string, or a prior package result.
The package gate must require `approved is True` and `status == "compatible"`.
The equipment verdict does not replace the package's other gates, including
current specification and native build checks, compilation or bench evidence.

## Engineering input for each unit

1. Use a stable, named unit ID and exact `line_id` and `cabinet_id` (`cabinet`
   is supported as a legacy fallback). The current gate supplies the v2 binding
   with `unit`, `controller` (CPU and ordered modules), `ide`, `language`,
   `spec_file` (project-relative), and `spec_sha256`. If the unit also records
   `spec_revision`, it must equal the SHA-256 of the exact specification bytes.
2. Save `_work/equipment/<unit_id>.equipment.json` as
   `{"version": 1, "configuration": {…}}`. The configuration uses the published
   `plc_equipment_review_bom` schema including `unit_id`, `line_id`, `cabinet_id`,
   `spec_revision` (the exact spec SHA-256), `environment`, `language`, exact
   hardware revisions and firmware for each device, ordered module slots,
   `requirements`, and explicit `io_points`. For `point_id`, use
   `mechanism_id.role` for mechanism signals and the standalone signal ID for
   standalone signals. For each point include `channel` (e.g. `Module_1.I0`)
   and `direction` (`in` or `out`) as well as the physical instance, connector,
   terminal and electrical data. The independently reviewed inventory must
   contain the same complete point rows. The spec direction must also agree
   with the electrical signal (`DI`/`AI` for `in`, `DO`/`AO` for `out`). A zero-signal spec still
   needs `io_points: []` and independently reviewed proof of zero required I/O.
3. Install the local `plc-equipment` MCP beside `plc-kit`. An operator sets
   `SYSAI_PLC_EQUIPMENT_CLAIM_BUNDLE` to an absolute path outside the project and
   supplies the matching operator-controlled `<bundle filename>.artifacts` store.
   See the `plc-equipment` tool documentation for inventory, facts and claim
   provisioning. There is no project JSON or MCP argument to override the tool or
   bundle. Catalog metadata alone never approves an input.

Each call runs the local MCP afresh. A missing tool, bundle, or input blocks
approval, as do stale or mismatched scope, BOM/slot order, point IDs, channel/direction, exact
revision/firmware, or negative review. Review output includes the configuration,
engineering input, catalog and claim-bundle revisions and a `binding_sha256`
when the MCP returns a bound verdict. The binding hash includes the entire
current stage binding; it is for detecting changes, not an authenticated receipt.

A matching artifact digest verifies local bytes, not who published the document
or whether its interpretation is correct. The operator must independently review the logical-channel-to-physical-terminal
mapping. Before returning approval, the bridge rehashes the primary files
reported by the MCP; the operator must protect the store from concurrent edits
outside that check. This is not verification of the proprietary native project's
hardware or actual controller state.

After comparing the fresh per-unit bindings, the package gate can also call
`verify_snapshot(project_dir, reviews=rows)` immediately before writing the
manifest. This does not call MCP. It compares each approved unit's source and
configuration digests, the shared bundle and catalog byte digests, and checks
applicable approved primary pins against their content hashes. Because the
package review rows carry digests rather than a private artifact list, this
check also requires any applicable approved claim's pin that the MCP did not
use. It rejects missing or malformed snapshots, and is not a filesystem lock:
a concurrent writer can still change files after their last read.
