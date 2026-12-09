# Stage 3 — evidence-backed PLC mechanism library

Local PLC-only checks. No HMI development, cloud services, paid CI, vendor IDE, or physical controller actions.

## Run

Install `requirements-dev.txt` in a suitable local environment, then:

```bash
bash qa/plc-stage3/run-local.sh
```

To exercise the external donor inventory and drawing trace as well:

```bash
bash qa/plc-stage3/run-local.sh /absolute/path/inventory.json /absolute/path/scheme-trace.json
```

Optionally add the separately reviewed, pinned behavior artifact as a third argument:

```bash
bash qa/plc-stage3/run-local.sh /absolute/path/inventory.json /absolute/path/scheme-trace.json /absolute/path/behavior.json
```

Private donor/native files are not bundled. Evidence tests without those inputs explicitly skip the relevant cases; a synthetic fixture is not a substitute for real-source validation. The drawing trace also references local native/extract/raster artifacts, which must remain available with their recorded hashes.

## Implemented

- Standalone Hub `plc-mechanisms` MCP: exact versioned contract search, detail, review and applicability.
- Hub `plc-mechanism-engineering` skill: distinguish naming profiles from behavior contracts and ordinary/Z variants.
- Operator-provisioned source inventory with literal/locator/hash checks, native-byte availability separated from extract integrity.
- Optional pinned Dostoevo noria behavior observations, kept separate from qualified contracts and approval.
- Independently pinned drawing coverage. Omitted pages, changed traces and missing evidence cannot silently remove documented conflicts.
- PLC Kit project review: canonical typed I/O, conflicting writers, instance scope, missing edges, cycles and explicit cross-controller links.
- Draft snapshots and optional program comparison; no automatic approval or production generation.
- Portable Hub install/remove/reinstall and invalid-archive recovery. Customer evidence is not shipped in the archive.

## Acceptance limits

The supplied inventory contains 35 unique local inputs and 333 observations grouped into 56 **unqualified donor records**, not 56 ready-to-use engineering styles. Declaration-only and partial graphical extracts do not establish complete behavior. All imported records retain missing-rule questions and generation remains disabled.

Two Dostoevo noria circuits were visually traced. Sheet 4's top/bottom stop names conflict with the native bindings (I16/I17). The tool reports these contradictions; it does not decide which physical signal is correct.

Not established: complete current Drive-folder coverage, complete graphical PLC extraction, ordinary/Z equivalence, independent engineering approval, vendor compilation, real I/O polarity, restart behavior on hardware, or sale/deployment readiness. Existing legacy generation is not automatically gated by the new optional mechanism review.

This branch builds on the unmerged equipment-catalog PR #95. A PR targeting `main` therefore includes that dependency until #95 is merged.
