---
title: "Choosing an edit route: Resolve or ffmpeg"
description: "One edit plan, two ways to draw it: how the agent picks DaVinci Resolve or ffmpeg for a cut, and how it helps the user choose."
status: active
last_updated: 2026-12-23
---

# Choosing an edit route: Resolve or ffmpeg

> **The Resolve route is not ready to run on its own (2026-12-24).** With this version of `reel.py`, no build in Resolve has finished yet: Resolve stopped answering in the middle, and only a person at the screen can see why. A Resolve build stops at once and says so. Use `--route ffmpeg`; it builds the same plan. With a person at the screen, add `--attended`. After one good build, empty `NOT_READY` in `resolve_doctor.py` and delete this note.

**There is one plan: `edit.json`.** `resolve-reel/scripts/reel.py build` draws it on either route. Same cuts, framing, corner box, grade, captions, cover, loudness and QA:

| Route | Command | What it runs on |
|---|---|---|
| **Resolve** | `reel.py build --route resolve` | DaVinci Resolve Studio, open on this machine |
| **ffmpeg** | `reel.py build --route ffmpeg` | Python + ffmpeg, no Resolve and no screen |

With no `--route`, the build uses the business's `edit_route.default` (else Resolve). To change the route of a piece, build the same `edit.json` with the other `--route`: there is nothing to convert. `reel.py doctor` says in a second if Resolve is ready.

The ffmpeg route does not draw: halation and grain from a `post_drx` node template, Resolve's Dialogue Leveler, and a project file. It reads Canon Log 3 (Cinema Gamut), Rec.709 Gamma 2.4 and sRGB; for another camera it stops and says to use Resolve.

`cut-video` (reel manifests, `render-reel.py`) is the older ffmpeg engine. Keep it for pieces and fixtures that already have a manifest, and for a piece with an `insert`. Do not start a new talking reel on it.

**The choice is about how the person works.** Help them choose. Do not pick silently, and do not ask when the answer is already clear.

## How to decide (in order)

1. **The business already chose.** Read the business's `resources/reel-style.json` → `edit_route`:
   ```json
   "edit_route": { "default": "resolve", "fallback": "ffmpeg", "why": "wants editable projects" }
   ```
   `default` is `resolve`, `ffmpeg` or `ask`. Use it unless a hard limit below rules it out, and say which route you are using in one line. Also check the business's memory for a stated preference.
2. **Hard limits** (these override the preference; say why):
   - Resolve MCP not available, Resolve not running and cannot be launched, or the session is headless (a server, a cloud run, an overnight job with the machine asleep) → **ffmpeg**.
   - The piece is a wordless montage or cinematic cut → **Resolve**, or an ffmpeg build only if the person asks for one.
3. **Task signals** (when there is no preference, or it is `ask`):

   | Points to Resolve | Points to ffmpeg |
   |---|---|
   | The person will watch the cut and may want to tweak it themselves | Batch of many pieces, a queue (`cut the next N`), parallel runs |
   | They want a project file they can open and edit | Runs unattended: overnight, on a server, machine asleep |
   | Color-critical or cinematic: log footage, a look LUT, a moody grade | Rebuild from a script in git; code-gated regression (`reel-regress`) |
   | GUI finishing later: tracked windows, curves, Magic Mask | No Resolve Studio licence on this machine |
   | One piece, one reviewer | Same cut on several harnesses or models (`reel-bench`) |

4. **Still unclear?** Ask once, in one short question, with a recommendation and the reason first. For example: "I'd cut this in Resolve so you get a project you can open and tweak. The ffmpeg route is better if you want it run overnight. Resolve?" Then write the answer to `edit_route` (or the business's memory) so you do not ask again.

## What each route hands over

- **Resolve:** a new Resolve project per piece, the render, and an exported `.drp` next to the source footage. The person can reopen and change it. Mention this when you deliver.
- **ffmpeg:** the render, `edit.json` and QA output. Edit the plan and build again. A cut can move without a redraw. Only pieces whose picture, captions or cover changed need a new encode. The cache keeps the last two edits so you can undo a drop. The build line and `build-vN.json` show pieces drawn and reused, plus seconds for prep, drawing, sound, joining, finish and QA. To get an editable project, build the same plan with `--route resolve`.
- **Both:** `<piece>_vN.cuts.json`, the list for the review page. The person taps keep, change or drop for each cut; `reel.py apply` puts the taps in `edit.json`.

## ffmpeg route: lessons when it must match a Resolve look

Found when an ffmpeg rebuild of an approved Resolve montage was brought within a few codes of it:

- Anchor exposure with the solver's percentile method (`grade_solve.py` style), not by eye. Gate in code: 99th-percentile luma at or below about 225/255, and the 1st percentile down at the black code.
- Trust automatic white balance unless one colored light is the only source.
- Do not loudness-normalize natural sound up to a voice target: it raises the noise floor by tens of dB. Keep nat sound low under the in-app music bed.
- Composite graphics in RGB with an explicit Rec.709 matrix, or the off-white text shifts.
- ffmpeg draws the captions and cover directly on each piece. It joins the pieces without another encode. Delivery is H.264 at 1080×1920 or 10-bit HEVC at 2160×3840. On either route, finish keeps a matching render's picture and adjusts only the sound.
- Resolve's Fusion vignette (resolve-reel `apply_grade`) measures as a scene-linear drop inside an ellipse sized in image-width units. On a 9:16 frame it reaches the top and bottom thirds and crushes dark shots at the edges. It is spatial, so match it with two LUTs (plain / full vignette) blended through the mask, not by baking it into one LUT.

## Never

- Switch routes in the middle of a piece without saying so.
- Build the same version number on both routes: the second one overwrites the first. Use the next version number.
