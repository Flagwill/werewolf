#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
if [[ -n "${CONDA_PREFIX:-}" && "${CONDA_DEFAULT_ENV:-}" == "ai-werewolf" ]]; then
  exec python -m werewolf serve "$@"
elif command -v conda >/dev/null 2>&1; then
  exec conda run --no-capture-output -n ai-werewolf python -m werewolf serve "$@"
else
  exec python3 -m werewolf serve "$@"
fi
