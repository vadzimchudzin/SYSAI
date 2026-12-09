#!/usr/bin/env bash
# Run from a checkout with requirements-dev.txt installed. No cloud or PLC writes.
set -euo pipefail
cd "$(dirname "$0")/../.."
mapfile -t files < qa/plc-stage1/test-files.txt
python -m pytest -q -rs "${files[@]}" tests/test_access_and_promises.py tests/test_net_access.py
node --test agents/desktop/test/unit.test.js agents/desktop/test/buildrecord-parity.test.js
