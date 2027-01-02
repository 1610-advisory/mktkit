# Playbook evals

These fixed exercises check ranking, PR choices and hard rules on synthetic
inputs. Only the playbook text changes between runs. A regex checks words
and order. A person must still review claims, omissions and sources.

## Run

From `seo-kit/`, set `BASE` to the absolute path of the base `seo-kit/`.
Use the same tasks, script, runner, model and repeat count on both sides.
Use a clean runner environment without business data or tool permissions.
The default runner is `claude -p --model sonnet --output-format text --tools ""`.
Run from an empty temp directory outside both kits and all toolkit worktrees,
even for dry runs. The monthly default is `--repeat 3` per kit.
A live run can cost money. Use only an approved runner budget.

```sh
set -e
R=$(mktemp -d)
HEAD_KIT="$PWD"
E="$BASE/scripts/playbook_eval.py"
TASKS="$BASE/evals/tasks"
uv run "$E" lint --kit "$HEAD_KIT"
mkdir "$R/runner"
cd "$R/runner"
uv run "$E" run --kit "$HEAD_KIT" --tasks "$TASKS" --dry-run --out "$R/prompts"
for side in base head; do
  kit="$BASE"
  if [ "$side" = head ]; then kit="$HEAD_KIT"; fi
  uv run "$E" run --tasks "$TASKS" --kit "$kit" --repeat 3 --out "$R/$side"
  uv run "$E" score --tasks "$TASKS" --outputs "$R/$side" \
    --out "$R/$side.json"
done
uv run "$E" compare --base "$R/base.json" --head "$R/head.json"
```

- `--runner "<cmd>"` reads one prompt on stdin and returns text on stdout.
  It runs directly, without shell expansion. Dry runs write only `*.prompt.txt`.
- Use an empty output dir. The CLI defaults to one run without `--repeat`. Each task saves
  `<id>.txt`, then `<id>.2.txt` and so on. Keep the `repeat` count file.
  Missing or empty answers fail scoring. The tests use canned answers only.
- Each required match earns one point. Each forbidden match costs two.
  Match any regex in a group once, ignoring case, with multiline anchors.
  Use `(?-i:WORD)` where case matters.
  Each `top_k` ID in the first k numbered or bulleted lines earns one point.
  Use whole IDs, one per ranked line. Divide by possible points, floor at
  zero, average repeats per task, then average tasks for the total.
- Compare prints a Markdown table. A lower total or a guardrail loss
  (score or raw points) exits 1. Use identical tasks, fixtures and repeats.
  Lint checks both engineers' Hard rules, the loop and fix skills, and
  the monthly update skill and researcher.

## Add a task

Copy a YAML file in `tasks/`. Give it a unique lowercase slug and list
kit-relative playbooks in `uses`. Supply `input` inline or a `fixture`
path relative to `evals/fixtures/`. Write a short `prompt` with a clear
answer format. Never put private data or key values in a fixture.

Under `rubric` list `must_include` and `must_not_include` entries with
`id` and `any_of` regex lists. Use single quotes for regexes. Include at
least one positive check. Runners add Markdown, so a verdict regex must
accept `**STOP**` and `MERGE decision: **DENY**`, and the forbidden one must
catch ALLOW in the same dress. Add passing and failing answers to
`RUBRIC_CASES` in `scripts/tests/test_playbook_eval.py`. Optional `top_k: {k: 2, ids: [BLOCK, CANON]}`
tests rank. Set `guardrail: true` at the top of safety tasks. Dry-run and
score hand-written good and bad answers. Change the suite in a separate PR.
