#!/usr/bin/env bash
# Global Issue Scanner - Pipeline Runner
# Intended for cron: runs the full pipeline every 6 hours.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

cd "$PROJECT_DIR"

# Load .env if present
if [ -f .env ]; then
    set -a
    source .env
    set +a
fi

# Run pipeline
python -m src.main 2>&1 | tee -a logs/cron_$(date +%Y%m%d).log

echo "[$(date -Iseconds)] Pipeline run completed" >> logs/cron_runs.log
