#!/usr/bin/env bash
# run_tests.sh
# Runs the repoLens test suite.
#
# Usage:
#   bash .localdev/run_tests.sh               # E2E fast — no LLM calls (default)
#   bash .localdev/run_tests.sh --unit        # Unit tests only — no server, no DB, no API key
#   bash .localdev/run_tests.sh --integration # Integration — requires frozen DB snapshot
#   bash .localdev/run_tests.sh --full_e2e    # E2E full — includes @llm_cost tests
#   bash .localdev/run_tests.sh --all         # All suites — each with its own log file
#
# Prerequisites by mode:
#   (default)     : docker compose up -d
#                   uv run uvicorn main:app --host 0.0.0.0 --port 8000
#   --unit        : none (pure mocking, no server, no DB, no API key)
#   --integration : docker compose up -d + frozen DB restored
#                   See tests/integration/HOWTORUN.md for restore steps.
#   --full_e2e    : docker compose up -d
#                   uv run uvicorn main:app --host 0.0.0.0 --port 8000
#                   OPENAI_API_KEY in .env
#   --all         : all of the above combined

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# ── Timestamp & output folder ─────────────────────────────────────────────────
TIMESTAMP="$(date +%Y-%m-%d_%H-%M-%S)"
RUN_DIR="tests/testruns/${TIMESTAMP}"
mkdir -p "$RUN_DIR"

# ── Helpers ───────────────────────────────────────────────────────────────────

_header() {
  echo ""
  echo "══════════════════════════════════════════════════════════"
  echo "  repoLens test run — ${TIMESTAMP}"
  echo "  $1"
  echo "  Output: ${RUN_DIR}/"
  echo "══════════════════════════════════════════════════════════"
}

# _run_suite <stem> <label> <pytest_dir> [extra pytest args...]
# Runs pytest, tees output to <RUN_DIR>/<stem>.log, appends exit code to
# _RESULTS for the --all summary.
_RESULTS=()

_run_suite() {
  local stem="$1"
  local label="$2"
  local pytest_dir="$3"
  shift 3
  local extra_args=("$@")

  local log_file="${RUN_DIR}/${stem}.log"

  echo ""
  echo "── ${label} ──────────────────────────────────────────────"
  echo "   Log: ${log_file}"
  echo ""

  set +e
  if [[ ${#extra_args[@]} -gt 0 ]]; then
    uv run pytest "$pytest_dir" "${extra_args[@]}" -v 2>&1 | tee "$log_file"
  else
    uv run pytest "$pytest_dir" -v 2>&1 | tee "$log_file"
  fi
  local code="${PIPESTATUS[0]}"
  set -e

  _RESULTS+=("${stem}:${code}")
  echo ""
  echo "   ${label}: $( [ "$code" -eq 0 ] && echo 'PASSED ✓' || echo 'FAILED ✗' )"
}

_integration_reminder() {
  echo ""
  echo "  IMPORTANT: Integration tests run against a frozen database snapshot."
  echo "  Artifact IDs are pinned to a specific build."
  echo "  If you rebuilt the DB, IDs will have drifted and tests will fail."
  echo "  Restore the frozen snapshot or update IDs first."
  echo "  See: tests/integration/HOWTORUN.md"
  echo ""
}

_final_exit_code() {
  local code=0
  for entry in "${_RESULTS[@]}"; do
    [[ "${entry##*:}" -ne 0 ]] && code=1
  done
  echo "$code"
}

# ── Mode selection ────────────────────────────────────────────────────────────
MODE="${1:-}"

case "$MODE" in

  # ── Unit only ─────────────────────────────────────────────────────────────
  --unit)
    _header "Unit tests — no server, no DB, no API key required"
    _run_suite "unit" "Unit tests" "tests/unit/"
    ;;

  # ── Integration only ──────────────────────────────────────────────────────
  --integration)
    _header "Integration tests — frozen DB snapshot required"
    _integration_reminder
    _run_suite "integration" "Integration tests" "tests/integration/"
    ;;

  # ── E2E fast (default) ────────────────────────────────────────────────────
  "")
    _header "E2E fast — no LLM calls"
    _run_suite "e2e_fast" "E2E fast" "tests/e2e/" -m "not llm_cost"
    ;;

  # ── E2E full ──────────────────────────────────────────────────────────────
  --full_e2e)
    _header "E2E full — includes @llm_cost tests (API costs apply)"
    _run_suite "e2e_full" "E2E full" "tests/e2e/"
    ;;

  # ── All suites ────────────────────────────────────────────────────────────
  --all)
    _header "All suites — unit + integration + e2e_fast + e2e_full (API costs apply)"
    echo ""
    echo "  Prerequisites: docker running, frozen DB restored, server running, OPENAI_API_KEY set"

    _integration_reminder

    _run_suite "unit"        "Unit tests"  "tests/unit/"
    _run_suite "integration" "Integration" "tests/integration/"
    _run_suite "e2e_fast"    "E2E fast"    "tests/e2e/"  -m "not llm_cost"
    _run_suite "e2e_full"    "E2E full"    "tests/e2e/"

    echo ""
    echo "══════════════════════════════════════════════════════════"
    echo "  All-suites summary — ${TIMESTAMP}"
    echo "══════════════════════════════════════════════════════════"
    for entry in "${_RESULTS[@]}"; do
      local_stem="${entry%%:*}"
      local_code="${entry##*:}"
      local_result="$( [ "$local_code" -eq 0 ] && echo 'PASSED ✓' || echo 'FAILED ✗' )"
      printf "  %-20s %s   →  %s\n" "$local_stem" "$local_result" "${RUN_DIR}/${local_stem}.log"
    done
    echo "══════════════════════════════════════════════════════════"
    echo ""
    exit "$(_final_exit_code)"
    ;;

  *)
    echo "Unknown flag: $MODE"
    echo "Usage: bash .localdev/run_tests.sh [--unit | --integration | --full_e2e | --all]"
    exit 1
    ;;
esac

# ── Single-suite footer ───────────────────────────────────────────────────────
FINAL_CODE="$(_final_exit_code)"
echo ""
echo "══════════════════════════════════════════════════════════"
echo "  Run:    ${TIMESTAMP}"
echo "  Mode:   ${MODE:-default (e2e_fast)}"
echo "  Result: $( [ "$FINAL_CODE" -eq 0 ] && echo 'PASSED ✓' || echo 'FAILED ✗' )"
echo "  Log:    ${RUN_DIR}/${_RESULTS[0]%%:*}.log"
echo "══════════════════════════════════════════════════════════"
echo ""

exit "$FINAL_CODE"
