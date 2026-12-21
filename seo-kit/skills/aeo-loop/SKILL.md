---
name: aeo-loop
description: >
  Weekly AEO loop for one business. Check AI answers, citations, indexing,
  entity markup and citable content. Rank fixes and open site PRs.
metadata:
  version: 0.2.0
---

# AEO loop

Read `skills/seo-loop/SKILL.md` for the shared check, PR and completion
rules. Run this checklist only. `scheduled: true` or `unattended` is headless.
Never ask. Skip missing data with reasons. Finish even on a blocked run.

1. **Config.** In the business repo set `T=tracking/seo`, `C=$T/config.yaml`,
   `F=$T/fixes.jsonl`, `D=$(date +%F)` and `kind=aeo`. `K` is the plugin root.
   Run `uv run "$K/scripts/seo_config.py" "$C"`. Require site, sitemap, brand
   and domains. If invalid, stop site work and write the report and summary.
2. **Snapshot.** Create `S=$T/snapshots/$D` and `$T/reports`. Share today's
   files with SEO. Use the newest older dir as `P`. Run jobs in sequence.
3. **AI battery.** Load `ai-visibility`. Only with `ai_budget_ok: true`,
   an enabled engine with an environment key and a fixed `$T/prompts.yaml`,
   dry-run to check calls, then run the battery into `$S/ai.json`.
   Reuse today's result. Never repeat paid calls on retry. If blocked,
   say "AI battery skipped" and why. Continue all free checks.
4. **Bing.** Reuse `$S/bing.json` or, with `BING_WEBMASTER_API_KEY`, run
   `uv run "$K/scripts/bing.py" all --config "$C" --out "$S/bing.json"`.
   Check `crawl_issues` and `pages[].url_info` for Copilot discovery issues.
   Missing rows do not prove exclusion. Flag uncertain indexing for a person.
5. **Free site checks.** Reuse `$S/crawl.json` or run
   `uv run "$K/scripts/site_crawl.py" --config "$C" --out "$S/crawl.json"`.
   Inspect JSON-LD types, entity IDs and issues. Check `llms_txt.status`
   for presence only. Read public page text or site source for answers,
   linked sources, verified stats and quotes. Use the fixed questions even
   without AI access. Check `gsc.json` inspections if available.
6. **Diff.** Run `uv run "$K/scripts/seo_diff.py" --prev "$P" --curr "$S" --out "$S/diff-aeo.md"`.
   Omit `--prev` on the first run. Compare Bing crawl issues and URL details
   separately. Compare per-engine mention and citation rates on like runs.
7. **Check last AEO fixes.** Follow "Check last fixes" in `seo-loop`,
   including `gh pr view` and `merged`. Run the check once with `--kind aeo`.
   Keep what worked in decisions and flag regressions. Never auto-revert.
8. **Rank AEO fixes** in this order. Give path, proof, effort and owner.
   - Pages excluded from Bing or Google and confirmed indexing blocks.
   - Wrong facts or prices. Compare `unverified_figures` with the facts
     file and log sources. A flag needs review before it counts as an error.
   - Entity schema gaps, such as conflicting Organization IDs.
   - Pages missing a direct answer, linked source, statistic or quotation
     for a top battery question. Use facts-file numbers and quotes only.
   - Off-site gap domains from `top_cited_domains` and the answer log.
     List only in `needs_a_person`. No outreach, login or forms.
9. **Report.** Write `tracking/seo/reports/<date>-aeo.md`. Include trends,
   "Did last fixes work?", ranked fixes, skips, `needs_a_person` and one
   next action. API answers can differ from the consumer apps.
10. **PRs.** Apply "Scheduled PRs" in `seo-loop`. Use `seo-fix` for up to
    `loop.max_prs` batches. Skip open duplicates across SEO and AEO.
    Never merge or request indexing.
    For each URL run `fix_ledger.py add` with `--kind aeo` and today's
    baseline (such as `crawl.issues.jsonld_entity_no_id` or `ai.citation_rate`).
    Add PRs and blockers to the report.
11. **Finish.** Write `tracking/seo/last-run-aeo.json` using the shared
    completion schema. Include date, report, prs_opened, fixes_checked,
    verdicts, skipped and needs_a_person.
