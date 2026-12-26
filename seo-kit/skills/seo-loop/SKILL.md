---
name: seo-loop
description: >
  Run the weekly SEO check for one business. Crawl, measure speed and search,
  check last week's fixes, rank findings and open site PRs. Use for an SEO
  report, a scheduled run or the seo-engineer weekly job.
metadata:
  version: 0.2.0
---

# SEO loop

Work in one business repo. `K` is the plugin root, `T=tracking/seo`,
`C=$T/config.yaml`, `F=$T/fixes.jsonl` and `D=$(date +%F)`.
`scheduled: true` or `unattended` means headless. Never ask a question.
Skip missing sources with reasons. Continue the other checks. Reserve time
to write the report and completion file even if the job stops early.

## Steps

1. **Config.** Run `uv run "$K/scripts/seo_config.py" "$C"`. Read the config
   and SEO decisions. Require site, sitemap, brand and domains. On invalid
   config stop site work and report the missing setup. Interactive runs can ask.
2. **Snapshot.** Create `S=$T/snapshots/$D` and `$T/reports`.
   `P` is the newest older snapshot. Omit `--prev "$P"` on the first run.
   Keep settings fixed across weeks. Log any changes as decisions.
3. **Crawl.** Run `uv run "$K/scripts/site_crawl.py" --config "$C" --out "$S/crawl.json"`.
4. **Links.** If wanted, run linkinator with config `skip_links` exclusions
   into `$S/links.json`. The crawl already checks internal links.
5. **Speed.** Run `uv run "$K/scripts/lighthouse_run.py" --config "$C" --out "$S/lighthouse.json"`.
   Use three runs and the median. Label these lab results. LCP changes up
   to 1000 ms and performance changes up to 5 points are noise.
6. **Search Console.** With existing read access only, run
   `env -u GA4_OAUTH_CLIENT uv run "$K/scripts/gsc.py" all --config "$C" --out "$S/gsc.json"`.
   To keep interactive login disabled, never pass --oauth-client.
   Without access, skip and list the grant in `needs_a_person`.
7. **Bing.** With `BING_WEBMASTER_API_KEY`, run
   `uv run "$K/scripts/bing.py" all --config "$C" --out "$S/bing.json"`.
   Reuse today's file if present. Otherwise record missing access.
8. **AI answers and citation ranking** belong to `aeo-loop`. Never start a paid battery here.
9. **Diff.** Run `uv run "$K/scripts/seo_diff.py" --prev "$P" --curr "$S" --out "$S/diff.md"`.
10. **Check last fixes.** Use the shared steps below with `kind=seo`.
11. **Rank.** Read the diff and crawl. Put indexing blocks first
    (sitemap non-200 or noindex, canonical mismatch, blocked robots).
    Next put falling pages with impressions and page-two opportunities,
    then slow offer and contact pages, then the rest. Limit to ten.
    Give the path, proof, effort (S/M/L) and owner. Label hypotheses.
12. **Report.** Write `$T/reports/$D.md` with the headline, ranked findings,
    check table, skips, `needs_a_person` and one next action.
    Append the date, key numbers and report path to the SEO results table
    linked from `memory/MEMORY.md`. Log the session in `memory/logs/$D.md`.
13. **Open PRs and finish.** Follow the rules below. Add PR links and any
    blockers to the report. Write `$T/last-run.json` last.

## Check last fixes (both loops)

Run `uv run "$K/scripts/fix_ledger.py" summary --ledger "$F"`.
For each open PR of this kind run `gh pr view "$url" --json state,mergedAt`.
Only for MERGED with a merge date run the first command below. Use the
date part of mergedAt. Leave closed, unmerged PRs out of measurements.
Flag lookup errors and closed PRs for a person. A confirmed closed PR
no longer counts as open for duplicate checks. When a deploy log or the site
shows a later live date, record it with the second command: check days count
from it. Then check this kind once.

```sh
uv run "$K/scripts/fix_ledger.py" merged --ledger "$F" --id "$id" --date "$merged_date"
uv run "$K/scripts/fix_ledger.py" live --ledger "$F" --id "$id" --date "$live_date"
uv run "$K/scripts/fix_ledger.py" check --ledger "$F" --kind "$kind" \
  --snapshot "$S" --out "$S/checks-$kind.json"
```

Put the printed table under **Did last fixes work?** in the report.
A fix with `check_days` is measured only that many days after it goes live,
so it shows here only when due. `(early)` means a later check still comes:
report it, but take no action on it. If the business keeps `$T/CHANGES.md`,
write the date, value and verdict in that change's result.
Compare with the proposal baseline. A change must exceed the noise floor
to count as `moved` (target direction) or `worse` (wrong direction).
Use zero for crawl counts, 10% of baseline for Search Console (at least one
place for positions) and 0.05 absolute for AI rates. Use the lab thresholds above for speed.
A merge can precede deployment.
Flag uncertain deployments or changed measurement settings.

**Keep what worked.** Use the decisions file linked from memory or
`tracking/seo/decisions.md`. If absent create it with `# SEO decisions`
and "These measured fixes may be proposed again as PRs without asking."
Under `## Fix types that work` append one line per new final `moved` result
with date, fix type, ID, PR, metric and before/after. Never override a veto.
For `no-effect` (three consecutive flat checks, or flat on the last check
day) or a final `worse` write
"propose revert or drop" in the report for a person. Never revert.
Check `flat` and `no-data` again next week.

## Scheduled PRs (both loops)

- Headless runs open PRs for the top eligible fixes, including new types.
  Obey business vetoes. Use `loop.max_prs` (default 2, hard cap 2,
  zero for report only) per job. Interactive runs can use approved types
  and ask before new ones.
- Only change files in the site repo. Exclude server, DNS, CDN, access,
  forms, outreach and paid tools. Put those in `needs_a_person`.
  Never merge, push the default branch, deploy, log in, submit forms
  or request indexing (including IndexNow). No paid AI calls without
  `ai_budget_ok: true`. The default is false.
- Read all open ledger entries across both kinds. Match type, paths and
  PR scope. Skip covered work or uncertain overlap. If the ledger cannot
  be read or updated, stop PR work. An absent ledger starts empty.
- Check `site_repo`, clean `git status --porcelain`, a remote, the fetched
  `loop.pr_base` (default main) and existing PR access. Missing or dirty
  repo, no remote, unavailable base or access means no PR. Report why.
  Use `seo-fix` for one coherent batch per branch. Run lint and build
  before push. If either fails or cannot run, stop PR work and report why.
- Before editing, select a metric from `scripts/fix_ledger.py` and read
  today's numeric baseline using its field map. Skip if unavailable.
  For each PR immediately record its URL, unique slug, target and scope.
  Add `--page` for a page-specific crawl count. Never reuse a slug.
  For `gsc.*` metrics add `--check-days 14,28,56`: search needs weeks to
  move, so weekly checks would call a good fix dead too soon.

```sh
uv run "$K/scripts/fix_ledger.py" add --ledger "$F" --id "$id" --kind "$kind" \
  --pr "$url" --metric "$metric" --baseline "$baseline" --target "$direction" \
  --snapshot "$S" --note "$fix_type_and_paths"
```

## Completion file (both loops)

Replace the file with one JSON object. Use empty lists, zero and an empty
map when needed. Keep business data in the business repo. Exclude raw
Lighthouse reports and credentials.

| Key | Value |
|---|---|
| date | YYYY-MM-DD |
| report | Business-relative report path |
| prs_opened | List of PR URLs opened this run |
| fixes_checked | Integer count of check rows for this kind |
| verdicts | Map of verdict to integer count from those rows |
| skipped | List of reasons, including blockers |
| needs_a_person | List of actions, including PR reviews |
