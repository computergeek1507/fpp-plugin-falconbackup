#!/bin/bash
set -e
# Nothing to build: plain Python 3 (standard library only).
BASEDIR=$(cd "$(dirname "$0")/.." && pwd)
chmod +x "$BASEDIR/scripts/falconbackup.py"

MEDIA=${MEDIADIR:-/home/fpp/media}
mkdir -p "$MEDIA/plugindata/fpp-plugin-falconbackup"
chown -R fpp:fpp "$MEDIA/plugindata/fpp-plugin-falconbackup" 2>/dev/null || true
