# PLC stage-one foundation

This branch consolidates the PLC changes from #90, #91 and #92. The controller catalog from #84 is already identical here; do not merge overlapping branches independently. Existing HMI functionality is preserved, but the PLC-only workflow cannot change panel development environments.

## Safety changes

- Unknown exact controller SKUs remain unconfirmed. Family names are hints, not confirmed IDE/protocol capabilities.
- Cabinet choices do not fall back to another cabinet's global language, style or protocol.
- The ST generator rejects LD and mixed-language saved styles before writing. Authored LD remains supported by the project builder.
- Ambiguous style IDs require explicit `style_source` (`saved`, `card`, `reference`).
- New compile attempts invalidate previous evidence before dispatch. Failure to invalidate stops dispatch.
- Declared template CPU/modules must match verifiable template hardware.
- Compile evidence cannot select an outside file, wrong format or explicitly different cabinet. Malformed evidence is rejected.
- Package manifests record evidence source and approved hash. Changed copied bytes, duplicate cabinet IDs or missing evidence leave a draft package.
- Hub tool versions: plc-kit 2.19.1, machine-expert 0.4.1.

## Local verification

Install `requirements-dev.txt`, use Python 3.11+ and Node 18+, then run:

```bash
qa/plc-stage1/run-local.sh
```

The script runs the selected PLC/Machine Expert regression suites, related access tests and Desktop unit tests. It does not upload programs, modify cloud services or operate a physical controller. Execution in this review used Python 3.13 and Node, not the GitHub CI Python 3.12 environment.

GitHub CI is not the acceptance source for this task: the owner reported depleted CI funds and requested local testing. No paid reruns were requested.

## What this does not prove

These checks use local fixtures and fake IDE jobs. They do not establish real Machine Expert/Haiwell compilation, download, commissioning, safety certification or sale readiness. An engineer's compilation record is an attestation, not an authenticated compiler signature. Project-file hashes do not authenticate the author of a sidecar.

Full catalog qualification, all historical-project mechanism styles and physical acceptance belong to subsequent stages. The company-project end-to-end fixture requires material paths on an engineering stand and remains separately unverified.
