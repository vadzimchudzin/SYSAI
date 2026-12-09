# Local PLC document intake

The PLC-only Desktop project now connects materials upload, Start, local drawing analysis, separate controller cards, source-bound clarification, and persisted read-back. No HMI, vendor compilation, commissioning or physical commands are part of intake.

## Operator journey

1. Create a PLC-only project and add the complete drawing/document set.
2. Start the local intake. Review partial extraction and document errors rather than treating them as a complete engineering inventory.
3. Review each controller candidate against its source PDF page and SHA-256. Confirm an exact supported CPU candidate where its association is provisional.
4. Review expansion modules in physical slot order against their source locations. Contradictory orders are rejected.
5. If physical cabinet/line ownership is not printed, enter an explicit engineer confirmation. This is recorded separately from drawing evidence.
6. Confirm the supported IDE independently for each controller and choose its language. Haiwell Happy supports LD here; Machine Expert supports the catalog-supported LD/ST options.
7. Reopen the project. Source changes invalidate prior answers and require a fresh scan/review. Intake `ready` never means compiled, commissioned, or approved for hardware.

## Existing interfaces

`python hub/seed/plc-kit/plcintake.py start PROJECT_DIR`

`python hub/seed/plc-kit/plcintake.py read PROJECT_DIR`

`python hub/seed/plc-kit/plcintake.py clarify PROJECT_DIR --unit PLC1 --snapshot TOKEN --answers JSON`

Answers are one operation: language, IDE, cabinet_id plus line_id, or an exact open question and its supported answer. Stale snapshots, unsupported choices, contradictory slot orders and duplicate cabinet names are rejected.

Hub exposes `plc_intake_start`, `plc_intake_read`, and `plc_intake_clarify`. Installed MCP checks signed tool grants and project folder permissions. Index creation, intake start and clarification require write scope. Desktop uses its existing validated native-action boundary and managed drawing Python, not signed MCP. The drawing runtime requires its declared PDF dependency; missing installations are reported.

## Local evidence and limitations

A private real Bugry drawing set yielded two distinct controller candidates A1/A2, fourteen expansion slots, 480 exact digital device/pin/wire/page observations and four wired analog terminals. Source page/hash and geometry are retained; analog terminal labels are not converted into invented IEC addresses. Swapping A2 slots 6/7 is rejected without changing saved state. The real sources do not prove physical cabinet/line placement or complete per-controller mechanism ownership. Test ownership answers are examples, not assertions about the real installation.

Generated mixed-platform fixtures exercise explicit two-cabinet/line separation, repeated display names, ordered slots, Haiwell language restrictions, independent IDE/language confirmations, cancellation and stale-source recovery. Corrupt/encrypted/unsupported documents are surfaced. Native Electron was unavailable; production Chromium renderer tests use the actual registered Desktop handlers. No paid cloud services, live controllers or vendor IDE execution were used.

## Reproduce

Run focused intake/backend/MCP/install/drawing tests with pytest. Run `agents/desktop/test/plc-intake.test.js` with Node. For renderer checks set `SYSAI_INTAKE_TEST_PLAYWRIGHT` to an installed Playwright module; optional `SYSAI_INTAKE_TEST_BUGRY_MANIFEST` points to the private source manifest, which is not committed. `scripts/test_plc_p0_local.sh` retains the earlier safety-gate regression suite. Private source documents and credentials are not included in Git.
