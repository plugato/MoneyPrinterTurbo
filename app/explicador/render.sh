#!/bin/bash
# Renderiza todas as cenas de um explicativo no Blender (host, GPU).
# Uso: render.sh <pasta> <script_cenas.py>
set -e
P=$(cd "$(dirname "$0")/../.." && pwd); D=$1; S=$2
for c in $(python3 -c "import json;print(' '.join(x['id'] for x in json.load(open('$D/roteiro.json'))['cenas']))"); do
  dur=$(python3 -c "import json;print(round(json.load(open('$D/tempos.json'))['$c']+0.4,2))")
  n=$(python3 -c "print(int(round($dur*30)))")
  have=$(ls "$D/quadros/$c" 2>/dev/null | wc -l)
  if [ "$have" -ge "$n" ]; then echo "$c pronto"; continue; fi
  echo "$c: $dur s ($n quadros) $(date +%T)"
  flatpak run --env=EXPLICADOR_FONT=$P/resource/fonts/BeVietnamPro-Bold.ttf org.blender.Blender -b --factory-startup \
    -P "$S" -- "$c" "$dur" "$D/quadros/$c" 2>&1 | grep -iE "error|traceback" || true
done
echo "FIM $(date +%T)"
