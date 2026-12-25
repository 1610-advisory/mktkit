---
name: take-check
description: >
  Score raw talking-head takes on the spoken word before any edit, so a bad
  take is flagged at ingest and the best take is the one that gets cut.
  Reads mlx-whisper word JSON (pauses, fillers, restarts, slate chatter,
  hook length) and optionally a model judge that finds the usable windows
  of each take and compares retakes by topic. Use when the user says "check these
  takes", "which take is best", "score the A-roll", "is this take usable",
  "score the takes", "take check", or after organize-shoot transcription
  when Audio JSON is on disk and nothing has been cut yet.
metadata:
  version: 1.2.0
---

# Take check

Scores a raw talking take on what was said. It does not watch the picture, cut the clip, or touch the footage. Run it at ingest, after transcription, and cut the window it names.

Start with **Topics** in the report. It shows the best source window for each idea across the shoot, plus other attempts in the same take or another take.

Layer 1 always runs. It measures speech, pauses, fillers, repeats, restarts, slate chatter, hook length, sentence endings, low-confidence words and silence hallucinations. Layer 2 is a model judge. It finds up to three usable **windows per part**. The take verdict grades the **best window**, not the whole raw take.

## Command

```
python3 <skill>/scripts/take_check.py PATH [PATH ...] \
  --out-dir DIR \
  [--report FILE.md] \
  [--config path/to/reel-style.json] \
  [--context "what this take was meant to be"] \
  [--kind tip|episode|line] \
  [--all | --prefix ARoll-,CB-] \
  [--judge none | --judge-cmd '...'] \
  [--no-judge-cache] \
  [--calibrate labels.json] \
  [--jobs 3] \
  [--fail-on red|yellow]
```

`PATH` is a whisper `.json` file or a shoot folder. A folder is scanned at `**/Audio/*.json`, and an `Audio/` folder is used only when its parent also holds a `Video/` folder (a shoot folder). Stray nested `Audio/` folders, such as `Video/Audio/`, are skipped and named in one line on stderr. By default only stems starting with `ARoll-` or `CB-` are kept. `--all` keeps every Audio JSON. `--prefix` replaces that list (comma-separated, or repeat the flag).

Pass `--context` from the content note's concept, in generic words if you are writing the command into a public file. The judge uses it. The script does not open or edit the content note.

The tool writes `<stem>.take.json`, `topics.json`, `take-report.md` and `.judge-cache/` to `--out-dir`. Use `--report` to put the report elsewhere. A sibling `../Video/<stem>.{MP4,mp4,MOV,mov}` is probed with ffprobe for duration when it exists. A missing ffprobe is skipped. Nothing is written beside the footage.

Pass `--takes <out-dir>/topics.json` or `--takes <out-dir>/<stem>.take.json` to `reel.py prep` to put the matching topics above the clip transcripts in `prep.md`. Each row gives the clip ID and source seconds. These are candidate ranges, not final audio edges.

Thresholds: `resources/take-check.example.json`. `--config` may be that block, or a JSON object with the block under a top-level `take_check` key (a client's `reel-style.json` can carry it). Missing keys fall back to the defaults.

Exit codes: 0 done, 2 bad input or no takes found, 3 only with `--fail-on red` or `--fail-on yellow` when a take hits that level (`yellow` also fails on red). `--calibrate` never changes the exit code.

## The judge

`judge_cmd` in the config is the judge argv. The default is Claude Code in print mode on Sonnet, with no tools, no MCP servers, no settings sources (so no hooks or CLAUDE.md), no saved session, and a short judge system prompt:

```
claude -p --model claude-sonnet-5-5 --tools "" --strict-mcp-config --mcp-config '{"mcpServers":{}}' --setting-sources "" --disable-slash-commands --no-session-persistence --system-prompt "You are a strict scoring judge. Reply with one JSON object and nothing else."
```

The judge runs with its working directory set to a fresh empty temp dir, so no project instructions load. The prompt is written to stdin. Put `{prompt}` in an argv element to pass the prompt as an argument instead. A reply wrapped in markdown fences is fine; the tool reads the first JSON object that passes validation.

Grok through pi is the alternative judge:

```
--judge-cmd 'pi -p --no-tools --no-mcp --model xai/grok-4.7 --thinking low'
```

`--judge none` skips layer 2. `--jobs` runs judge calls in parallel (default 3). The tool retries a failed part once with "Reply with JSON only". If the judge is off or that retry fails, the part uses its own metrics. The other parts keep their results.

`max_part_s` is the speaking span that fits in a single call (default 240 seconds). Longer takes split at sentence ends, favoring long pauses. Parts usually last 90 to 240 seconds. A pause of `longest_pause_s` or more separates speech even when Whisper misses punctuation. It does not count as proof of a clean ending. A single uninterrupted sentence can exceed the limit. Each part sees a short excerpt on either side for context. The judge marks an idea that continues over a border so the tool can join the two windows.

With more than one window, one last judge call groups retakes by topic. It sees the windows, not the transcripts. Highest score wins; the judge breaks ties. An ID can occur only once. The tool drops unknown IDs and lists missing windows separately. If grouping fails or the judge is off, each window gets its own topic.

**Cache.** A valid judge reply is saved in `<out-dir>/.judge-cache/<sha256 of prompt + judge_cmd>.json`. A re-run with the same prompt and judge reads it and does not call the judge. A changed prompt template, transcript, context, kind, or judge command misses the cache by itself. `--no-judge-cache` neither reads nor writes it.

## Take kinds

Each take has a kind. It goes into the prompt and changes the rules.

| kind | what it is | rules |
|---|---|---|
| `tip` (default) | a standalone short point for a stranger | one idea, a hook and a payoff. The editor can lift a strong verbatim line from anywhere inside the window. A plain first line does not lower the judge score. `hook_max_s` still flags a long first sentence. |
| `episode` | walkthrough, progress update, tour: part of a project series the audience follows | references to the project, the client, "this room", or earlier visits are not `context_missing`. The first window opens on a clear line; no stranger hook needed. |
| `line` | a one-liner or reel opener | judged only on whether the line is clean and complete. |

Inference, per take: `line` when the take is not silent and its speaking span is under `min_window_s` (default 8 s). Otherwise `tip` when a stem token (split on `-` and `_`, any case) matches `tip_keywords` (default Tip), then `episode` when one matches `episode_keywords` (default Walkthrough, Walk, Progress, Update, Tour, Episode, Monthly). Otherwise `default_kind` (default `tip`; a business whose footage is mostly on-site project series sets `episode` in its config). A `line` take uses `min_line_s` (default 1.5 s) in place of `min_speech_s` as its red floor, so a short opener is not red for being short. `--kind` sets the kind for every take in the run.

## Windows and verdicts

A window is at least `min_window_s` long, holds one idea, opens on a clear line, and ends on a complete sentence. A take shorter than `min_window_s` cannot hold a full window, so its minimum is its own clean speaking span (from `clean_in` to the last word); such a take is not red for being short. Long takes are expected to hold several windows with rambles between them.

The code, after the reply:

- Snaps every window in/out to word boundaries. Drops a window that is shorter than the minimum (0.5 s slack), and keeps at most 3 per part. A short border fragment can join its other half to meet the minimum. Dropped windows are listed in `judge_dropped` with the reason.
- Checks each window's `hook_quote` and `payoff_quote` verbatim against the words in that window. A failed quote is nulled and listed in `judge_dropped`; the window stays.
- Picks the best window (highest score, earliest on a tie). `suggested_in` / `suggested_out` are its in and out. `structure_score` is its score (1 when there is no window).
- Enforces the verdict:
  - **red** only when there is no valid window. `use` is then `reshoot`, `blooper`, or `voiceover` (`cut`/`trim` become `reshoot`).
  - A judge **red** with a valid window becomes **yellow**, and `use: reshoot` becomes `trim`.
  - **green** needs a best-window score of 4 or 5 and no judge problem inside the best window; otherwise it becomes yellow. The code never raises a judge yellow to green.
  - Each correction is listed in `judge.corrections`; `judge.claimed_verdict` keeps what the judge said.
- Re-measures the soft metrics on the words inside the best window (`window_flags`). Whole-take soft flags stay in `flags` for reference, but a pause, filler run, or restart outside the best window does not lower the verdict. Problems outside the best window are listed with `in_best_window: false`.

Metric thresholds:

- **Hard (red):** silent (fewer than 4 words, every segment `no_speech_prob` over 0.6, or the whole text is "thank you" / "thanks for watching" / "you"), or speaking span under `min_speech_s` (4 s). Silent takes are `use: none` and the judge is not called.
- **Soft (yellow):** fillers over 4 per minute, more than 15% of words under 0.5 probability, a pause over 2.5 s, last word does not end a sentence, restarts over 3 per minute, and for `tip` only a hook longer than 6 s from the in-point.
- **Restarts:** a run of 4 to 6 words that repeats within 6 s, or a 3-word run said twice back to back ("the reason we the reason we do this"). A run made only of stopwords (I, you, we, it, the, a, to, be, is, going, gonna, ...) never counts, so "it is going to be" said twice is normal speech. Every restart is listed in `metrics.restarts`; the rate is `metrics.restarts_per_min`.

Without a judge, a short take uses whole-take metrics. A long take gets one window per part, marked `judged: false` with a null score. Read its local `metrics` and `flags` before cutting. A scored window wins over an unjudged one. With no scores the cleanest part wins. Metrics-only `use` is `cut` (green), `trim` (yellow), or `none` (red).

`use` from the judge may also be `voiceover` or `blooper`. Those mean the words are not this picture's A-roll, even if you keep the line.

## How to read the report

The **Topics** table gives the best take, source in-out, length, score, hook and other attempts for each topic. In `topics.json`, each entry in `topics` has a `topic`, `best` window and `other_attempts` list. Each `.take.json` keeps the window `id`, `topic` and `topic_best` in `judge.windows`. The `best` flag there is for the take as a whole.

The **Takes** table is sorted red, then yellow, then green, and within a color by structure score (highest first).

| column | meaning |
|---|---|
| take | transcript stem |
| kind | tip, episode, or line |
| length | file duration if ffprobe found it, otherwise the transcript end |
| verdict | worse of the hard metrics, the best-window metrics, and the enforced judge verdict |
| use | what to do with the take (from the judge, or from metrics alone) |
| in-out | the best window's source in and out, `mm:ss.s` |
| hook | the best window's hook quote, trimmed to 60 characters |
| top reasons | why it is not green |

Yellow and red takes are repeated below the table with every window (best marked), code corrections, the best-window flags, and judge problems with timestamps. "Takes of the same piece" groups stems that differ only by `-TakeN`, `-BCam`, `-PRIMARY`, `-Phone`, or `-False-Start`, and names the best: better verdict, then higher structure score, then fewer fillers. Use Topics to pick individual ideas from those takes.

`clean_in` in the JSON is the first word after slate chatter ("Ready?", "Yep.", "Action") in the first 8 seconds. For a short take without a judge, start there.

## Calibration

`--calibrate labels.json` checks the tool against what a reviewer did. The file is `{"<stem>": "ok" | "bad"}`: `ok` means a reviewer cut and posted or approved the take; `bad` means rejected, a false start, or a reshoot. After the run the tool prints a Calibration section and adds it to the report:

- counts of ok to green/yellow/red and bad to green/yellow/red;
- every **false red** (ok that came out red) and **false green** (bad that came out green), with the reason;
- stems in the file that were not in this run.

Use it after changing the prompt or thresholds. False reds are the expensive error: a usable take that nobody cuts. Keep the labels file outside the repo if the stems name a real project.

## Must not

- Edit, rename, move, or delete footage, transcripts, or anything in the input folder. This skill only writes to `--out-dir`.
- Publish, schedule, or upload a take.
- Change a content note's status, the kanban, or any brief. Report the score. A person decides what gets cut.
