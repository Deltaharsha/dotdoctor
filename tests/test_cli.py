"""Integration tests: run the real CLI against a temporary home and a fake hyprctl.

Nothing here reads or changes your real desktop. Run with:
    python3 -m unittest discover -s tests -v
"""
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from itertools import count
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CLI = REPO / "dotdoctor.py"
FAKE = REPO / "tests" / "fake_hyprctl.py"
_ref = count(10)


def bind(key="E", mods=64, desc="Files", dispatcher="__lua", arg=None, submap="",
         release=False, mouse=False, long_press=False, keycode=0, catch_all=False):
    """One row shaped like `hyprctl binds -j` from Hyprland 0.56."""
    if arg is None:
        arg = str(next(_ref)) if dispatcher == "__lua" else ""
    return {"locked": False, "mouse": mouse, "release": release, "repeat": False,
            "longPress": long_press, "non_consuming": False, "auto_consuming": False,
            "has_description": bool(desc), "modmask": mods, "submap": submap,
            "submap_universal": "false", "key": key, "keycode": keycode,
            "catch_all": catch_all, "description": desc, "allow_input_capture": False,
            "dispatcher": dispatcher, "arg": arg}


class CLITestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.hypr = self.home / ".config" / "hypr"
        self.hypr.mkdir(parents=True)
        self.omarchy = self.root / "omarchy"
        self.state = self.root / "hyprctl-state"
        self.state.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.install_hyprctl()
        self.env = dict(os.environ, HOME=str(self.home), PATH=str(self.bin),
                        OMARCHY_PATH=str(self.omarchy), FAKE_HYPRCTL_DIR=str(self.state),
                        DOTDOCTOR_TIMEOUT="1", PYTHONIOENCODING="utf-8")
        self.env.pop("NO_COLOR", None)
        self.config("bindings.lua", "-- my shortcuts\n")
        self.set_binds([])

    # fixtures -------------------------------------------------------------
    def install_hyprctl(self):
        self.program("hyprctl", f'exec {shlex.quote(sys.executable)} -I {shlex.quote(str(FAKE))} "$@"')

    def program(self, name, body=""):
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def config(self, name, text, root=None):
        path = (root or self.hypr) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def hyprctl(self, command, out=None, err=None, rc=None, sleep=None):
        for suffix, value in (("out", out), ("err", err), ("rc", rc), ("sleep", sleep)):
            path = self.state / f"{command}.{suffix}"
            if value is None:
                path.unlink(missing_ok=True)
            else:
                path.write_text(str(value))

    def set_binds(self, rows):
        self.hyprctl("binds", out=rows if isinstance(rows, str) else json.dumps(rows))

    def fail_hyprland(self, rc=1, err="", out=""):
        for command in ("binds", "configerrors"):
            self.hyprctl(command, out=out, err=err, rc=rc)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-I", str(CLI), *map(str, args)], env=self.env,
                              cwd=self.root, text=True, capture_output=True, timeout=60)

    def assertExit(self, result, code):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)


class ScanTests(CLITestCase):
    def test_healthy_session_is_a_complete_clean_scan(self):
        self.set_binds([bind("E", desc="Files"), bind("B", desc="Browser")])
        result = self.cli()
        self.assertExit(result, 0)
        self.assertIn("All 5 checks completed", result.stdout)
        self.assertIn("2 bindings read", result.stdout)
        self.assertIn("No problems found", result.stdout)

    def test_valid_empty_bindings_are_a_complete_scan(self):
        result = self.cli()
        self.assertExit(result, 0)
        self.assertIn("0 bindings read", result.stdout)
        self.assertIn("All 5 checks completed", result.stdout)

    def test_demo(self):
        result = self.cli("--demo")
        self.assertExit(result, 1)
        out = result.stdout
        self.assertIn("SUPER + E runs 2 actions, in this order", out)
        self.assertIn("match: ~/.config/hypr/bindings.lua:2", out)
        self.assertIn("(Omarchy default)", out)
        self.assertIn("SUPER + SHIFT + W appears to run 'waypaper', which isn't installed", out)
        self.assertIn("1 left undecided", out)
        self.assertIn("All 5 checks completed. Found 1 error, 3 warnings, 3 notes.", out)

    def test_failed_hyprctl_is_never_reported_as_healthy(self):
        # The original bug: nonzero exit, error on stderr, empty stdout -> "All healthy", exit 0.
        self.fail_hyprland(rc=1, err="HYPRLAND_INSTANCE_SIGNATURE not set! (is hyprland running?)\n")
        (self.home / ".config" / "lost").symlink_to(self.home / "missing")
        result = self.cli()
        self.assertExit(result, 3)
        self.assertNotIn("No problems found", result.stdout)
        self.assertNotIn("healthy", result.stdout.lower())
        self.assertIn("Broken symlink: ~/.config/lost", result.stdout)  # offline check still ran
        self.assertIn("not checked: not inside a Hyprland session", result.stdout)
        self.assertIn("Scan incomplete: 3 of 5 checks", result.stdout)

    def test_hyprctl_error_on_stdout_is_not_a_config_error(self):
        # Real hyprctl prints this to stdout. The original reported it as a config error.
        self.fail_hyprland(rc=1, out="HYPRLAND_INSTANCE_SIGNATURE not set! (is hyprland running?)\n")
        result = self.cli()
        self.assertExit(result, 3)
        self.assertNotIn("ERROR", result.stdout)

    def test_errors_take_precedence_over_an_incomplete_scan(self):
        self.hyprctl("configerrors", out="/x/hyprland.lua:3: unexpected symbol\n")
        self.hyprctl("binds", rc=4, out="Couldn't connect to /run/user/1000/hypr/x/.socket.sock. (4)\n")
        result = self.cli()
        self.assertExit(result, 1)
        self.assertIn("Hyprland config error", result.stdout)
        self.assertIn("Scan incomplete", result.stdout)

    def test_each_live_failure_is_explained(self):
        cases = {
            "missing executable": (lambda: (self.bin / "hyprctl").unlink(),
                                   "hyprctl isn't installed or isn't on PATH"),
            "disconnected session": (lambda: self.fail_hyprland(rc=4, out="Couldn't connect to x (4)\n"),
                                     "couldn't connect to Hyprland"),
            "timeout": (lambda: self.hyprctl("binds", sleep=3), "didn't answer within 1 s"),
            "nonzero exit": (lambda: self.hyprctl("binds", rc=7, err="boom\n"),
                             "exited with status 7: boom"),
            "invalid JSON": (lambda: self.set_binds("[{"), "aren't valid JSON"),
            "not a list": (lambda: self.set_binds('{"binds": []}'), "unexpected shape"),
            "missing field": (lambda: self.set_binds([{}]), "binding 1 has an unexpected 'modmask' field"),
            "wrong type": (lambda: self.set_binds([dict(bind(), modmask="64")]),
                           "unexpected 'modmask' field"),
        }
        for name, (breakage, reason) in cases.items():
            with self.subTest(name):
                self.install_hyprctl()
                self.fail_hyprland(rc=None, out=None)
                self.set_binds([])
                breakage()
                result = self.cli()
                self.assertExit(result, 3)
                self.assertIn(reason, result.stdout)
                self.assertIn("✔ Broken symlinks", result.stdout)
                self.assertNotIn("No problems found", result.stdout)

    @unittest.skipIf(os.geteuid() == 0, "root can read anything")
    def test_inaccessible_config_paths_make_a_partial_scan(self):
        private = self.home / ".config" / "private"
        private.mkdir()
        private.chmod(0)
        self.addCleanup(private.chmod, 0o700)
        locked = self.config("secret.lua", 'o.bind("SUPER + X", "X", "x")\n')
        locked.chmod(0)
        result = self.cli()
        self.assertExit(result, 3)
        self.assertIn("partly checked: couldn't read ~/.config/private (Permission denied)", result.stdout)
        self.assertIn("couldn't read ~/.config/hypr/secret.lua (Permission denied)", result.stdout)

    def test_missing_config_directory_is_reported(self):
        for path in sorted(self.home.rglob("*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
        result = self.cli()
        self.assertExit(result, 3)
        self.assertIn("not checked: ~/.config doesn't exist", result.stdout)


class ShortcutTests(CLITestCase):
    def test_chains_are_notes_and_trigger_types_stay_distinct(self):
        self.set_binds([
            bind("E", desc="Files"), bind("E", desc="Terminal"),
            bind("E", desc="On release", release=True),
            bind("E", desc="Held", long_press=True),
            bind("E", desc="In resize", submap="resize"),
            bind("mouse:272", desc="Move window", mouse=True),
            bind("mouse:272", desc="Move window", mouse=True),
        ])
        result = self.cli()
        self.assertExit(result, 0)  # a chain alone is not a problem
        out = result.stdout
        self.assertIn("SUPER + E runs 2 actions, in this order\n  1. Files", out)
        self.assertIn("  2. Terminal", out)
        self.assertNotIn("WARN", out)
        self.assertNotIn("On release", out)  # different event: not part of the chain
        self.assertIn("SUPER + mouse:272  (mouse) runs 2 actions", out)
        self.assertIn("2. Move window   (same description as #1)", out)

    def test_bindings_without_a_key_name_are_not_grouped(self):
        # Hyprland 0.56 reports `SUPER + code:20` in a Lua config as key "", keycode 0.
        self.set_binds([bind("", desc="Expand window left"), bind("", desc="Workspace 1")])
        result = self.cli()
        self.assertExit(result, 0)
        self.assertNotIn("runs 2 actions", result.stdout)
        self.assertIn("2 without a reported key name were not checked for overlaps", result.stdout)

    def test_source_matches_single_ambiguous_and_none(self):
        self.config("bindings.lua", 'o.bind("SUPER + E", "Files", "files")\n'
                                    'o.bind("SUPER + E", "Editor", "editor")\n')
        self.config("extra.lua", '-- o.bind("SUPER + E", "Editor", "commented out")\n'
                                 'o.rebind("SUPER + E", "Editor", "editor --new")\n')
        self.set_binds([bind("E", desc="Files"), bind("E", desc="Editor"), bind("E", desc="Mystery")])
        out = self.cli().stdout
        self.assertIn("1. Files\n       match: ~/.config/hypr/bindings.lua:1\n", out)
        self.assertIn("2 possible matches, can't tell which is active:\n"
                      "         ~/.config/hypr/bindings.lua:2\n         ~/.config/hypr/extra.lua:2", out)
        self.assertIn("no matching definition found. Try:  grep -rnF -- Mystery ~/.config/hypr", out)

    def test_classic_config_lines_match_with_variables_and_submaps(self):
        self.config("hyprland.conf", "$mod = SUPER\n"
                                     "bind = $mod, T, exec, kitty  # terminal\n"
                                     "bind = $mod, T, exec, firefox\n"
                                     "submap = resize\n"
                                     "binde = , L, resizeactive, 10 0\n"
                                     "submap = reset\n")
        self.program("kitty")
        self.program("firefox")
        self.set_binds([bind("T", dispatcher="exec", arg="kitty", desc=""),
                        bind("T", dispatcher="exec", arg="firefox", desc=""),
                        bind("L", mods=0, dispatcher="resizeactive", arg="10 0", desc="", submap="resize"),
                        bind("L", mods=0, dispatcher="resizeactive", arg="10 0", desc="", submap="resize")])
        out = self.cli().stdout
        self.assertIn("1. exec kitty\n       match: ~/.config/hypr/hyprland.conf:2", out)
        self.assertIn("2. exec firefox\n       match: ~/.config/hypr/hyprland.conf:3", out)
        self.assertIn("L  (submap resize) runs 2 actions", out)
        self.assertIn("2. resizeactive 10 0   (identical to #1)", out)
        self.assertIn("match: ~/.config/hypr/hyprland.conf:5", out)

    def test_omarchy_override_hint_only_for_known_lua_formats(self):
        self.config("bindings.lua", 'o.bind("SUPER + E", "File manager", "nautilus")\n',
                    root=self.omarchy / "default" / "hypr")
        self.config("bindings.lua", 'o.bind("SUPER + E", "Thunar", "thunar")\n')
        self.set_binds([bind("E", desc="File manager"), bind("E", desc="Thunar")])
        self.assertIn('hl.unbind("SUPER + E")', self.cli().stdout)

        self.config("bindings.lua", "-- nothing\n")
        self.assertNotIn("hl.unbind", self.cli().stdout)  # unknown source: no Lua advice

    def test_missing_and_undecided_commands(self):
        self.program("nvim")
        self.config("bindings.lua",
                    'o.bind("SUPER + W", "Wallpaper", "waypaper --random")\n'
                    'o.bind("SUPER + N", "Editor", "nvim")\n'
                    'o.bind("SUPER + T", "Terminal", "$TERMINAL -e btop")\n'
                    'o.bind("SUPER + X", "Editor env", "EDITOR=nvim kate")\n'
                    'o.bind("SUPER + P", "Pipe", "grim - | wl-copy")\n'
                    'o.bind("SUPER + G", "Guarded", "lazydocker")\n')  # not live: not judged
        self.set_binds([bind("W", desc="Wallpaper"), bind("N", desc="Editor"),
                        bind("T", desc="Terminal"), bind("X", desc="Editor env"),
                        bind("P", desc="Pipe")])
        result = self.cli()
        self.assertExit(result, 0)  # warnings alone exit 0
        out = result.stdout
        self.assertIn("SUPER + W appears to run 'waypaper', which isn't installed\n"
                      "  SUPER + W  Wallpaper\n"
                      "      match: ~/.config/hypr/bindings.lua:1\n"
                      "      command inferred from config text", out)
        for name in ("nvim", "btop", "TERMINAL", "kate", "grim", "wl-copy", "lazydocker"):
            self.assertNotIn(f"'{name}'", out)
        self.assertIn("2 commands checked, 3 left undecided", out)

    def test_offline_missing_program_is_a_file_reference_with_unknown_status(self):
        # Follow-up (3): without Hyprland, a stale file is only a reference, not a broken shortcut.
        self.config("bindings.lua", 'o.bind("SUPER + E", "Files", "thunar")\n')
        self.config("old.lua", 'o.bind("SUPER + E", "Files", "obsolete-app --new")\n')
        self.program("thunar")
        self.fail_hyprland(rc=1, out="HYPRLAND_INSTANCE_SIGNATURE not set!\n")
        result = self.cli()
        self.assertExit(result, 3)
        out = result.stdout
        self.assertIn("ℹ INFO   'obsolete-app' isn't installed, and a shortcut definition refers to it\n"
                      "  SUPER + E  Files  (~/.config/hypr/old.lua:1)\n"
                      "  Active status unknown: Hyprland wasn't reachable, so this may be an unused "
                      "or stale file.\n"
                      "  next: Run dotdoctor inside your Hyprland session", out)
        self.assertNotIn("WARN", out)
        self.assertNotIn("Install", out)
        self.assertNotIn("which isn't installed", out)
        self.assertIn("◐ Shortcut commands       partly checked: 2 commands checked; references "
                      "found in files only, active status unknown", out)

    def test_live_exec_command_wins_over_a_stale_definition(self):
        # Follow-up (1): Hyprland runs thunar; a stale file with the same keys and description
        # still says obsolete-app. Judge what Hyprland reports, not the file.
        self.program("thunar")
        self.config("hyprland.conf", "bindd = SUPER, E, Files, exec, thunar\n")
        self.config("old.conf", "bindd = SUPER, E, Files, exec, obsolete-app\n")
        self.set_binds([bind("E", desc="Files", dispatcher="exec", arg="thunar")])
        result = self.cli()
        self.assertExit(result, 0)
        out = result.stdout
        self.assertNotIn("obsolete-app", out)
        self.assertNotIn("WARN", out)
        self.assertNotIn("ambiguous", out)
        self.assertIn("✔ Shortcut commands       1 command checked\n", out)

        # Same, with only the stale file left: still judged by the live command.
        (self.hypr / "hyprland.conf").unlink()
        out = self.cli().stdout
        self.assertNotIn("obsolete-app", out)
        self.assertIn("1 command checked", out)

    def test_live_exec_missing_program_without_any_source_file(self):
        # Follow-up (2): no file defines it, but Hyprland reports it, so it's a real finding.
        self.set_binds([bind("V", desc="Clipboard", dispatcher="exec", arg="cliphist-picker --menu")])
        result = self.cli()
        self.assertExit(result, 0)  # a warning alone exits 0
        out = result.stdout
        self.assertIn("▲ WARN   SUPER + V runs 'cliphist-picker', which isn't installed\n"
                      "  SUPER + V  Clipboard  (exec cliphist-picker --menu)\n"
                      "      no matching definition found. Try:  grep -rnF -- "
                      "'cliphist-picker --menu' ~/.config/hypr\n"
                      "  next: Install the program that provides 'cliphist-picker'", out)
        self.assertIn("✔ Shortcut commands       1 command checked\n", out)

    def test_live_exec_commands_are_classified_conservatively(self):
        self.program("kitty")
        self.set_binds([bind("T", desc="", dispatcher="exec", arg="kitty"),
                        bind("Y", desc="", dispatcher="execr", arg="$TERMINAL -e btop"),
                        bind("U", desc="", dispatcher="exec", arg="[float] pavucontrol"),
                        bind("I", desc="", dispatcher="exec", arg="~/bin/gone-script")])
        out = self.cli().stdout
        self.assertIn("SUPER + I runs '~/bin/gone-script', which isn't installed", out)
        self.assertNotIn("'pavucontrol'", out)
        self.assertNotIn("'btop'", out)
        self.assertIn("2 commands checked, 2 left undecided", out)


    def test_definitions_that_disagree_on_the_command_are_ambiguous_not_missing(self):
        # Review finding: two Lua definitions share keys and description but run different
        # commands. Only one supplies the live binding, and dotdoctor can't tell which.
        self.program("swww")
        self.config("bindings.lua", 'o.bind("SUPER + W", "Wallpaper", "swww img ~/wall.png")\n')
        self.config("old.lua", 'o.bind("SUPER + W", "Wallpaper", "waypaper --random")\n')
        self.set_binds([bind("W", desc="Wallpaper")])
        result = self.cli()
        self.assertExit(result, 0)
        out = result.stdout
        self.assertNotIn("WARN", out)
        self.assertNotIn("which isn't installed", out)
        self.assertIn("ℹ INFO   SUPER + W might run a program that isn't installed", out)
        self.assertIn("~/.config/hypr/bindings.lua:1  runs 'swww img ~/wall.png'  (installed)", out)
        self.assertIn("~/.config/hypr/old.lua:1  runs 'waypaper --random'  (NOT installed)", out)
        self.assertIn("0 commands checked, 1 ambiguous (matching definitions run different commands)", out)

    def test_ambiguity_with_a_non_literal_candidate_is_not_reported_missing(self):
        self.config("bindings.lua", 'o.bind("SUPER + W", "Wallpaper", "waypaper")\n'
                                    'o.bind("SUPER + W", "Wallpaper", { omarchy = "wallpaper" })\n')
        self.set_binds([bind("W", desc="Wallpaper")])
        out = self.cli().stdout
        self.assertNotIn("which isn't installed", out)
        self.assertIn("runs a non-literal action  (can't tell)", out)

    def test_candidates_that_agree_on_a_missing_program_are_still_reported(self):
        self.config("bindings.lua", 'o.bind("SUPER + W", "Wallpaper", "waypaper")\n')
        self.config("old.lua", 'o.bind("SUPER + W", "Wallpaper", "waypaper --random")\n')
        self.set_binds([bind("W", desc="Wallpaper")])
        out = self.cli().stdout
        self.assertIn("▲ WARN   SUPER + W appears to run 'waypaper', which isn't installed\n"
                      "  SUPER + W  Wallpaper\n"
                      "      possible match: ~/.config/hypr/bindings.lua:1\n"
                      "      possible match: ~/.config/hypr/old.lua:1\n"
                      "      command inferred from config text", out)
        self.assertIn("1 command checked", out)
        self.assertNotIn("ambiguous", out)


    def test_shared_description_never_overrides_a_different_observable_command(self):
        # Reproduced case 1: live `exec thunar` labelled "Files", and a stale classic line with
        # the same keys and description that runs obsolete-app. The stale file must never be
        # named as the source, in the overlap note, in --compare or in command diagnostics.
        self.program("thunar")
        self.program("nautilus")
        self.config("hyprland.conf", "bindd = SUPER, E, File manager, exec, nautilus\n"
                                     "bindd = SUPER, E, Files, exec, thunar\n")
        self.config("old.conf", "bindd = SUPER, E, Files, exec, obsolete-app\n")
        nautilus = bind("E", desc="File manager", dispatcher="exec", arg="nautilus")
        thunar = bind("E", desc="Files", dispatcher="exec", arg="thunar")
        self.set_binds([nautilus])
        self.assertExit(self.cli("--snapshot", "before.json"), 0)
        self.set_binds([nautilus, thunar])

        scan = self.cli()
        self.assertExit(scan, 0)
        self.assertIn("SUPER + E runs 2 actions, in this order\n"
                      "  1. File manager  (exec nautilus)\n"
                      "       match: ~/.config/hypr/hyprland.conf:1\n"
                      "  2. Files  (exec thunar)\n"
                      "       match: ~/.config/hypr/hyprland.conf:2\n", scan.stdout)
        compare = self.cli("--compare", "before.json")
        self.assertExit(compare, 1)
        self.assertIn("2. Files  (exec thunar)   ← added\n"
                      "               match: ~/.config/hypr/hyprland.conf:2\n", compare.stdout)
        for out in (scan.stdout, compare.stdout):
            self.assertNotIn("old.conf", out)
            self.assertNotIn("obsolete-app", out)
            self.assertNotIn("possible matches", out)

        # With only the stale line left, nothing matches: point at the command, not the file.
        (self.hypr / "hyprland.conf").write_text("bindd = SUPER, E, File manager, exec, nautilus\n")
        scan = self.cli().stdout
        self.assertIn("  2. Files  (exec thunar)\n"
                      "       no matching definition found. Try:  grep -rnF -- thunar ~/.config/hypr\n",
                      scan)
        self.assertNotIn("old.conf", scan)
        self.assertNotIn("WARN", scan)

    def test_opaque_lua_actions_ignore_classic_lines_and_qualify_inferred_commands(self):
        # Reproduced case 2: a live Lua "Files" binding. A stale classic line with the same keys
        # and description can't have produced it, so it must not be matched, judged or blamed.
        self.program("thunar")
        self.config("bindings.lua", 'o.bind("SUPER + E", "Files", "thunar")\n'
                                    'o.bind("SUPER + W", "Wallpaper", "waypaper")\n')
        self.config("old.conf", "bindd = SUPER, E, Files, exec, obsolete-app\n")
        self.set_binds([bind("E", desc="Files"), bind("E", desc="Thunar again"),
                        bind("W", desc="Wallpaper")])
        result = self.cli()
        self.assertExit(result, 0)
        out = result.stdout
        self.assertIn("  1. Files\n       match: ~/.config/hypr/bindings.lua:1\n", out)
        self.assertNotIn("old.conf", out)
        self.assertNotIn("obsolete-app", out)
        self.assertNotIn("ambiguous", out)
        # Even a single Lua candidate's command is an inference from text, and says so.
        self.assertIn("▲ WARN   SUPER + W appears to run 'waypaper', which isn't installed\n"
                      "  SUPER + W  Wallpaper\n"
                      "      match: ~/.config/hypr/bindings.lua:2\n"
                      "      command inferred from config text; Hyprland doesn't report commands "
                      "for Lua bindings\n"
                      "  next: If that's the definition Hyprland loaded, install the program that "
                      "provides 'waypaper', or change the shortcut.", out)
        self.assertIn("2 commands checked\n", out)


class SnapshotTests(CLITestCase):
    def test_snapshot_is_private_and_never_overwritten(self):
        self.set_binds([bind("E")])
        dest = self.root / "before.json"
        result = self.cli("--snapshot", dest)
        self.assertExit(result, 0)
        self.assertIn("Saved 1 live binding on 1 shortcut", result.stdout)
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)
        original = dest.read_bytes()

        self.set_binds([bind("E"), bind("B")])
        result = self.cli("--snapshot", dest)
        self.assertExit(result, 2)
        self.assertIn("already exists", result.stderr)
        self.assertEqual(dest.read_bytes(), original)

        link = self.root / "link.json"
        link.symlink_to(self.root / "nowhere.json")
        self.assertExit(self.cli("--snapshot", link), 2)
        self.assertFalse((self.root / "nowhere.json").exists())

        self.assertExit(self.cli("--snapshot", self.root / "no-such-dir" / "x.json"), 2)

    def test_zero_bindings_is_a_valid_baseline(self):
        dest = self.root / "empty.json"
        self.assertExit(self.cli("--snapshot", dest), 0)
        result = self.cli("--compare", dest)
        self.assertExit(result, 0)
        self.assertIn("No changes. All 0 live bindings match", result.stdout)

    def test_failed_or_malformed_bindings_never_create_a_snapshot(self):
        cases = {"session gone": dict(rc=1, err="HYPRLAND_INSTANCE_SIGNATURE not set!\n"),
                 "empty output": dict(out=""), "null": dict(out="null"),
                 "empty object": dict(out="[{}]"), "not JSON": dict(out="oops")}
        for name, response in cases.items():
            with self.subTest(name):
                self.hyprctl("binds", **{"out": None, "err": None, "rc": None, **response})
                dest = self.root / f"{name}.json"
                result = self.cli("--snapshot", dest)
                self.assertExit(result, 2)
                self.assertIn("Not saved", result.stderr)
                self.assertFalse(dest.exists())

    def test_compare_cannot_run_without_live_bindings(self):
        dest = self.root / "before.json"
        self.assertExit(self.cli("--snapshot", dest), 0)
        self.hyprctl("binds", rc=1, out="HYPRLAND_INSTANCE_SIGNATURE not set!\n")
        result = self.cli("--compare", dest)
        self.assertExit(result, 2)
        self.assertIn("Can't compare", result.stderr)

    def test_invalid_snapshots_are_rejected_clearly(self):
        good = self.root / "good.json"
        self.set_binds([bind("E")])
        self.assertExit(self.cli("--snapshot", good), 0)
        data = json.loads(good.read_text())
        entry = data["shortcuts"][0]
        cases = {
            "missing file": (None, "doesn't exist"),
            "not JSON": ("{nope", "isn't valid JSON"),
            "other JSON": ('{"hello": 1}', "isn't a dotdoctor shortcut snapshot"),
            "newer version": (dict(data, version=2), "uses snapshot version 2; this dotdoctor reads version 1. Update"),
            "no version": ({k: v for k, v in data.items() if k != "version"}, "uses snapshot version None"),
            "bad trigger": (dict(data, shortcuts=[dict(entry, trigger={"key": "E"})]), "shortcut 1 has an invalid trigger"),
            "bad modifier": (dict(data, shortcuts=[dict(entry, trigger=dict(entry["trigger"], mods=["HYPER"]))]),
                             "shortcut 1 has unknown modifiers"),
            "no actions": (dict(data, shortcuts=[dict(entry, actions=[])]), "shortcut 1 has no actions"),
            "bad action": (dict(data, shortcuts=[dict(entry, actions=[{"description": 1}])]),
                           "shortcut 1 has an invalid action"),
            "duplicate": (dict(data, shortcuts=[entry, entry]), "shortcut 2 repeats an earlier trigger"),
        }
        for name, (content, message) in cases.items():
            with self.subTest(name):
                path = self.root / f"case-{name}.json"
                if content is not None:
                    path.write_text(content if isinstance(content, str) else json.dumps(content))
                result = self.cli("--compare", path)
                self.assertExit(result, 2)
                self.assertIn(message, result.stderr)

    def test_malformed_snapshots_never_crash(self):
        # Review finding: these raised a Python traceback instead of a clear message.
        good = self.root / "good.json"
        self.set_binds([bind("E")])
        self.assertExit(self.cli("--snapshot", good), 0)
        data = json.loads(good.read_text())
        entry = data["shortcuts"][0]

        def with_trigger(**changes):
            return json.dumps(dict(data, shortcuts=[dict(entry, trigger=dict(entry["trigger"], **changes))]))

        cases = {
            "list as modifier": (with_trigger(mods=[["SUPER"]]), "shortcut 1 has unknown modifiers"),
            "object as modifier": (with_trigger(mods=[{}]), "shortcut 1 has unknown modifiers"),
            "number as modifier": (with_trigger(mods=[64]), "shortcut 1 has unknown modifiers"),
            "deep nesting": ("[" * 100000 + "]" * 100000, "nested too deeply"),
            "lone surrogate": (good.read_text().replace('"Files"', '"Files \\ud800"'),
                               "contains text that isn't valid Unicode"),
        }
        for name, (text, message) in cases.items():
            with self.subTest(name):
                path = self.root / f"crash-{name}.json"
                path.write_text(text)
                result = self.cli("--compare", path)
                self.assertExit(result, 2)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_unprintable_live_text_does_not_crash(self):
        self.set_binds('[' + json.dumps(bind("E"))[:-1] + ', "description": "Files \\ud800"}]')
        for args in ((), ("--snapshot", self.root / "s.json")):
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn(result.returncode, (0, 3))

    def test_snapshot_and_compare_are_separate_modes(self):
        self.assertExit(self.cli("--snapshot", "a.json", "--compare", "b.json"), 2)
        self.assertExit(self.cli("--demo", "--compare", "b.json"), 2)


class CompareTests(CLITestCase):
    BASE = [bind("E", desc="Files"), bind("B", desc="Browser"),
            bind("TAB", mods=8, desc="Focus next"), bind("TAB", mods=8, desc="Raise window"),
            bind("Q", desc="Close", dispatcher="killactive", arg="")]

    def baseline(self, rows=None):
        self.set_binds(rows or self.BASE)
        dest = self.root / "before.json"
        dest.unlink(missing_ok=True)
        self.assertExit(self.cli("--snapshot", dest), 0)
        return dest

    def compare_with(self, rows):
        dest = self.baseline()
        self.set_binds(rows)
        return self.cli("--compare", dest)

    def test_unchanged(self):
        result = self.compare_with(self.BASE)
        self.assertExit(result, 0)
        self.assertIn("No changes. All 5 live bindings match", result.stdout)

    def test_unrelated_reordering_and_renumbered_lua_refs_are_not_changes(self):
        shuffled = [dict(row, arg=str(int(row["arg"]) + 100)) if row["dispatcher"] == "__lua" else row
                    for row in reversed(self.BASE)]
        # keep the TAB chain in its original order
        tab = [r for r in shuffled if r["key"] == "TAB"][::-1]
        rows = [r for r in shuffled if r["key"] != "TAB"] + tab
        self.assertExit(self.compare_with(rows), 0)

    def test_added_removed_and_changed_shortcuts(self):
        rows = [r for r in self.BASE if r["key"] != "B"] + [bind("T", desc="Terminal"),
                                                           bind("E", desc="Thunar")]
        result = self.compare_with(rows)
        self.assertExit(result, 1)
        out = result.stdout
        self.assertIn("~ SUPER + E   1 action added\n"
                      "    before: 1. Files\n"
                      "    now:    1. Files\n"
                      "            2. Thunar   ← added", out)
        self.assertIn("- SUPER + B   removed\n    before: 1. Browser   ← removed", out)
        self.assertIn("+ SUPER + T   new shortcut\n    now:    1. Terminal   ← added", out)
        self.assertIn("3 shortcuts changed since the snapshot.", out)

    def test_action_order_within_a_shortcut_matters(self):
        rows = [r for r in self.BASE if r["key"] != "TAB"] + [self.BASE[3], self.BASE[2]]
        result = self.compare_with(rows)
        self.assertExit(result, 1)
        self.assertIn("~ ALT + TAB   same actions, different order", result.stdout)

    def test_repeated_identical_actions_are_kept(self):
        result = self.compare_with(self.BASE + [bind("E", desc="Files")])
        self.assertExit(result, 1)
        self.assertIn("~ SUPER + E   1 action added\n"
                      "    before: 1. Files\n"
                      "    now:    1. Files\n"
                      "            2. Files   ← added", result.stdout)

    def test_trigger_details_identify_the_binding(self):
        dest = self.baseline(self.BASE + [bind("E", desc="Files", release=True)])
        self.set_binds(self.BASE + [bind("E", desc="Files", submap="resize")])
        out = self.cli("--compare", dest).stdout
        self.assertIn("- SUPER + E  (on release)   removed", out)
        self.assertIn("+ SUPER + E  (submap resize)   new shortcut", out)

    def test_non_lua_actions_compare_by_command(self):
        dest = self.baseline([bind("T", desc="", dispatcher="exec", arg="kitty")])
        self.set_binds([bind("T", desc="", dispatcher="exec", arg="alacritty")])
        out = self.cli("--compare", dest).stdout
        self.assertIn("before: 1. exec kitty   ← removed", out)
        self.assertIn("now:    1. exec alacritty   ← added", out)


class UserStoryTests(CLITestCase):
    def test_baseline_break_identify_restore_verify(self):
        defaults = self.omarchy / "default" / "hypr"
        self.config("bindings.lua", 'o.bind("SUPER + E", "File manager", "nautilus")\n', root=defaults)
        original = "-- my shortcuts\no.bind(\"SUPER + B\", \"Browser\", \"firefox\")\n"
        mine = self.config("bindings.lua", original)
        before = [bind("E", desc="File manager"), bind("B", desc="Browser")]
        self.set_binds(before)

        # 1. Save a baseline while everything works.
        self.assertExit(self.cli("--snapshot", "before.json"), 0)

        # 2. A dotfiles change adds a second action to SUPER + E (Hyprland reloads).
        mine.write_text(original + 'o.bind("SUPER + E", "Thunar", "thunar")\n')
        self.set_binds(before + [bind("E", desc="Thunar")])

        # 3. Compare: exactly one shortcut changed, the extra action, and where it may come from.
        result = self.cli("--compare", "before.json")
        self.assertExit(result, 1)
        self.assertIn("~ SUPER + E   1 action added", result.stdout)
        self.assertIn("2. Thunar   ← added\n"
                      "               match: ~/.config/hypr/bindings.lua:3", result.stdout)
        self.assertIn("1 shortcut changed since the snapshot.", result.stdout)

        # 4. The plain scan explains the same shortcut.
        scan = self.cli().stdout
        self.assertIn("SUPER + E runs 2 actions, in this order", scan)
        self.assertIn('hl.unbind("SUPER + E")', scan)

        # 5. The user removes their line; Hyprland reloads; the comparison verifies the fix.
        mine.write_text(original)
        self.set_binds(before)
        result = self.cli("--compare", "before.json")
        self.assertExit(result, 0)
        self.assertIn("No changes. All 2 live bindings match before.json.", result.stdout)


if __name__ == "__main__":
    unittest.main()
