#!/usr/bin/env bash
# Local PLC-only regression. No cloud, vendor IDE or controller commands.
set -euo pipefail
cd "$(dirname "$0")/../.."
if (( $# != 0 && $# != 2 && $# != 3 )); then
  echo 'Usage: bash qa/plc-stage3/run-local.sh [inventory.json scheme-trace.json [behavior.json]]' >&2
  exit 2
fi
if (( $# >= 2 )); then
  export SYSAI_MECHANISM_INVENTORY_TEST="$(realpath "$1")"
  export SYSAI_MECHANISM_SCHEME_TEST="$(realpath "$2")"
  test -r "$SYSAI_MECHANISM_INVENTORY_TEST"
  test -r "$SYSAI_MECHANISM_SCHEME_TEST"
fi
if (( $# == 3 )); then
  export SYSAI_MECHANISM_BEHAVIOR_TEST="$(realpath "$3")"
  test -r "$SYSAI_MECHANISM_BEHAVIOR_TEST"
fi
mapfile -t files < qa/plc-stage1/test-files.txt
python -m pytest -q -rs "${files[@]}" \
  tests/test_access_and_promises.py tests/test_net_access.py \
  tests/test_plc_equipment_mcp.py tests/test_net_hub_plc_equipment.py \
  tests/test_hub_seed_plc_equipment_engineering.py \
  tests/test_plc_mechanism_mcp.py tests/test_plc_mechanism_inventory.py \
  tests/test_plc_mechanism_scheme.py tests/test_plc_mechanism_binding.py \
  tests/test_plc_mechanism_behavior.py \
  tests/test_plc_mechanism_deep_evidence.py tests/test_net_hub_plc_library.py \
  tests/test_real_local_only.py \
  tests/test_plc_executable_contracts.py tests/test_hub_seed_plc_contract_gen.py \
  tests/test_hub_seed_plc_contract_plan.py tests/test_plc_executable_tools.py \
  tests/test_plc_executable_demo.py \
  tests/test_net_hub_plc_mechanisms.py
node --test agents/desktop/test/unit.test.js \
  agents/desktop/test/buildrecord-parity.test.js \
  agents/desktop/test/equipment.test.js
python -m pytest -q -p tests.conftest hub/seed/plc-mechanism-engineering/scripts/test_hub_skill.py
