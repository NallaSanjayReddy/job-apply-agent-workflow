#!/usr/bin/env bash
# One-command zero-touch macOS / Linux bootstrap for job-apply-agent-workflow.
# Usage:
#   ./bootstrap.sh
#   ./bootstrap.sh --run-live-test
#   ./bootstrap.sh --skip-browser

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${REPO_ROOT}/.venv"
VENV_PY="${VENV_DIR}/bin/python"

SKIP_BROWSER=0
SKIP_PLUGIN=0
SKIP_TESTS=0
RUN_LIVE_TEST=0

for arg in "$@"; do
  case "$arg" in
    --skip-browser) SKIP_BROWSER=1 ;;
    --skip-plugin)  SKIP_PLUGIN=1 ;;
    --skip-tests)   SKIP_TESTS=1 ;;
    --run-live-test) RUN_LIVE_TEST=1 ;;
    *) echo "Unknown flag: $arg" >&2; exit 2 ;;
  esac
done

echo "============================================================"
echo "  job-apply-agent-workflow :: Personal PC One-Command Setup"
echo "============================================================"

PYTHON_BIN=""
for cand in python3.13 python3.12 python3.11 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
      PYTHON_BIN="$cand"
      break
    fi
  fi
done

if [[ -z "$PYTHON_BIN" ]]; then
  echo "ERROR: Python 3.11+ is required. Install Python 3.11+ and re-run ./bootstrap.sh." >&2
  exit 1
fi
echo "[1/4] Found Python: $("$PYTHON_BIN" --version) ($(command -v "$PYTHON_BIN"))"

if [[ ! -x "$VENV_PY" ]]; then
  echo "[2/4] Creating isolated virtual environment at .venv..."
  "$PYTHON_BIN" -m venv "$VENV_DIR"
else
  echo "[2/4] Reusing existing virtual environment at .venv"
fi

SETUP_ARGS=("${REPO_ROOT}/scripts/setup.py")
[[ "$SKIP_PLUGIN" -eq 0 ]] && SETUP_ARGS+=("--install-plugin")
[[ "$SKIP_BROWSER" -eq 0 ]] && SETUP_ARGS+=("--install-browser")

echo "[3/4] Running setup.py..."
"$VENV_PY" "${SETUP_ARGS[@]}"

if [[ "$SKIP_TESTS" -eq 0 ]]; then
  echo "[4/4] Running unit tests, mock-ATS E2E tests, and doctor check..."
  "$VENV_PY" "${REPO_ROOT}/tests/test_pipeline.py"
  "$VENV_PY" "${REPO_ROOT}/tests/test_e2e_validation.py"
  if [[ "$RUN_LIVE_TEST" -eq 1 && "$SKIP_BROWSER" -eq 0 ]]; then
    "$VENV_PY" "${REPO_ROOT}/tests/test_e2e_validation.py" --live-browser
  fi
fi

DOC_ARGS=("${REPO_ROOT}/scripts/doctor.py")
[[ "$SKIP_BROWSER" -eq 0 ]] && DOC_ARGS+=("--check-chrome")
"$VENV_PY" "${DOC_ARGS[@]}"

echo ""
echo "Bootstrap complete! Next:"
echo "  1. Drop your resume (.docx/.pdf) into ./resume/ and edit ./config/candidate_profile.json (git-ignored)."
echo "  2. Run Google Jobs Chrome search + direct portals (safe dry-run):"
echo "       ./.venv/bin/python scripts/run_pipeline.py --source all --min-score 70 --mode dry-run --max-apply 10"
echo "  3. Auto-apply to top HIGH matches in Chrome (DevTools + Gmail OTP + Auto-Submit):"
echo "       ./.venv/bin/python scripts/04_prepare_and_autofill.py --mode auto-apply --max-apply 5"
echo "  4. Full personal-PC guide: PERSONAL_PC_SETUP.md"
