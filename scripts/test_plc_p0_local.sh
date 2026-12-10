#!/usr/bin/env bash
# Offline PLC P0 regression. No cloud, vendor IDE, or controller commands.
set -euo pipefail
cd "$(dirname "$0")/.."
export TMPDIR="${TMPDIR:-$HOME/.cache/sysai-plc-tests}"
mkdir -p "$TMPDIR"
export PYTHONDONTWRITEBYTECODE=1
export SYSAI_STAGE_REPO="$PWD"
python -m pytest -q \
 tests/test_plc_stage_gates.py tests/test_plc_package.py \
 tests/test_plc_equipment_package_integration.py \
 tests/test_plc_equipment_bridge.py tests/test_plc_equipment_mcp.py \
 tests/test_hub_seed_plc_equipment_engineering.py tests/test_net_hub_plc_equipment.py \
 tests/test_me_build_record.py tests/test_plc_build_evidence.py \
 tests/test_hub_seed_plc.py tests/test_hub_seed_plc_project.py \
 tests/test_hub_seed_haiwell.py tests/test_hub_seed_haiwell_catalog.py \
 tests/test_hub_seed_plc_chain.py tests/test_plc_modules_reach_build.py \
 tests/test_plc_choice_reaches_generator.py tests/test_plc_folders_reach_project.py \
 tests/test_hub_seed_plc_choice_style.py tests/test_hub_seed_plc_gen.py \
 tests/test_plc_contract_native.py \
 tests/test_me_tm3_analog_prerequisites.py tests/test_plc_reviewed_me_io.py \
 tests/test_plc_reviewed_build_preflight.py \
 tests/test_plc_reviewed_io_native_independent.py \
 tests/test_hub_reviewed_me_io_package.py \
 tests/test_plc_source_behavior.py tests/test_plc_reviewed_generation.py \
 tests/test_plc_reviewed_me_ld.py tests/test_plc_reviewed_renderer_route.py \
 tests/test_plc_reviewed_destination.py \
 tests/test_haiwell_gpc_format.py tests/test_haiwell_native_policy_bytes.py \
 tests/test_haiwell_timer_encoding.py \
 tests/test_haiwell_native_address_reservations.py \
 tests/test_plc_reviewed_haiwell.py tests/test_plc_reviewed_haiwell_independent.py \
 tests/test_plc_reviewed_haiwell_timing.py \
 tests/test_plc_haiwell_timer_independent.py \
 tests/test_plc_reviewed_haiwell_feedback_adapter.py \
 tests/test_plc_haiwell_feedback_independent.py \
 tests/test_plc_reviewed_haiwell_retention_adapter.py \
 tests/test_plc_haiwell_retention_independent.py \
 tests/test_plc_reviewed_haiwell_dependencies.py \
 tests/test_plc_haiwell_dependencies_independent.py \
 tests/test_plc_reviewed_haiwell_route.py tests/test_hub_reviewed_haiwell_package.py \
 tests/test_plc_haiwell_build_boundary.py \
 tests/test_plc_implementation_plan.py tests/test_plc_generator_local_dependencies.py \
 tests/test_plc_behavior_mcp.py tests/test_plc_mechanism_behavior.py
node --test \
 agents/desktop/test/plc-project-ipc.test.js \
 agents/desktop/test/controller-actions.test.js \
 agents/desktop/test/unit.test.js \
 agents/desktop/test/buildrecord-parity.test.js \
 agents/desktop/test/equipment.test.js
