#!/bin/bash
# NurArm OS — gera as previews visuais e salva em docs/previews/
set -e
# B13: caminho relativo ao repo (sem caminho pessoal absoluto).
BASE="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${NURA_PREVIEWS_OUT:-$BASE/docs/previews}"
mkdir -p "$OUT"
# B12: previews intermediarias em diretorio privado 0700 (nada de
# /tmp/nura-*.png previsivel seguindo symlink pre-plantado).
WORK="$(mktemp -d)"
chmod 700 "$WORK"
trap 'rm -rf "$WORK"' EXIT
export NURA_PREVIEW_DIR="$WORK"
cd "$BASE/tools"
python3 preview.py      --out "$OUT/01-area-de-trabalho.png" --bench 10
python3 preview_apps.py
for t in neon dark minimal gamer; do
  [ -f "$WORK/nura-theme-$t.png" ] && cp "$WORK/nura-theme-$t.png" "$OUT/03-tema-$t.png"
done
cp "$WORK/nura-app-terminal.png" "$OUT/02-nura-terminal.png" 2>/dev/null || true
cp "$WORK/nura-start.png"       "$OUT/04-nura-start.png"     2>/dev/null || true
echo "previews em: $OUT"
ls -la "$OUT"
