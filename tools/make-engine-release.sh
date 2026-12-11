#!/usr/bin/env bash
# Makes the files of an optic-retro-engine release in engine/release/:
#   retroarch-<ver>.gz          our minimal RetroArch (built by tools/build-retroarch.sh)
#   <core>_libretro.so.gz       each emulator in app/data/systems.tsv, from libretro's aarch64 buildbot
#   engine.json                 what's there: file, size, sha256 (the app checks every download)
#   games.json                  the Get games list (tools/make-games-json.py)
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=engine/release; DL=engine/dl
mkdir -p "$OUT" "$DL"
RA=${RA:-$HOME/.cache/optic-retro/RetroArch/retroarch.stripped}
RAVER=${RAVER:-1.22.2}
BOT=https://buildbot.libretro.com/nightly/linux/aarch64/latest
gzip -9nc "$RA" > "$OUT/retroarch-$RAVER.gz"
for c in $(tail -n +2 app/data/systems.tsv | cut -f6 | sort -u); do
  [[ -s "$OUT/${c}_libretro.so.gz" ]] && continue
  if curl -sfL -o "$DL/$c.zip" "$BOT/${c}_libretro.so.zip"; then
    unzip -p "$DL/$c.zip" "${c}_libretro.so" | gzip -9n > "$OUT/${c}_libretro.so.gz"
    echo "core $c"
  else
    echo "no core $c on the buildbot" >&2
  fi
done
[[ -s engine/games.json ]] && cp engine/games.json "$OUT/games.json"
python3 - "$OUT" "$RAVER" <<'PY'
import hashlib, json, os, sys
out, ver = sys.argv[1], sys.argv[2]
def ent(f):
    p = os.path.join(out, f)
    return {"file": f, "size": os.path.getsize(p), "sha256": hashlib.sha256(open(p, "rb").read()).hexdigest()}
idx = {"version": ver, "retroarch": ent(f"retroarch-{ver}.gz"), "cores": {}}
for f in sorted(os.listdir(out)):
    if f.endswith("_libretro.so.gz"):
        idx["cores"][f[:-len("_libretro.so.gz")]] = ent(f)
json.dump(idx, open(os.path.join(out, "engine.json"), "w"), indent=1)
print(len(idx["cores"]), "cores,", sum(e["size"] for e in idx["cores"].values()) // 1000000, "MB")
PY
