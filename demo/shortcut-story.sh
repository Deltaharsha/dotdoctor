#!/usr/bin/env bash
# The dotdoctor shortcut story, end to end, in a throwaway sandbox:
#   save a baseline -> a dotfiles change makes SUPER+E launch two apps ->
#   compare and find the extra action -> undo the change -> compare again.
#
# Everything happens in a temporary directory with a fake hyprctl
# (tests/fake_hyprctl.py). Your real desktop and config are never touched.
#
#   demo/shortcut-story.sh           run straight through
#   demo/shortcut-story.sh --pause   wait for Enter between steps (screencasts)
set -euo pipefail

repo=$(cd "$(dirname "$0")/.." && pwd)
python=$(command -v python3)
pause=false
[[ ${1:-} == --pause ]] && pause=true

sandbox=$(mktemp -d -t dotdoctor-story-XXXXXX)
trap 'rm -rf "$sandbox"' EXIT
home=$sandbox/home
bin=$sandbox/bin
state=$sandbox/hyprland
mkdir -p "$home/.config/hypr" "$home/.local/share/omarchy/default/hypr" "$bin" "$state"

# Programs that "exist" in the sandbox, plus the fake hyprctl.
for prog in nautilus thunar firefox; do printf '#!/bin/sh\n' > "$bin/$prog"; done
printf '#!/bin/sh\nexec "%s" -I "%s" "$@"\n' "$python" "$repo/tests/fake_hyprctl.py" > "$bin/hyprctl"
chmod +x "$bin"/*

cat > "$home/.local/share/omarchy/default/hypr/bindings.lua" <<'LUA'
o.bind("SUPER + E", "File manager", "nautilus --new-window")
o.bind("SUPER + B", "Browser", { omarchy = "browser" })
LUA
bindings=$home/.config/hypr/bindings.lua
cat > "$bindings" <<'LUA'
-- My own shortcuts
o.bind("SUPER + SHIFT + F", "Firefox", "firefox")
LUA
cp "$bindings" "$sandbox/bindings.orig"

# What Hyprland 0.56 reports for these bindings, before and after the change.
"$python" -I - "$sandbox" <<'PY'
import json, sys
from pathlib import Path
out = Path(sys.argv[1])
def bind(mods, key, desc, ref):
    return {"locked": False, "mouse": False, "release": False, "repeat": False, "longPress": False,
            "non_consuming": False, "auto_consuming": False, "has_description": True,
            "modmask": mods, "submap": "", "submap_universal": "false", "key": key, "keycode": 0,
            "catch_all": False, "description": desc, "allow_input_capture": False,
            "dispatcher": "__lua", "arg": str(ref)}
before = [bind(64, "E", "File manager", 11), bind(64, "B", "Browser", 12), bind(65, "F", "Firefox", 13)]
after = before + [bind(64, "E", "Thunar", 14)]
(out / "live-before.json").write_text(json.dumps(before))
(out / "live-after.json").write_text(json.dumps(after))
PY
reload() { cp "$sandbox/live-$1.json" "$state/binds.out"; }
reload before

step() {
  printf '\n\033[1;36m# %s\033[0m\n' "$1"
  if $pause; then read -r -p "" _; fi
}
dotdoctor() {
  printf '\033[1m$ ./dotdoctor.py %s\033[0m\n' "$*"
  local status=0
  (cd "$sandbox" && env HOME="$home" PATH="$bin" FAKE_HYPRCTL_DIR="$state" \
     OMARCHY_PATH="$home/.local/share/omarchy" "$python" -I "$repo/dotdoctor.py" "$@") || status=$?
  printf '\033[2m[exit %s]\033[0m\n' "$status"
}

step "1. Everything works. Save a baseline of the live shortcuts."
dotdoctor --snapshot before.json

step "2. A dotfiles change adds a line to ~/.config/hypr/bindings.lua (Hyprland reloads)."
echo 'o.bind("SUPER + E", "Thunar", "thunar")' >> "$bindings"
printf '+ %s\n' "$(tail -n 1 "$bindings")"
reload after

step "3. SUPER + E now opens two apps. What changed, and where should I look?"
dotdoctor --compare before.json

step "4. Undo your own line (Hyprland reloads), then verify."
cp "$sandbox/bindings.orig" "$bindings"
reload before
dotdoctor --compare before.json
