"""A stand-in for hyprctl, driven by files in $FAKE_HYPRCTL_DIR.

For `hyprctl <command> ...` it prints <command>.out to stdout and <command>.err
to stderr, exits with the number in <command>.rc (default 0), and first sleeps
for the seconds in <command>.sleep if that file exists. With no .out file it
prints nothing, like a Hyprland that has no config errors.

Tests install it on PATH as `hyprctl`; demo/shortcut-story.sh uses it too.
"""
import os
import sys
import time
from pathlib import Path

state = Path(os.environ["FAKE_HYPRCTL_DIR"])
command = sys.argv[1] if len(sys.argv) > 1 else ""

def read(suffix):
    path = state / f"{command}.{suffix}"
    return path.read_text(encoding="utf-8") if path.exists() else None

if read("sleep"):
    time.sleep(float(read("sleep")))
sys.stdout.write(read("out") or "")
sys.stderr.write(read("err") or "")
sys.exit(int(read("rc") or 0))
