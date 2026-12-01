# 🩺 dotdoctor

**My shortcut worked yesterday. What changed, where should I look, and how do I know I fixed it?**

dotdoctor is a read-only checkup for Hyprland and Omarchy desktops. It reads the shortcuts Hyprland has *actually registered*, compares them with a baseline you saved, and points at the config lines that probably define them.

```
$ ./dotdoctor.py --snapshot before.json        # while everything works
Saved 247 live bindings on 192 shortcuts to before.json (readable only by you).

  … you edit your dotfiles; SUPER + E now opens two apps …

$ ./dotdoctor.py --compare before.json
~ SUPER + E   1 action added
    before: 1. File manager
    now:    1. File manager
            2. Thunar   ← added
               match: ~/.config/hypr/bindings.lua:3

1 shortcut changed since the snapshot.

  … you remove that line; Hyprland reloads …

$ ./dotdoctor.py --compare before.json
✔ No changes. All 247 live bindings match before.json.
```

## Install

```sh
git clone https://github.com/Deltaharsha/dotdoctor
cd dotdoctor
./dotdoctor.py --demo    # see a scan of a deliberately broken example setup
./dotdoctor.py           # scan your own desktop
```

One Python file, Python 3.9 or newer, no dependencies. Run it from a terminal inside your Hyprland session. Outside one, the live checks are reported as not run rather than passed.

To see the whole before-and-after story without touching your desktop, run `demo/shortcut-story.sh`. It uses a throwaway sandbox and a fake `hyprctl`.

## Commands

| Command | What it does | Writes |
|---|---|---|
| `./dotdoctor.py` | Scan and report, with a coverage summary | nothing |
| `./dotdoctor.py --snapshot FILE` | Save the live shortcuts to a **new** file | `FILE` only |
| `./dotdoctor.py --compare FILE` | Show shortcuts added, removed or changed since `FILE` | nothing |
| `./dotdoctor.py --demo` | Scan a built-in example setup in a temp directory | a temp dir, removed afterwards |

dotdoctor never edits your desktop configuration.

## What the scan checks

Every scan ends with a **Coverage** section listing each check as completed (✔), partly checked (◐) or not run (✖), with the reason and what to do about it. A check that couldn't run is never counted as a pass, and "No problems found" only appears when every check completed.

| Check | Source | Scope |
|---|---|---|
| Hyprland config errors | `hyprctl configerrors` | What Hyprland itself reports. Lua tracebacks are grouped into one error. |
| Live shortcuts | `hyprctl binds -j` | Every registered binding. Lists shortcuts that run several actions, in firing order, with candidate source lines. |
| Shortcut commands | Live bindings, then config files | The command Hyprland reports for `exec`/`execr` bindings. For Lua bindings, which hide their command, the literal commands in matching definitions. |
| Broken symlinks | `~/.config`, 4 levels | Ignores lock and runtime links that apps leave dangling on purpose. |
| Backup files | `~/.config`, 3 levels | `.bak`, `.backup`, `.orig` and `~` files, once there are 3 or more. |

### Shortcuts that run several actions

Hyprland runs every binding attached to a key, in order. Sometimes that's deliberate (Omarchy's `ALT + TAB` focuses the next window *and* raises it), and sometimes it's a forgotten default. The number of actions alone can't tell you which, so dotdoctor lists them as notes, not warnings. Press, release, long-press and mouse bindings, and bindings in different submaps, are kept separate. Repeated identical actions are shown, not merged.

### Finding the config line

For each action, dotdoctor looks for a definition with the same keys that could have produced it. Anything Hyprland reports must agree: for an `exec` binding, a definition with the same description but a different dispatcher or command is never a match. Lua bindings hide their command, so they are matched by description, and only against Lua definitions, because a classic config line can't produce a Lua binding. It searches `~/.config/hypr` and Omarchy's defaults (`$OMARCHY_PATH/default/hypr`, default `/usr/share/omarchy`). A hit is labelled **match**, because static text can't prove which file supplied the active binding: a file might not be loaded, or a line might sit inside an `if`. Several hits are listed as ambiguous. When there's no hit, you get one `grep` command to start looking.

Supported definition syntax:

- **Omarchy Lua:** `o.bind("KEYS", "Description", ...)` and `o.rebind(...)`, with literal key and description strings on one line
- **Hyprland Lua:** `hl.bind("KEYS", hl.dsp.exec_cmd("cmd"), { description = "..." })` on one line
- **Classic hyprlang:** `bind[flags] = MODS, KEY, dispatcher, arg` and `bindd = MODS, KEY, description, dispatcher, arg`, including simple `$variables`, `submap =` blocks and the `r` (release), `m` (mouse) and `o` (long-press) flags

Keys or descriptions built with Lua expressions (`"SUPER + " .. key`), calls split over several lines, and other helpers aren't recognised. Those actions show "no matching definition found".

### Missing programs

Only plain commands are judged: a program name or an absolute or `~/` path, then arguments. Anything with shell syntax (`$VAR`, pipes, `;`, `&&`, subshells), environment assignments (`FOO=1 app`), shell builtins or relative paths is left **undecided** and counted in the coverage line, never reported as missing. For a wrapper such as `uwsm-app -- app`, only the wrapper is checked.

Where the command comes from:

- **`exec` and `execr` bindings:** Hyprland reports the command it will run, so dotdoctor judges that, even if no config file defines it. Files are only used to suggest a source line, and only a definition with the same command counts. A stale file with the same keys and description but a different command is ignored.
- **Lua bindings (Hyprland 0.56):** Hyprland hides the command, so dotdoctor uses the literal command in the matching definitions. If several definitions match one live binding (same keys and description) but run different commands, it can't tell which one Hyprland loaded. It counts the binding as **ambiguous** and doesn't report a missing program. If one of the candidates would run a missing program, it adds a note listing every candidate, so you can check which file is really loaded.
- **Without Hyprland:** only the files are available. A missing program is reported as a note saying that a file refers to it and that its active status is unknown, with no advice to install it, because the file may be unused or stale.

Programs are looked up on the `PATH` dotdoctor runs with, which can differ from Hyprland's.

## Exit codes

| Code | Scan | `--snapshot` | `--compare` |
|---|---|---|---|
| 0 | All checks completed, no errors. Warnings and notes are fine. | Saved | No differences |
| 1 | Errors found. **Takes precedence over 3.** | n/a | Differences found |
| 2 | Usage error | Not saved (file exists, Hyprland unavailable, bad path) | Couldn't compare (bad snapshot, Hyprland unavailable) |
| 3 | At least one check didn't fully run, and no errors were found | n/a | n/a |

Precedence: an error is a confirmed problem, so it wins. The Coverage section still tells you the scan was incomplete. A script that needs "complete and clean" should test for exit code 0.

## Snapshots

- **A snapshot is a record for comparison, not a backup.** It can't restore your configuration, and dotdoctor never applies one.
- **It's created with owner-only permissions (`600`)**, and dotdoctor refuses to replace an existing file or follow a symlink in its place. Pick a new name, or delete the old file yourself.
- **It's only written from a successful binding query.** If Hyprland is unreachable or answers with something unexpected, nothing is saved. An empty list from a working Hyprland is a valid baseline.
- **It may contain private text.** Descriptions and action arguments are stored as Hyprland reports them, and can include file paths, command lines, URLs or hostnames. Check the file before sharing it.
- The format is versioned JSON, one shortcut per line. A damaged, unrelated or newer-version file is rejected with a message, and exits 2.
- With Lua configs (Hyprland 0.56), Hyprland reports each action as an internal reference number. That number shifts when bindings are added earlier in the config, so dotdoctor identifies Lua actions by their **description**. Two Lua actions with the same description on the same key look identical.

## Limitations

- Hyprland 0.56 reports `code:NN` key bindings in Lua configs without a key name. Those bindings appear under `<key not reported>` in comparisons and are left out of the multi-action check. The coverage line says how many.
- Lua actions without a description can't be told apart from each other.
- Only the trigger and action are compared. Binding properties such as `locked` or `repeat` are not.
- Config errors come from Hyprland's own report. dotdoctor doesn't validate config files itself.
- Tested against Hyprland 0.56.2 with Omarchy's Lua config. Classic hyprlang support is covered by fixtures but hasn't been tried on a live classic setup.

`DOTDOCTOR_TIMEOUT` (seconds, default 5) sets how long to wait for `hyprctl`. Set `NO_COLOR=1` to turn off colour.

## Development

```sh
python3 -m unittest discover -s tests -v
```

The tests run the real CLI against a temporary home directory and a fake `hyprctl` (`tests/fake_hyprctl.py`). They never read or change your desktop.

## Free, and a maintainer pilot

Local diagnostics and snapshot comparisons are free and will stay free. There's no paid plan in this release.

**Do you maintain Hyprland dotfiles, an Omarchy setup or a theme that other people install?** We're running a free pilot with a few maintainers, to learn from real support cases ("my shortcut stopped working after I updated") and make dotdoctor handle them well. [Join the maintainer pilot](https://deltaharsha.github.io/dotdoctor/#pilot), or [open an issue](https://github.com/Deltaharsha/dotdoctor/issues) with a case. Please describe it rather than attaching a snapshot, because snapshots can contain private paths and commands.

Already on the earlier Pro waitlist? Your half-price-for-life offer still stands if a paid plan ever launches. It isn't offered to new signups.

## License

MIT
