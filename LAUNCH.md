# dotdoctor launch kit

## The test: a maintainer pilot

Run for **3 weeks** from the 0.2.0 release. The question: do the people who field Hyprland support questions (dotfiles, Omarchy setup and theme maintainers) have shortcut breakages worth solving, and does snapshot + compare help with them?

Continue (and decide what, if anything, to charge for later) if we get **both**:

- **5 maintainers** who join the pilot or reply with interest, and
- **10 real support cases** (from maintainers, users or issues) that we can describe and reproduce

Under 2 maintainers and under 3 real cases after 3 weeks: the pain isn't in shortcut breakage. Look at the cases we did get before picking a new angle. (These targets are a first guess; adjust them before launch if they feel wrong.)

Scope for this release: **no paid infrastructure and no new Pro features.** Local diagnostics and snapshot comparisons are free and stay free.

Track every Sunday:

| Week | Stars | Maintainers interested | Real support cases | Best-performing post |
|------|-------|------------------------|--------------------|----------------------|
| 1    |       |                        |                    |                      |
| 2    |       |                        |                    |                      |
| 3    |       |                        |                    |                      |

For each support case, record: what the user reported, the actual cause, whether `--compare` or the scan would have found it, and what's missing.

### Existing commitment (don't break it)

People who joined the **Pro waitlist** before the 0.2.0 release were promised Pro at **half price for life**. Honour that if a paid plan ever launches: their emails are in Formspree under `source = landing`. The offer is closed to new signups, and the landing page says so.

## One-time setup (≈1 hour, £0–£12)

1. ✅ GitHub repo created: github.com/Deltaharsha/dotdoctor
2. ✅ Form connected (Formspree xwloldvd). Pilot signups arrive with `source = maintainer-pilot` plus `project` and `support_case` fields; older Pro waitlist signups have `source = landing`.
3. ✅ Landing page on GitHub Pages: deltaharsha.github.io/dotdoctor
4. Optional: buy `dotdoctor.dev` (~£10/yr), then replace `DOMAIN` in `README.md`.

## Video 1: the 60-second short (YouTube Shorts / TikTok / Reels)

Record with OBS: terminal full screen, big font (18pt+). Cut in Kdenlive.

| Time | On screen | Voice / caption |
|------|-----------|-----------------|
| 0–3s | Pressing SUPER+E, the wrong app opens | "My keybind opened the wrong app. Again." |
| 3–10s | Scrolling a huge bindings file | "Hyprland quietly runs *every* action bound to a key. One forgotten default and your shortcuts fight each other." |
| 10–15s | Type `./dotdoctor.py --compare before.json` | "Luckily I saved a snapshot of my shortcuts last week." |
| 15–40s | Output appears; zoom on `2. Thunar ← added` and the `match:` line | "One action added to SUPER+E, and it shows me the line that probably added it." |
| 40–52s | Delete that line, rerun `--compare`: "✔ No changes" | "Remove it, rerun, and it proves my shortcuts are back to how they were." |
| 52–60s | GitHub link on screen | "It's free and open source. Link in bio. What should it check next?" |

End with a question. Comments push the video to more people.

## Video 2: the longer YouTube video (8–12 min)

**"I built a tool that finds what's broken in your Linux setup"**

1. The problem (my own config breaking after updates)
2. Why it's hard: Lua configs, live vs written binds, false alarms
3. Live build: the false-alarm fix story (13 warnings → 0 on a healthy setup)
4. Running it on viewers' configs (ask for submissions in Video 1's comments)
5. The maintainer pilot: "if you maintain dotfiles, bring me your support cases"

## Written posts (copy, tweak, post)

Space them out: one community per day, not all at once. Reply to every comment within the first 2 hours.

### r/hyprland and r/omarchy

> **Title:** My Hyprland shortcut worked yesterday. I built a tool that shows exactly what changed (works with Lua configs and Omarchy)
>
> After my third "why does SUPER+E open two things now" moment I wrote dotdoctor. Save a snapshot of your *live* shortcuts while things work, and after a dotfiles change or update:
>
> - `--compare` shows which shortcuts gained, lost or reordered actions
> - it points at the config line that probably defines the new action
> - rerun after your fix and it proves you're back to the baseline
>
> The plain scan also flags Hyprland config errors, shortcuts that launch programs you don't have, and broken symlinks, and it says clearly when a check couldn't run.
>
> Read-only, no dependencies, MIT, free. `./demo/shortcut-story.sh` runs the whole story in a sandbox.
>
> **If you maintain dotfiles or an Omarchy setup other people use:** I'm running a free pilot. Send me the shortcut breakages your users report, and I'll make dotdoctor handle them. [link]
>
> [GitHub link]

### r/unixporn

Post a screenshot of your desktop with dotdoctor output in a terminal. Use the flair they require. Put the link in a comment, not the post body.

### Hacker News (week 2 or 3, after fixing early feedback)

> **Title:** Show HN: dotdoctor – a checkup for your Linux desktop config
>
> Post on a weekday around 2–4pm UK time. In the first comment, explain why you built it and what was hard (false positives).

### X / Bluesky / Mastodon

> My Hyprland shortcut started opening two apps and I had no idea why.
>
> Built a tiny doctor for dotfiles: snapshot your shortcuts, see exactly what changed, prove the fix. Free, open source, local. 🩺
>
> Maintain dotfiles other people use? I'm looking for real support cases.
>
> [30s screen recording] [link]

## Weekly rhythm (fits 5–15 h/week)

| Day | Task | Time |
|-----|------|------|
| Mon | Fix or add one thing users asked for | 2–3 h |
| Wed | Record and edit one short | 1–2 h |
| Fri | Post the short + one written post | 1 h |
| Sun | Fill in the tracking table, reply to issues | 30 min |

## Rules

- Never post the pilot link without something useful next to it (the free tool, a fix tip).
- Don't offer discounts or lifetime deals. There's nothing paid in this release.
- Read every subreddit's self-promotion rules before posting.
- Every bug report is content: "a viewer found a bug, here's the fix".
