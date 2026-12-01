#!/usr/bin/env python3
"""dotdoctor: a read-only checkup for Hyprland and Omarchy desktops.

    ./dotdoctor.py                   scan and report
    ./dotdoctor.py --snapshot FILE   save the live shortcuts to a new file
    ./dotdoctor.py --compare FILE    show how the live shortcuts differ from FILE
    ./dotdoctor.py --demo            scan a built-in example setup

The scan only reads. --snapshot writes the one file you name and never
replaces an existing file. Nothing here edits your desktop configuration.

Exit codes
    scan:        0 all checks completed, no errors (warnings are fine)
                 1 errors found (wins over 3)
                 3 some checks could not run, and no errors were found
    --snapshot:  0 saved
    --compare:   0 no differences, 1 differences found
    any mode:    2 usage error, or the snapshot/comparison could not be done
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections import Counter, namedtuple
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

VERSION = "0.2.0"
EXIT_OK, EXIT_FOUND, EXIT_USAGE, EXIT_INCOMPLETE = 0, 1, 2, 3

HOME = Path.home()
CONFIG = HOME / ".config"
OMARCHY = Path(os.environ.get("OMARCHY_PATH", "/usr/share/omarchy"))
try:
    TIMEOUT = float(os.environ.get("DOTDOCTOR_TIMEOUT", "5"))
except ValueError:
    TIMEOUT = 5.0

# Bit order matches Hyprland's modmask; names in the order people write them.
MODS = [(64, "SUPER"), (4, "CTRL"), (8, "ALT"), (1, "SHIFT"), (2, "CAPS"),
        (16, "MOD2"), (32, "MOD3"), (128, "MOD5")]
MOD_WORDS = {"SUPER": 64, "WIN": 64, "LOGO": 64, "MOD4": 64, "META": 64,
             "CTRL": 4, "CONTROL": 4, "ALT": 8, "MOD1": 8, "SHIFT": 1,
             "CAPS": 2, "MOD2": 16, "MOD3": 32, "MOD5": 128}
LUA = "__lua"  # Hyprland's dispatcher name for Lua binds; their arg is an opaque id

# output ---------------------------------------------------------------------
COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ
def paint(code, s): return f"\033[{code}m{s}\033[0m" if COLOR else s
def RED(s): return paint(31, s)
def YEL(s): return paint(33, s)
def GRN(s): return paint(32, s)
def DIM(s): return paint(2, s)
def BOLD(s): return paint(1, s)

def tilde(p):
    p, home = str(p), str(HOME)
    return "~" + p[len(home):] if p == home or p.startswith(home + "/") else p

def shell_path(p):
    """A path to paste into a shell: quoted, but with ~/ left expandable."""
    t = tilde(p)
    return "~/" + shlex.quote(t[2:]) if t.startswith("~/") else shlex.quote(t)

def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"

def first_line(text):
    return next((line.strip() for line in (text or "").splitlines() if line.strip()), "")

findings = []  # (severity, title, detail, fix)

def add(sev, title, detail="", fix=""):
    findings.append((sev, title, detail, fix))

# talking to Hyprland --------------------------------------------------------
class Unavailable(Exception):
    """Something a check or command needs couldn't be read.

    status is "unavailable" (not possible here), "failed" (tried and broke)
    or "unsupported" (answered in a form this version doesn't understand).
    """
    def __init__(self, status, reason, hint=""):
        super().__init__(reason)
        self.status, self.reason, self.hint = status, reason, hint

IN_SESSION = "Run dotdoctor from a terminal inside your Hyprland session."
REPORT_FORMAT = ("Your Hyprland version may report this differently. Please open an issue "
                 "with the output of  hyprctl version.")
DEMO_HYPR = {}  # filled by --demo: canned hyprctl output

def hyprctl(*args):
    """Return hyprctl's stdout, or raise Unavailable saying why there is none."""
    if DEMO_HYPR:
        return DEMO_HYPR[args[0]]
    try:
        done = subprocess.run(["hyprctl", *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=TIMEOUT)
    except FileNotFoundError:
        raise Unavailable("unavailable", "hyprctl isn't installed or isn't on PATH",
                          "Install Hyprland, or add the directory containing hyprctl to PATH.")
    except subprocess.TimeoutExpired:
        raise Unavailable("failed", f"hyprctl didn't answer within {TIMEOUT:g} s",
                          "Hyprland may be busy or frozen. Try again, or set DOTDOCTOR_TIMEOUT=15.")
    except OSError as e:
        raise Unavailable("failed", f"couldn't run hyprctl ({e.strerror or e})")
    if done.returncode != 0:
        # hyprctl prints its own errors to stdout, so look at both streams.
        message = first_line(done.stderr) or first_line(done.stdout) or "no message"
        if "HYPRLAND_INSTANCE_SIGNATURE" in message:
            raise Unavailable("unavailable", "not inside a Hyprland session", IN_SESSION)
        if "couldn't connect" in message.lower():
            raise Unavailable("unavailable", "couldn't connect to Hyprland (the session may have ended)",
                              IN_SESSION + " An old tmux or SSH shell can point at a session that's gone.")
        raise Unavailable("failed", f"hyprctl {args[0]} exited with status {done.returncode}: {message}")
    return done.stdout

SURROGATE = re.compile("[\ud800-\udfff]")
BIND_FIELDS = {"modmask": int, "key": str, "keycode": int, "submap": str,
               "release": bool, "mouse": bool, "dispatcher": str, "arg": str}
OPTIONAL_FIELDS = {"longPress": bool, "catch_all": bool, "description": str}

def live_bindings():
    """The bindings Hyprland has registered right now, validated."""
    out = hyprctl("binds", "-j")
    try:
        rows = json.loads(out)
    except json.JSONDecodeError:
        raise Unavailable("failed", "hyprctl returned bindings that aren't valid JSON", REPORT_FORMAT)
    if not isinstance(rows, list):
        raise Unavailable("unsupported", "hyprctl returned bindings in an unexpected shape", REPORT_FORMAT)
    for n, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise Unavailable("unsupported", f"binding {n} isn't an object", REPORT_FORMAT)
        for name, kind in [*BIND_FIELDS.items(), *OPTIONAL_FIELDS.items()]:
            if name not in row and name in OPTIONAL_FIELDS:
                continue
            if type(row.get(name)) is not kind:  # bool is an int subclass; be exact
                raise Unavailable("unsupported", f"binding {n} has an unexpected '{name}' field",
                                  REPORT_FORMAT)
            if kind is str:  # JSON escapes can carry lone surrogates; they can't be printed or saved
                row[name] = SURROGATE.sub("\ufffd", row[name])
    return rows

# shortcuts: triggers and actions ----------------------------------------------
# A trigger is everything that decides when a binding fires. Two rows with the
# same trigger both run, in the order Hyprland lists them.
Trigger = namedtuple("Trigger", "mods key keycode submap release mouse long_press catch_all")
Action = namedtuple("Action", "description dispatcher arg")  # arg is None for Lua binds

def mod_names(mask):
    return tuple(name for bit, name in MODS if mask & bit)

def trigger_of(row):
    return Trigger(mod_names(row["modmask"]), row["key"], row["keycode"], row["submap"],
                   row["release"], row["mouse"], row.get("longPress", False),
                   row.get("catch_all", False))

def action_of(row):
    # A Lua bind's arg is a reference number that shifts when bindings are added
    # earlier in the config, so only its description identifies it.
    arg = None if row["dispatcher"] == LUA else row["arg"]
    return Action(row.get("description", ""), row["dispatcher"], arg)

def key_reported(t):
    return t.catch_all or bool(t.key) or bool(t.keycode)

def trigger_label(t):
    if t.catch_all:
        key = "any key"
    else:
        key = t.key or (f"code:{t.keycode}" if t.keycode else "<key not reported>")
    extras = [f"submap {t.submap}"] if t.submap else []
    extras += [word for word, on in (("on release", t.release), ("mouse", t.mouse),
                                     ("long press", t.long_press)) if on]
    return " + ".join([*t.mods, key]) + (f"  ({', '.join(extras)})" if extras else "")

def trigger_order(t):
    return (t.submap, [bit for bit, name in MODS if name in t.mods], t.key.casefold(),
            t.keycode, t.release, t.mouse, t.long_press, t.catch_all)

def action_label(a):
    command = "" if a.arg is None else f"{a.dispatcher} {a.arg}".strip()
    if a.description and command:
        return f"{a.description}  ({command})"
    return a.description or command or "Lua function with no description"

def inventory(rows):
    """{trigger: [actions in firing order]}. Order across triggers doesn't matter."""
    shortcuts = {}
    for row in rows:
        shortcuts.setdefault(trigger_of(row), []).append(action_of(row))
    return shortcuts

# config definitions -------------------------------------------------------------
# Static text can't prove which file supplied a live binding (files can be
# unused, lines can sit inside an `if`). Definitions are only ever shown as
# candidate matches.
@dataclass
class Definition:
    path: Path
    line: int
    keys: str              # as written, for messages
    trigger: Trigger
    description: str
    dispatcher: str        # "" when not visible (Lua)
    arg: str
    command: str           # literal command it launches, "" if none or not literal

    def where(self):
        return f"{tilde(self.path)}:{self.line}"

    def is_lua(self):
        return self.path.suffix == ".lua"

    def is_omarchy_default(self):
        return OMARCHY in self.path.parents

STR = r'''(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')'''  # a Lua string literal
O_BIND = re.compile(rf'\bo\.(?:re)?bind\(\s*{STR}\s*,\s*(?:{STR}|nil)\s*,(.*)')
HL_BIND = re.compile(rf'\bhl\.bind\(\s*{STR}\s*,(.*)')
LUA_ARG_STR = re.compile(rf'^\s*{STR}\s*[,)]')
LUA_DESCRIPTION = re.compile(rf'\bdescription\s*=\s*{STR}')
LUA_EXEC_CMD = re.compile(rf'\bhl\.dsp\.exec_cmd\(\s*{STR}\s*\)')
CONF_BIND = re.compile(r'^\s*bind([a-z]*)\s*=\s*(.+)$')
CONF_VAR = re.compile(r'^\s*\$([\w-]+)\s*=\s*(.*?)\s*$')
CONF_SUBMAP = re.compile(r'^\s*submap\s*=\s*(.+?)\s*$')

def lua_str(m, group):
    """Text of the string literal captured at groups (group, group+1), or None."""
    raw = m.group(group) if m.group(group) is not None else m.group(group + 1)
    return None if raw is None else re.sub(r"\\(.)", r"\1", raw)

def parse_mods(text):
    mask = 0
    for word in re.split(r"[\s+_]+", text.upper()):
        if not word:
            continue
        if word not in MOD_WORDS:
            return None  # a variable or syntax we don't interpret
        mask |= MOD_WORDS[word]
    return mask

def make_trigger(mods_text, key, submap="", flags=""):
    mask = parse_mods(mods_text)
    key = key.strip()
    if mask is None or not key or "$" in key:
        return None
    code = re.fullmatch(r"code:(\d+)", key, re.I)
    return Trigger(mod_names(mask), "" if code else key, int(code.group(1)) if code else 0,
                   submap, "r" in flags, "m" in flags, "o" in flags, False)

def lua_lines(text):
    """Yield (number, line) for Lua code lines, skipping comments."""
    in_block = False
    for number, line in enumerate(text.splitlines(), 1):
        if in_block:
            in_block = "]]" not in line
            continue
        stripped = line.lstrip()
        if stripped.startswith("--[["):
            in_block = "]]" not in stripped
            continue
        if stripped.startswith("--"):
            continue
        yield number, line

def lua_definitions(path, text):
    for number, line in lua_lines(text):
        m = O_BIND.search(line)
        if m:  # o.bind("KEYS", "Description" | nil, action, ...)  (Omarchy)
            keys, desc, rest = lua_str(m, 1), lua_str(m, 3) or "", m.group(5)
            literal = LUA_ARG_STR.match(rest)
            command = lua_str(literal, 1) if literal else ""
        else:
            m = HL_BIND.search(line)
            if not m:
                continue
            # hl.bind("KEYS", hl.dsp.exec_cmd("cmd"), { description = "..." })
            keys, rest = lua_str(m, 1), m.group(3)
            d, c = LUA_DESCRIPTION.search(rest), LUA_EXEC_CMD.search(rest)
            desc, command = (lua_str(d, 1) if d else ""), (lua_str(c, 1) if c else "")
        *mods, key = keys.split("+") if "+" in keys else ["", keys]
        trigger = make_trigger(" ".join(mods), key)
        if trigger:
            yield Definition(path, number, keys, trigger, desc, "", "", command)

def strip_conf_comment(line):
    return line.replace("##", "\0").split("#", 1)[0].replace("\0", "#")

def conf_definitions(path, text, variables):
    submap = ""
    for number, raw in enumerate(text.splitlines(), 1):
        line = strip_conf_comment(raw)
        m = CONF_SUBMAP.match(line)
        if m:
            submap = "" if m.group(1) == "reset" else m.group(1)
            continue
        m = CONF_BIND.match(line)
        if not m:
            continue
        flags, value = m.groups()
        for name in sorted(variables, key=len, reverse=True):
            value = value.replace("$" + name, variables[name])
        with_desc = "d" in flags
        parts = [p.strip() for p in value.split(",", 4 if with_desc else 3)]
        if len(parts) < (4 if with_desc else 3):
            continue
        desc = parts.pop(2) if with_desc else ""
        dispatcher, arg = parts[2], (parts[3] if len(parts) > 3 else "")
        trigger = make_trigger(parts[0], parts[1], submap, flags)
        if trigger:
            keys = " + ".join([*trigger.mods, parts[1]])
            command = arg if dispatcher in ("exec", "execr") else ""
            yield Definition(path, number, keys, trigger, desc, dispatcher, arg, command)

def load_definitions():
    """Parse supported bind syntax. Returns (definitions, files read, problems)."""
    paths, problems = [], []
    for root in (CONFIG / "hypr", OMARCHY / "default" / "hypr"):
        if not root.is_dir():
            continue
        for folder, dirs, names in os.walk(root, onerror=lambda e: problems.append(e)):
            dirs.sort()
            paths += [Path(folder) / n for n in sorted(names) if n.endswith((".lua", ".conf"))]
    texts = {}
    for path in paths:
        try:
            texts[path] = path.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            problems.append(e)
    variables = {}
    for path, text in texts.items():
        if path.suffix == ".conf":
            for line in text.splitlines():
                m = CONF_VAR.match(strip_conf_comment(line))
                if m:
                    variables[m.group(1)] = m.group(2)
    defs = []
    for path, text in texts.items():
        if path.suffix == ".lua":
            defs += lua_definitions(path, text)
        else:
            defs += conf_definitions(path, text, variables)
    return defs, len(texts), problems

def same_trigger(d, t):
    dt = d.trigger
    if (dt.mods, dt.submap, dt.release, dt.mouse, dt.long_press) != \
            (t.mods, t.submap, t.release, t.mouse, t.long_press):
        return False
    if dt.keycode:
        return dt.keycode == t.keycode
    return bool(t.key) and dt.key.casefold() == t.key.casefold()

def norm(s):
    return " ".join(s.split())

def matching_definitions(trigger, action, defs):
    out = []
    for d in defs:
        if same_trigger(d, trigger) and could_supply(d, action):
            out.append(d)
    return out

def could_supply(d, action):
    """Could definition d have produced this live action? Anything Hyprland reports must
    agree: a shared description never outweighs a different dispatcher or command."""
    if action.arg is None:
        # Opaque Lua action: a classic config line can't produce one, and the
        # description is the only thing left to compare.
        return d.is_lua() and d.description == action.description
    if d.description and d.description != action.description:
        return False
    if not d.is_lua():  # a classic line shows its dispatcher and argument: both must agree
        return d.dispatcher == action.dispatcher and norm(d.arg) == norm(action.arg)
    if d.command:  # a Lua line with a literal command runs it through exec
        return action.dispatcher in EXEC_DISPATCHERS and norm(d.command) == norm(action.arg)
    return bool(d.description)  # a Lua line with a hidden action: only its description to go on

def match_lines(trigger, action, defs, indent):
    """Where this action's definition might be, or one step to find it."""
    found = matching_definitions(trigger, action, defs)
    if len(found) == 1:
        d = found[0]
        return [f"{indent}match: {d.where()}" + ("  (Omarchy default)" if d.is_omarchy_default() else "")]
    if found:
        return [f"{indent}{len(found)} possible matches, can't tell which is active:"] + \
               [f"{indent}  {d.where()}" for d in found]
    needle = action.arg or action.description or " + ".join([*trigger.mods, trigger.key])
    return [f"{indent}no matching definition found. Try:  {grep_step(needle)}"]

def grep_step(needle):
    where = " ".join(shell_path(p) for p in (CONFIG / "hypr", OMARCHY / "default" / "hypr")
                     if p.is_dir()) or "~/.config/hypr"
    return f"grep -rnF -- {shlex.quote(needle)} {where}"

# 1. config errors ---------------------------------------------------------------
SECTIONS = {"general", "decoration", "animations", "input", "gestures", "misc",
            "binds", "dwindle", "master", "group", "cursor", "xwayland", "render", "ecosystem"}

def lua_hint(err):
    m = re.search(r"attempt to index a nil value \(global '(\w+)'\)", err)
    if m and m.group(1) in SECTIONS:
        s = m.group(1)
        example = "rounding = 8" if s == "decoration" else "..."
        return (f"'{s}.something = ...' is old-style syntax. In Lua configs, options go inside "
                f"hl.config():\n       hl.config({{ {s} = {{ {example} }} }})")
    m = re.match(r"(.+?):(\d+):", err)
    if m:
        return f"Open {tilde(m.group(1))} at line {m.group(2)} and fix the problem described above."
    return "Run  Hyprland --verify-config  to see the full error."

def check_config_errors(ctx):
    out = hyprctl("configerrors")
    # Lua errors come with "stack traceback:" and indented frame lines.
    # Group those under the error they belong to instead of counting each one.
    errs = []
    for line in re.sub(r"\x1b\[[0-9;]*m", "", out).splitlines():
        if not line.strip():
            continue
        if errs and (line[0].isspace() or line.startswith("stack traceback")):
            continue
        errs.append(line.strip())
    for e in errs:
        add("error", "Hyprland config error", f"  {tilde(e)}", lua_hint(e))
    return "done", f"{plural(len(errs), 'error')} reported by Hyprland"

# 2. live shortcuts ----------------------------------------------------------------
def check_live_shortcuts(ctx):
    rows = live_bindings()
    ctx["live"] = rows
    defs = ctx["defs"]
    shortcuts = inventory(rows)
    unreported = sum(len(a) for t, a in shortcuts.items() if not key_reported(t))
    for t, actions in sorted(shortcuts.items(), key=lambda item: trigger_order(item[0])):
        if len(actions) < 2 or not key_reported(t):
            continue
        lines = []
        for i, a in enumerate(actions):
            repeat = actions.index(a)
            same = ""
            if repeat < i:  # a Lua action shows only its description, which isn't proof
                same = f"   ({'same description as' if a.arg is None else 'identical to'} #{repeat + 1})"
            lines.append(f"  {i + 1}. {action_label(a)}{same}")
            lines += match_lines(t, a, defs, "       ")
        fix = ("Fine if you meant to chain these. If one is unintended, change or remove its "
               "definition, reload Hyprland, then run dotdoctor again.")
        matched = [matching_definitions(t, a, defs) for a in actions]
        if any(len(m) == 1 and m[0].is_omarchy_default() for m in matched) and \
                any(len(m) == 1 and not m[0].is_omarchy_default() and m[0].path.suffix == ".lua"
                    for m in matched):
            keys = " + ".join([*t.mods, t.key or f"code:{t.keycode}"])
            fix += ("\n       To replace the Omarchy default rather than add to it, put  "
                    f'hl.unbind("{keys}")  before your own binding.')
        add("info", f"{trigger_label(t)} runs {len(actions)} actions, in this order",
            "\n".join(lines), fix)
    note = f"{plural(len(rows), 'binding')} read"
    if unreported:
        note += f"; {unreported} without a reported key name were not checked for overlaps"
    return "done", note

# 3. shortcuts that launch missing programs ----------------------------------------------
SHELL_SYNTAX = set("$`|&;<>(){}")
SHELL_WORDS = {"cd", "exec", "eval", "source", ".", "export", "test", "[", "true", "false",
               "if", "for", "while", "case", "command", "builtin", "set", "unset", "trap"}

def classify_command(command):
    """('found' | 'missing' | 'undecided', program). Only plain commands are judged."""
    if any(c in SHELL_SYNTAX for c in command):
        return "undecided", ""
    try:
        words = shlex.split(command)
    except ValueError:
        return "undecided", ""
    if not words:
        return "undecided", ""
    exe = words[0]
    if "=" in exe or exe in SHELL_WORDS or any(c in exe for c in "*?[]"):
        return "undecided", exe
    if exe.startswith(("/", "~/")):
        return ("found" if Path(os.path.expanduser(exe)).exists() else "missing"), exe
    if "/" in exe or not re.fullmatch(r"[\w.+-]+", exe):
        return "undecided", exe
    return ("found" if shutil.which(exe) else "missing"), exe

EXEC_DISPATCHERS = ("exec", "execr")

def check_shortcut_commands(ctx):
    defs, nfiles, problems = ctx["defs"], ctx["def_files"], ctx["def_problems"]
    live = ctx.get("live")
    if live is None:
        if not nfiles and not problems:
            raise Unavailable("unavailable", f"no config files found in {tilde(CONFIG / 'hypr')} "
                              f"or {tilde(OMARCHY / 'default' / 'hypr')}")
        return offline_commands(defs, problems)

    missing, counts, seen = {}, Counter(), set()
    for row in live:
        trigger, action = trigger_of(row), action_of(row)
        candidates = matching_definitions(trigger, action, defs)
        if row["dispatcher"] in EXEC_DISPATCHERS:
            # Hyprland reports the command it will run. Files only suggest where it came from.
            verdict, exe = classify_command(row["arg"])
            sources, inferred = candidates, False
        elif row["dispatcher"] == LUA:
            # Lua hides the command, so the matching definitions are the only evidence.
            ids = tuple(id(d) for d in candidates)
            if not any(d.command for d in candidates) or ids in seen:
                continue
            seen.add(ids)
            verdicts = [classify_command(d.command) if d.command else ("undecided", "")
                        for d in candidates]
            if len(set(verdicts)) > 1:
                # Same keys and description, different commands: which one is live is unknown,
                # so don't call anything missing. Say so if one of them would be.
                counts["ambiguous"] += 1
                if any(v == "missing" for v, _ in verdicts):
                    ambiguous_note(trigger, candidates, verdicts)
                continue
            (verdict, exe), sources, inferred = verdicts[0], candidates, True
        else:
            continue
        counts[verdict] += 1
        if verdict == "missing":
            missing.setdefault(exe, []).append((trigger, action, sources, inferred))

    for exe, uses in missing.items():
        # A Lua command comes from config text, not from Hyprland: say so, even for one match.
        certain = not all(inferred for *_, inferred in uses)
        if len(uses) == 1:
            verb = "runs" if certain else "appears to run"
            title = f"{trigger_label(uses[0][0])} {verb} '{exe}', which isn't installed"
        else:
            title = f"'{exe}' isn't installed, and {len(uses)} live shortcuts {'' if certain else 'may '}run it"
        lines = []
        for trigger, action, sources, inferred in uses:
            lines.append(f"  {trigger_label(trigger)}  {action_label(action)}")
            label = "match" if len(sources) == 1 else "possible match"
            lines += [f"      {label}: {d.where()}" for d in sources]
            if not sources:
                lines.append("      no matching definition found. Try:  "
                             + grep_step(action.arg if action.arg is not None else action.description))
            if inferred:
                lines.append("      command inferred from config text; Hyprland doesn't report "
                             "commands for Lua bindings")
        fix = (f"Install the program that provides '{exe}', or change the shortcut." if certain else
               f"If that's the definition Hyprland loaded, install the program that provides "
               f"'{exe}', or change the shortcut.")
        add("warn", title, "\n".join(lines), fix)
    note = commands_note(counts)
    if problems:
        return "partial", note + "; " + unreadable(problems)
    return "done", note

def offline_commands(defs, problems):
    """Without Hyprland, all we have is what the files say, not what's bound."""
    missing, counts = {}, Counter()
    for d in defs:
        if d.command:
            verdict, exe = classify_command(d.command)
            counts[verdict] += 1
            if verdict == "missing":
                missing.setdefault(exe, []).append(d)
    for exe, ds in missing.items():
        refs = "a shortcut definition refers" if len(ds) == 1 else f"{len(ds)} shortcut definitions refer"
        detail = "\n".join(f"  {d.keys}  {d.description}  ({d.where()})" for d in ds)
        detail += ("\n  Active status unknown: Hyprland wasn't reachable, so this may be an "
                   "unused or stale file.")
        add("info", f"'{exe}' isn't installed, and {refs} to it", detail,
            "Run dotdoctor inside your Hyprland session to see whether this shortcut is active.")
    note = commands_note(counts) + "; references found in files only, active status unknown"
    if problems:
        note += "; " + unreadable(problems)
    return "partial", note

def commands_note(counts):
    note = f"{plural(counts['found'] + counts['missing'], 'command')} checked"
    if counts["undecided"]:
        note += f", {counts['undecided']} left undecided (shell syntax, variables or wrappers)"
    if counts["ambiguous"]:
        note += f", {counts['ambiguous']} ambiguous (matching definitions run different commands)"
    return note

def ambiguous_note(trigger, candidates, verdicts):
    words = {"found": "installed", "missing": "NOT installed", "undecided": "can't tell"}
    lines = []
    for d, (verdict, exe) in zip(candidates, verdicts):
        runs = f"runs '{d.command}'" if d.command else "runs a non-literal action"
        lines.append(f"  {d.where()}  {runs}  ({words[verdict]})")
    gone = sorted({exe for v, exe in verdicts if v == "missing"})
    add("info", f"{trigger_label(trigger)} might run a program that isn't installed",
        "\n".join(lines),
        "These definitions share the same keys and description, so dotdoctor can't tell which "
        f"one Hyprland loaded. If it's the one that runs {', '.join(repr(g) for g in gone)}, "
        "install that program or change the shortcut.")

def unreadable(errors):
    e = errors[0]
    more = f" and {len(errors) - 1} more" if len(errors) > 1 else ""
    return f"couldn't read {tilde(e.filename)} ({e.strerror}){more}"

# 4. broken symlinks -----------------------------------------------------------------------
# Apps create dangling lock/runtime symlinks on purpose; ignore those.
RUNTIME = re.compile(r"^(Singleton\w*|lock|\.?parentlock)$|-runtime$")

def walk_config(max_depth, problems):
    if not CONFIG.is_dir():
        raise Unavailable("unavailable", f"{tilde(CONFIG)} doesn't exist")
    for root, dirs, files in os.walk(CONFIG, onerror=problems.append):
        if len(Path(root).relative_to(CONFIG).parts) > max_depth:
            dirs[:] = []
            continue
        yield Path(root), dirs, files

def check_broken_links(ctx):
    problems = []
    for root, dirs, files in walk_config(3, problems):
        for name in dirs + files:
            p = root / name
            if p.is_symlink() and not p.exists() and not RUNTIME.search(name):
                add("warn", f"Broken symlink: {tilde(p)}", f"  points to {tilde(os.readlink(p))}",
                    "Remove it or re-point it at the right file.")
    if problems:
        return "partial", unreadable(problems)
    return "done", f"{tilde(CONFIG)}, 4 levels deep"

# 5. backup clutter ---------------------------------------------------------------------------
BAK = re.compile(r"\.(bak|backup|orig)(\.|$)|~$")  # not .old: apps rotate their own logs

def check_backups(ctx):
    problems, baks = [], []
    for root, dirs, files in walk_config(2, problems):
        baks += [root / f for f in files if BAK.search(f)]
    if len(baks) >= 3:
        listing = "\n".join(f"  {tilde(b)}" for b in sorted(baks)[:8])
        add("info", f"{len(baks)} old backup files cluttering {tilde(CONFIG)}", listing,
            "Move them to ~/.config-backups/ or delete ones you no longer need.")
    if problems:
        return "partial", unreadable(problems)
    return "done", f"{tilde(CONFIG)}, 3 levels deep"

# scan report ---------------------------------------------------------------------------------
CHECKS = [("Hyprland config errors", check_config_errors),
          ("Live shortcuts", check_live_shortcuts),
          ("Shortcut commands", check_shortcut_commands),
          ("Broken symlinks", check_broken_links),
          ("Backup files", check_backups)]

def scan():
    print(BOLD("🩺 dotdoctor") + DIM("  — scanning your desktop config...\n"))
    defs, nfiles, problems = load_definitions()
    ctx = {"defs": defs, "def_files": nfiles, "def_problems": problems}
    coverage = []
    for name, check in CHECKS:
        try:
            status, note = check(ctx)
            hint = ""
        except Unavailable as e:
            status, note, hint = e.status, e.reason, e.hint
        except Exception as e:  # one broken check must not hide the others
            status, note, hint = "failed", f"internal error: {e!r}", "Please report this as a bug."
        coverage.append((name, status, note, hint))

    icon = {"error": RED("✖ ERROR"), "warn": YEL("▲ WARN "), "info": DIM("ℹ INFO ")}
    order = {"error": 0, "warn": 1, "info": 2}
    for sev, title, detail, fix in sorted(findings, key=lambda f: order[f[0]]):
        print(f"{icon[sev]}  {BOLD(title)}")
        if detail:
            print(DIM(detail))
        if fix:
            print(GRN("  next: ") + fix)
        print()

    marks = {"done": GRN("✔"), "partial": YEL("◐"), "unavailable": YEL("✖"),
             "failed": RED("✖"), "unsupported": YEL("✖")}
    words = {"done": "", "partial": "partly checked: ", "unavailable": "not checked: ",
             "failed": "failed: ", "unsupported": "not checked: "}
    width = max(len(name) for name, *_ in coverage)
    print(BOLD("Coverage"))
    shown = set()
    for name, status, note, hint in coverage:
        print(f"  {marks[status]} {name.ljust(width)}  {words[status]}{note}")
        if hint and hint not in shown:
            shown.add(hint)
            print(" " * (width + 6) + DIM("→ " + hint))
    print()

    n = {s: sum(1 for f in findings if f[0] == s) for s in order}
    counts = (f"{RED(plural(n['error'], 'error'))}, {YEL(plural(n['warn'], 'warning'))}, "
              f"{plural(n['info'], 'note')}")
    incomplete = sum(1 for _, status, *_ in coverage if status != "done")
    if incomplete:
        print(YEL(f"Scan incomplete: {incomplete} of {len(coverage)} checks didn't fully run.")
              + f" Found {counts} in what was checked.")
    else:
        print(f"All {len(coverage)} checks completed. Found {counts}.")
        if not n["error"] and not n["warn"]:
            print(GRN("✔ No problems found."))
    if n["error"]:
        return EXIT_FOUND
    return EXIT_INCOMPLETE if incomplete else EXIT_OK

# snapshots --------------------------------------------------------------------------------
SNAPSHOT_FORMAT, SNAPSHOT_VERSION = "dotdoctor-shortcuts", 1

class SnapshotError(Exception):
    pass

def snapshot_text(shortcuts):
    """Valid JSON, one shortcut per line so the file stays small and diffable."""
    head = json.dumps({"format": SNAPSHOT_FORMAT, "version": SNAPSHOT_VERSION,
                       "created": datetime.now().astimezone().isoformat(timespec="seconds")})
    items = sorted(shortcuts.items(), key=lambda item: trigger_order(item[0]))
    lines = [json.dumps({"trigger": dict(t._asdict(), mods=list(t.mods)),
                         "actions": [a._asdict() for a in actions]}, ensure_ascii=False)
             for t, actions in items]
    return head[:-1] + ', "shortcuts": [\n' + ",\n".join(lines) + "\n]}\n"

def write_new_private_file(path, text):
    """Create path for the owner only. Fails if anything already exists there."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
    except BaseException:
        os.unlink(path)
        raise

def save_snapshot(path):
    if path.exists() or path.is_symlink():
        raise SnapshotError(f"{path} already exists. dotdoctor never replaces a snapshot: "
                            "pick a new name, or remove the old file yourself.")
    try:
        rows = live_bindings()
    except Unavailable as e:
        raise SnapshotError(f"Not saved: couldn't read the live shortcuts ({e.reason})."
                            + (f"\n{e.hint}" if e.hint else ""))
    shortcuts = inventory(rows)
    try:
        write_new_private_file(path, snapshot_text(shortcuts))
    except FileExistsError:
        raise SnapshotError(f"{path} already exists. dotdoctor never replaces a snapshot.")
    except OSError as e:
        raise SnapshotError(f"Not saved: couldn't write {path} ({e.strerror}).")
    prog = sys.argv[0] if not os.path.isabs(sys.argv[0]) else Path(sys.argv[0]).name
    print(f"Saved {plural(len(rows), 'live binding')} on {plural(len(shortcuts), 'shortcut')} "
          f"to {path} (readable only by you).")
    print(DIM(f"Change your config, then run  {prog} --compare {shlex.quote(str(path))}"))
    return EXIT_OK

TRIGGER_TYPES = {"mods": list, "key": str, "keycode": int, "submap": str, "release": bool,
                 "mouse": bool, "long_press": bool, "catch_all": bool}

def load_snapshot(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SnapshotError(f"{path} doesn't exist. Save one first with  --snapshot {path}")
    except OSError as e:
        raise SnapshotError(f"Couldn't read {path} ({e.strerror}).")
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise SnapshotError(f"{path} isn't a dotdoctor snapshot (it isn't valid JSON).")
    except RecursionError:
        raise SnapshotError(f"{path} isn't a dotdoctor snapshot (its JSON is nested too deeply).")
    if not isinstance(data, dict) or data.get("format") != SNAPSHOT_FORMAT:
        raise SnapshotError(f"{path} isn't a dotdoctor shortcut snapshot.")
    version = data.get("version")
    if version != SNAPSHOT_VERSION:
        newer = type(version) is int and version > SNAPSHOT_VERSION
        raise SnapshotError(f"{path} uses snapshot version {version!r}; this dotdoctor reads "
                            f"version {SNAPSHOT_VERSION}." + (" Update dotdoctor." if newer else ""))
    try:  # JSON escapes can smuggle in lone surrogates, which can't be printed
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise SnapshotError(f"{path} is damaged: it contains text that isn't valid Unicode.")
    entries = data.get("shortcuts")
    if not isinstance(entries, list):
        raise SnapshotError(f"{path} is damaged: 'shortcuts' must be a list.")
    shortcuts = {}
    for n, entry in enumerate(entries, 1):
        def bad(what):
            return SnapshotError(f"{path} is damaged: shortcut {n} {what}.")
        if not isinstance(entry, dict) or not isinstance(entry.get("trigger"), dict):
            raise bad("has no trigger")
        raw = entry["trigger"]
        if set(raw) != set(TRIGGER_TYPES) or any(type(raw[k]) is not v for k, v in TRIGGER_TYPES.items()):
            raise bad("has an invalid trigger")
        bits = {name: bit for bit, name in MODS}
        mods = raw["mods"]
        if not all(type(m) is str and m in bits for m in mods) or len(set(mods)) != len(mods):
            raise bad("has unknown modifiers")
        trigger = Trigger(**dict(raw, mods=mod_names(sum(bits[m] for m in raw["mods"]))))
        actions = entry.get("actions")
        if not isinstance(actions, list) or not actions:
            raise bad("has no actions")
        parsed = []
        for a in actions:
            if not isinstance(a, dict) or set(a) != set(Action._fields) or \
                    type(a["description"]) is not str or type(a["dispatcher"]) is not str or \
                    not (a["arg"] is None or type(a["arg"]) is str):
                raise bad("has an invalid action")
            parsed.append(Action(**a))
        if trigger in shortcuts:
            raise bad("repeats an earlier trigger")
        shortcuts[trigger] = parsed
    created = data.get("created") if isinstance(data.get("created"), str) else ""
    return shortcuts, created

def surplus_marks(items, extra):
    """Mark which items are the surplus in `extra`, counting from the end."""
    left, marks = Counter(extra), [False] * len(items)
    for i in range(len(items) - 1, -1, -1):
        if left[items[i]] > 0:
            left[items[i]] -= 1
            marks[i] = True
    return marks

def compare(path):
    before, created = load_snapshot(path)
    try:
        rows = live_bindings()
    except Unavailable as e:
        raise SnapshotError(f"Can't compare: couldn't read the live shortcuts ({e.reason})."
                            + (f"\n{e.hint}" if e.hint else ""))
    after = inventory(rows)
    defs, _, _ = load_definitions()
    saved = f" (saved {created.replace('T', ' ')[:16]})" if created else ""
    print(BOLD("🩺 dotdoctor") + DIM(f"  — comparing live shortcuts with {path}{saved}\n"))

    changed = 0
    for t in sorted(before.keys() | after.keys(), key=trigger_order):
        old, new = before.get(t, []), after.get(t, [])
        if old == new:
            continue
        changed += 1
        added, removed = Counter(new) - Counter(old), Counter(old) - Counter(new)
        if not old:
            mark, summary = GRN("+"), "new shortcut"
        elif not new:
            mark, summary = RED("-"), "removed"
        else:
            mark = YEL("~")
            parts = [f"{plural(sum(added.values()), 'action')} added" if added else "",
                     f"{plural(sum(removed.values()), 'action')} removed" if removed else ""]
            summary = ", ".join(p for p in parts if p) or "same actions, different order"
        print(f"{mark} {BOLD(trigger_label(t))}   {summary}")
        for title, items, extra, word in (("before", old, removed, "removed"),
                                          ("now", new, added, "added")):
            if not items:
                continue
            for i, (a, marked) in enumerate(zip(items, surplus_marks(items, extra))):
                head = f"{title}:" if i == 0 else ""
                tag = (GRN if word == "added" else RED)(f"   ← {word}") if marked else ""
                print(f"    {head:<8}{i + 1}. {action_label(a)}{tag}")
                if marked and word == "added":
                    for line in match_lines(t, a, defs, " " * 15):
                        print(DIM(line))
        print()

    if changed:
        print(f"{plural(changed, 'shortcut')} changed since the snapshot.")
        return EXIT_FOUND
    print(GRN(f"✔ No changes. All {plural(len(rows), 'live binding')} match {path}."))
    return EXIT_OK

# demo -------------------------------------------------------------------------------------
def setup_demo():
    """Build a realistic broken setup in a temp dir, so demos and screencasts
    show the same output on any machine without touching the real config."""
    global HOME, CONFIG, OMARCHY
    import tempfile
    base = Path(tempfile.mkdtemp(prefix="dotdoctor-demo-"))
    HOME, CONFIG = base, base / ".config"
    OMARCHY = base / ".local/share/omarchy"
    defaults = OMARCHY / "default/hypr"
    defaults.mkdir(parents=True)
    (defaults / "bindings.lua").write_text(
        'o.bind("SUPER + E", "File manager", "nautilus --new-window")\n'
        'o.bind("SUPER + B", "Browser", { omarchy = "browser" })\n'
        'o.bind("ALT + TAB", "Focus on next window", hl.dsp.window.cycle_next())\n'
        'o.bind("ALT + TAB", "Reveal active window on top", hl.dsp.window.alter_zorder("top"))\n')
    hypr = CONFIG / "hypr"
    hypr.mkdir(parents=True)
    (hypr / "bindings.lua").write_text(
        '-- My own shortcuts\n'
        'o.bind("SUPER + E", "Thunar", "thunar")\n'
        'o.bind("SUPER + SHIFT + W", "Wallpaper picker", "waypaper")\n'
        'o.bind("SUPER + SHIFT + T", "Terminal here", "$TERMINAL --working-directory ~")\n')
    # A classic migration mistake: old-style "section.option = value" in a Lua config.
    looknfeel = hypr / "looknfeel.lua"
    looknfeel.write_text(
        "-- Look and feel overrides\n\n"
        "hl.config({\n  general = {\n    gaps_in = 5,\n    gaps_out = 10,\n"
        "    border_size = 2,\n  },\n})\n\n"
        "-- Copied from an old blog post:\n"
        "-- rounded corners\n\n"
        "decoration.rounding = 8\n")
    for ts in ["20260301", "20260412", "20260520", "20260611"]:
        (hypr / f"hyprland.lua.bak.{ts}").write_text("")
    (CONFIG / "waybar").mkdir()
    (CONFIG / "waybar" / "style.css").symlink_to(HOME / "dotfiles/waybar/style.css")
    (CONFIG / "nvim").symlink_to(HOME / "old-dotfiles/nvim")

    # Fake PATH: only these programs "exist" in the demo world.
    bindir = base / "bin"
    bindir.mkdir()
    for prog in ["thunar", "nautilus", "hyprctl"]:
        f = bindir / prog
        f.write_text("#!/bin/sh\n")
        f.chmod(0o755)
    os.environ["PATH"] = str(bindir)

    # Same shape as Hyprland 0.56 with a Lua config: every action is "__lua".
    ref = iter(range(40, 100))
    def b(mod, key, desc):
        return {"locked": False, "mouse": False, "release": False, "repeat": False,
                "longPress": False, "non_consuming": False, "auto_consuming": False,
                "has_description": True, "modmask": mod, "submap": "", "submap_universal": "false",
                "key": key, "keycode": 0, "catch_all": False, "description": desc,
                "allow_input_capture": False, "dispatcher": LUA, "arg": str(next(ref))}
    binds = [b(64, "E", "File manager"), b(64, "B", "Browser"),
             b(8, "TAB", "Focus on next window"), b(8, "TAB", "Reveal active window on top"),
             b(64, "E", "Thunar"), b(65, "W", "Wallpaper picker"), b(65, "T", "Terminal here")]
    binds += [b(64, str(n), f"Switch to workspace {n}") for n in range(1, 10)]
    DEMO_HYPR["binds"] = json.dumps(binds)
    DEMO_HYPR["configerrors"] = (
        f"{looknfeel}:14: attempt to index a nil value (global 'decoration')\n"
        "stack traceback:\n"
        f"\t{looknfeel}:14: in main chunk\n"
        "\t[C]: in function 'require'\n")

# main -------------------------------------------------------------------------------------
def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="dotdoctor", description="A read-only checkup for Hyprland and Omarchy desktops.",
        epilog="Exit codes: 0 clean, 1 errors (or differences with --compare), "
               "2 usage error or snapshot problem, 3 scan incomplete.")
    parser.add_argument("--version", action="version", version=f"dotdoctor {VERSION}")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="scan a built-in example setup")
    mode.add_argument("--snapshot", type=Path, metavar="FILE",
                      help="save the live shortcuts to a new file (never overwrites)")
    mode.add_argument("--compare", type=Path, metavar="FILE",
                      help="show how the live shortcuts differ from a snapshot")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    try:
        if args.snapshot:
            return save_snapshot(args.snapshot)
        if args.compare:
            return compare(args.compare)
    except SnapshotError as e:
        print(RED("✖ ") + str(e), file=sys.stderr)
        return EXIT_USAGE
    if args.demo:
        setup_demo()
        import atexit
        atexit.register(shutil.rmtree, HOME, True)
    return scan()

if __name__ == "__main__":
    sys.exit(main())
