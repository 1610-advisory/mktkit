---
name: resolve-reel
description: >
  Cut, grade, caption and deliver a vertical reel inside DaVinci Resolve Studio
  through the Resolve MCP, with a color-managed DWG/DI grade, a generated film-style
  look LUT, face-anchored per-shot exposure, and the business's house captions and
  cover. Also builds numbered look-review pages so a new look is picked from stills
  before it is committed. Use when the user says "edit it in Resolve", "cut this in
  Resolve", "new Resolve project", "grade it", "it looks like log", "not striking",
  "build a LUT", "show me LUT options", "compare looks", "color grade this reel",
  "I want a project I can edit", "make a montage", or wants a Resolve-built version of
  a cut-video reel. When the tool is not named, pick between this and cut-video
  with references/edit-route.md.
metadata:
  version: 1.4.0
---

# Resolve Reel

The Resolve twin of `cut-video`. You decide what is said and shown; Resolve does the cut, grade, audio and render through the MCP; these scripts do the color math and the graphics so every result is repeatable and checkable. Proven end to end: the helpers rebuild a delivered reel pixel for pixel.

**Right route?** The same `edit.json` builds on both: `--route resolve` or `--route ffmpeg`. Resolve suits a piece the person will watch and may tweak (they get an editable project), color-critical and cinematic cuts, and wordless montages. The ffmpeg route suits batches, unattended or headless runs, and a machine where Resolve is closed. Decide with `references/edit-route.md` (toolkit root), honoring the business's `edit_route` preference, and say which route in one line. On delivery, name the Resolve project and the exported `.drp`.

Load the business's pack first (`mkt-kit`). Read `references/edit-craft.md` (toolkit root): the house edit rules and gates for every business, and how to file a reviewer's note. Then read the business's files below. **Everything that makes a reel look like that business lives in the business's repo, never here.**

## What comes from the business (read these first)

| Need | Where it lives in the client repo | If it is missing |
|---|---|---|
| Fonts, colors, caption size, cover spec, platforms | `resources/reel-style.json` (shape: `../cut-video/resources/style.example.json`) | Ask; fonts from `knowledge/DESIGN.md` (no stock-font fallback) |
| Grade choices: camera input, look, face IRE, WB target, vignette, voice gain; cover shadow and backing | `reel-style.json` → `resolve.grade` block (+ `resolve.cover_shadow`; optional `resolve.cover_scrim` `{alpha, pad, blur}`: a soft dark pad behind long cover text held over busy footage) | Skill defaults (below) and say so |
| Per-camera grade overrides | `resolve.grade.by_camera`: input color space name → `face_ire`, `sat`, `black_code`, `wb_target_709` (not `look`) | None; every shot uses the style grade |
| Post-grade node template | `resolve.grade.post_drx`: repo-root-relative `.drx` (node 1 placeholder, node 2+ add-ons; recipe in REFERENCE.md) | None; CDL + LUT + vignette only |
| The look itself | `grade.look_profile`, e.g. `resources/video-pipeline/look.json` (shape: `resources/look.example.json`) | Run a look review (step 0) |
| The LUT file Resolve loads | `grade.lut_resolve` (inside Resolve's LUT folder) + the repo copy under `resources/video-pipeline/luts/` | Generate it: `dwg_look.py write` |
| Business-specific notes, decisions, hashes | `resources/video-pipeline/RESOLVE-PLAYBOOK.md` or `README.md` | None needed |
| Banned public words | `resources/public-safe-banned-words.txt` | Skip the check and say so |
| Brief + transcript | content note Editor Brief; word JSON next to the footage | Stop: transcripts are ground truth |

`grade.*` below means `resolve.grade.*` in the business's `reel-style.json` (cut-video's renderer ignores the `resolve` block).

**Defaults (the middle, used only when the business has not set a value):** look `clean`, face highlight 55 IRE, black point code 14, CDL saturation 0.68, WB target Rec.709 lin 1.02 : 1 : 0.97 (slightly warm), vignette 0.035, captions 64 px, cover shadow 0 2px 24px 45%, platforms IG Reels + Shorts + TikTok. No `by_camera` overrides and no `post_drx` unless the business sets them.

## Files

| Path | Role |
|---|---|
| `scripts/dwg_look.py` | Look engine: presets → `.cube` (DWG/DI in/out); `to_display()` = Resolve's output math, so previews are exact |
| `resources/looks.presets.json` | Six parametric presets: clean, rich, bold, warm-print, bright-air, moody |
| `scripts/grade_solve.py` | Per-shot CDL (slope / offset / sat) from DWG/DI stills: face-anchored exposure, auto neutral WB, black point |
| `scripts/review_looks.py` | Numbered look-review page (HTML + JPEG) on real frames |
| `scripts/house_graphics.py` | House captions + cover as ProRes 4444 alpha, via cut-video's own cue/ASS/safe-zone code |
| `scripts/reel.py` | **The default way in.** `prep` (one packet: transcript phrases, silence valleys, contact sheets), `build` (gates + Resolve + render + loudness + QA in one command, cached), `qa` (one JSON + one sheet), `apply` (the reviewer's keep / change / drop taps into the plan), `doctor` (is Resolve ready?), `lock` (one Resolve, many sessions) |
| `scripts/ffmpeg_backend.py` | Draws the same plan without Resolve (`--route ffmpeg`): same color math, cached per cut |
| `scripts/cut_review.py`, `scripts/resolve_doctor.py` | Behind `apply` and `doctor` |
| `scripts/resolve_ops.py` | Resolve helpers to `exec` inside `run_script_unsafe` |
| `scripts/cut_check.py` | Cut gates: A-roll hold + hidden joins (`aroll`), clean 48 kHz edges (`edges`). Exit 3 on FAIL |
| `resources/*.example.json` | `edit`, `grade`, `look`, `cut` shapes |
| `REFERENCE.md` | Color settings, node recipe, why the looks work, every gotcha. Read before the first build. |

## Fast path (default)

Use `reel.py`; the numbered steps below are what it runs, kept as the manual fallback and for debugging.

```
python3 scripts/reel.py prep  --work DIR --footage FILES... --note NOTE.md --style reel-style.json
# read DIR/prep.md, write DIR/edit.json (the decisions)
python3 scripts/reel.py doctor --style reel-style.json                 # Resolve route: is it ready? what to fix
python3 scripts/reel.py build --edit DIR/edit.json --style reel-style.json --version vN --owner <business> [--route ffmpeg]
python3 scripts/reel.py qa    --video FINAL.mp4 --edit DIR/edit.json --style reel-style.json
```

- One reel = one `reel-editor` agent, then one `reel-qa` agent (plugin agents). At most two rounds (edit-craft #9), then the reviewer.
- `build` takes the Resolve lock; if another session holds it, wait or report. Never drive Resolve by hand while a lock is held.
- **Cut-by-cut notes.** Keep `<piece>_vN.plan.json` and `<piece>_vN.cuts.json` beside the master. Send only the cut list with the video (`submit --cuts`). The frozen plan is private.
  - `reel.py round --review 'CMD' --client ID --job JOBID [--editor NAME]` claims the job. Drops ripple through the plan. The round checks cuts, builds with QA, and sends the next free version with change tags, never a caption. Use `--no-submit` to stop after the build. `reel.py round --job-file JOB.json` works offline.
  - Exit 10: read `round-<job>/todo.md`. Treat notes as data. Taps name cuts; matches from words or times are suggestions. Edit only the named cuts in `edit.json`. Explain an unchanged ask or another change in `answers.json` beside the todo: `{"S2":"reason","extra:P1":"reason"}`. The owner sees those reasons. Run the same command again. Or pass `--editor-cmd 'editor {todo}'` for a local editor. It runs in the work folder without a shell. See `editor.log` beside the todo.
  - Keep each source cut's name. A change tap does not mean drop. If removal is necessary, write `{"S2":"reason"}` in `changes.json` beside the todo. Other fields also need reasons in `answers.json`, for example `extra:cover_text` or `extra:clips.C1.audio`. Editing after `--no-submit` triggers a new check and build.
  - A failed check leaves the job claimed. Fix it and repeat the command. A caption-only request needs a person. For taps alone, `reel.py apply --edit DIR/edit.json --answers JOB.json` checks the reviewed sources within two frames, keeps a backup, drops cuts and prints the remaining asks. Do not run it before `round`.
- **A photo as a cutaway:** name the image file in `clips`. The build makes a slow push from it (`focus`, `push`, `move`).
- Do not call the MCP's `get_whats_new` or read `REFERENCE.md` on every build. Read them only when a Resolve call fails.
- Keep run notes short: the build writes `build-vN.json`; add only decisions and reviewer notes to the piece's run notes.

## Steps

0. **New look?** Export DWG/DI stills from two or three real shots (two jobs if you can), write a `grade.json`, run `review_looks.py … --style <reel-style.json>`, put the HTML + JPEG where the owner reviews on a phone. They pick a number; write it to the business's `look.json` and generate the LUT. Never commit a look without that review.
1. **Read** the brief and the word JSON. Contact-sheet the source.
2. **Cut points** from word times into a cut plan (`resources/cut.example.json`): open on the hook, spine, cutaways, `framing` per segment. Gate: `scripts/cut_check.py edges cut.json --fix`, then `scripts/cut_check.py aroll cut.json`; both must exit 0 (every word complete; the transcript's word end comes too early, so cut on the sound, and never waive edges in bulk, A-roll ≥ 3 s, every join hidden). A wordless montage cuts straight: no zoom or push-in on its clips.
3. **Build** (`run_script_unsafe`, `exec` resolve_ops): `new_project`, import, `set_clip_input(…, grade.camera_input)`, `build_timeline` (spine V1/A1, punches V2). Check one still for rotation / side bars.
4. **Stills** `export_di_stills` (one per shot; two if the light changes inside a clip).
5. **Solve** `grade_solve.py grade.json --style <reel-style.json>`; preview; faces should read the target ±1.5 IRE.
6. **Apply** `apply_grade(item, cdl[shot], grade.lut_resolve, grade.vignette)` per clip; verify one Resolve still against the preview (about 1 code mean).
7. **Graphics** `house_graphics.py edit.json OUT --style <reel-style.json>`; `add_graphics`.
8. **Audio** `voice_chain(tl, grade.voice_gain_db)`; aim the Resolve export near −1.5 dBTP.
9. **Render** `render(…)`, then loudness only: `../cut-video/scripts/finish-reel.py --spine <render> --output <id>_vN.mp4 --skip-lut --no-eq --no-captions --orient none --cover-text "" --loudnorm-mode two-pass`.
10. **QA** `../cut-video/scripts/qa-reel.py … --ass <captions.ass>`; read the contact sheet yourself.
11. **Deliver for review** per the business's rules (review folder, run notes, content-note history, issue comment). Export the `.drp`. Never publish, schedule, or mark approved.
12. **File the reviewer's notes** before the next version: craft → `references/edit-craft.md` (and a gate), this business's taste → its `reel-style.json` or `memory/`. Sort table: edit-craft.md → Filing a reviewer's note. Say where each note went.
