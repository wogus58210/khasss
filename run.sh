#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
exec "${SEROTYPER_RUNTIME:-$PWD/runtime}/stf/bin/python" -m serotyper.app "$@"
