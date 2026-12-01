#!/bin/bash
# scripts/run-evals.sh
# Runs the evals/ suite against the AI CLI specified in project.config.md
# Usage (from the project root): bash dbv-specs-ops/scripts/run-evals.sh
#   (in the framework repository:      bash scripts/run-evals.sh)
# Manual override: AI_CLI="gemini -p" bash dbv-specs-ops/scripts/run-evals.sh

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FRAMEWORK_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
CONFIG_FILE="$FRAMEWORK_DIR/project.config.md"
EVALS_DIR="$FRAMEWORK_DIR/evals"

if ! command -v jq >/dev/null 2>&1; then
  echo "❌ 'jq' (https://jqlang.github.io/jq/) is missing. Please install it so that you can read the evals."
  exit 1
fi

# 1. Determinar qué CLI usar: variable de entorno > project.config.md > error
if [ -z "$AI_CLI" ] && [ -f "$CONFIG_FILE" ]; then
  RAW_CLI=$(grep -i -m1 "Non-interactive CLI:" "$CONFIG_FILE" | sed 's/.*Non-interactive CLI:[[:space:]]*//' | tr -d '\r')
  # Lista blanca: el valor COMPLETO debe ser "<cli conocido> -p". Así se descartan los
  # placeholders (claude -p | gemini -p, <...>, [...]) y cualquier metacaracter de shell,
  # porque el valor acaba dentro de un eval.
  if [[ "$RAW_CLI" =~ ^(claude|gemini|copilot|cursor)[A-Za-z0-9._-]*\ -p$ ]]; then
    AI_CLI="$RAW_CLI"
  fi
fi

if [ -z "$AI_CLI" ]; then
  echo "❌ The AI CLI has not been defined. It reports 'Non-interactive CLI: claude -p' (or gemini -p, copilot -p, cursor-agent -p)"
  echo "   in $CONFIG_FILE, or export AI_CLI, e.g.: export AI_CLI='claude -p'"
  exit 1
fi

echo "🤖 Using: $AI_CLI"
echo "---"

LOG_FILE="$(mktemp)"
trap 'rm -f "$LOG_FILE"' EXIT

TOTAL=0
PASSED=0
INCONCLUSIVE=0
FAILED=0

for eval_file in "$EVALS_DIR"/*.json; do
  [ -e "$eval_file" ] || continue
  TOTAL=$((TOTAL+1))
  name=$(jq -r '.name' "$eval_file")
  prompt=$(jq -r '.prompt' "$eval_file")
  target=$(jq -r '.check_target' "$eval_file")
  pattern=$(jq -r '.check_pattern' "$eval_file")

  echo "▶ $name"

  # The file to be checked is searched for as is (project with the framework in the root directory) and, if it does not exist,
  # within the framework folder (project with isolation in dbv-specs-ops/).
  TARGET_PATH="$target"
  if [ ! -f "$TARGET_PATH" ] && [ -f "$FRAMEWORK_DIR/$target" ]; then
    TARGET_PATH="$FRAMEWORK_DIR/$target"
  fi

  # An eval is only conclusive if the pattern was NOT already in the file before running the CLI;
  # otherwise, it would run even if the AI did nothing.
  if [ -z "${EVALS_ALLOW_STALE:-}" ] && [ -f "$TARGET_PATH" ] && grep -qE "$pattern" "$TARGET_PATH"; then
    echo "  ⚠️  INCONCLUSO — the pattern was already in $target before running the CLI."
    echo "     Restore the file (or use a clean copy) and run again; EVALS_ALLOW_STALE=1 will ignore this."
    INCONCLUSIVE=$((INCONCLUSIVE+1))
    FAILED=$((FAILED+1))
    continue
  fi

  # Run the prompt in non-interactive mode against the configured CLI
  eval "$AI_CLI \"\$prompt\"" > "$LOG_FILE" 2>&1 || true

  if [ -f "$TARGET_PATH" ] && grep -qE "$pattern" "$TARGET_PATH"; then
    echo "  ✅ PASA"
    PASSED=$((PASSED+1))
  else
    echo "  ❌ ERROR — the expected pattern was not found in $target"
    FAILED=$((FAILED+1))
  fi
done

echo "---"
# Comparison of results across runs: a change to MASTER_PROMPT.md, the graph or the commands should not
# reduce the number of successful evaluations (see evals/README.md). Unfinished evaluations do not count 
# towards the total: they are repeated.
echo "📊 Result: $PASSED/$TOTAL passed ($((FAILED-INCONCLUSIVE)) failed, $INCONCLUSIVE unfinished)"
if [ "$FAILED" -gt 0 ]; then
  echo "❌ $FAILED eval(s) failed"
  exit 1
else
  echo "✅ All evals passed"
fi
