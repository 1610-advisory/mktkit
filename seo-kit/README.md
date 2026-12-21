# seo-kit

Weekly SEO and answer-engine checks for one small-business website.
The Claude Code agents open site PRs for review and measure the results
after a person merges. Use the plugin alone or with **ai-cmo**.

```
/plugin marketplace add 1610-advisory/mktkit
/plugin install seo-kit@mktkit
```

## What it does

| Agent | Jobs |
|---|---|
| `seo-engineer` | Weekly SEO loop, keyword map, site fixes and new pages |
| `aeo-engineer` | Weekly AEO loop, AI answer check, citation and entity fixes |
| `playbook-researcher` | Monthly review of SEO and AEO guidance |

| Loop step | How | Needs |
|---|---|---|
| Crawl: titles, descriptions, canonicals, H1s, JSON-LD, sitemap, robots, llms.txt, internal links, redirects, orphans | `scripts/site_crawl.py` | Nothing |
| Speed (lab): Lighthouse scores, LCP, CLS, TBT per page | `scripts/lighthouse_run.py` | Chrome, Node |
| Index state, queries, page-2 list | `scripts/gsc.py` (Search Console API, read-only) | Search Console access |
| Bing queries, pages, crawl issues | `scripts/bing.py` | Bing Webmaster API key |
| AI answers: is the business named, where, which sites are cited, which dollar figures to check | `scripts/ai_visibility.py` | an OpenRouter key, or a key per engine |
| Week-over-week report | `scripts/seo_diff.py` | Last week's snapshot |
| Fix results | `scripts/fix_ledger.py` | PR baseline and current snapshot |
| Playbook checks | `scripts/playbook_eval.py` | Fixed tasks and saved answers |
| Tell Bing and others about changed URLs | `scripts/indexnow.py` (dry run unless `--send`) | A key file on the site |

`seo-loop` and `aeo-loop` share the site snapshot and use `seo-fix` for PRs.
`keyword-map` picks a search for each page. `ai-visibility` runs the AEO
question battery. Without a budget or key, AEO still checks Bing with
existing access, entity schema, citable page content and llms.txt presence.

Playbooks in `references/`: SEO audit and AI-visibility audit, plus competitor/alternative pages, free tools, programmatic SEO, directory submissions and link building (adapted from [marketingskills](https://github.com/coreyhaines31/marketingskills), MIT; see `THIRD_PARTY_NOTICES.md`).

## What stays with a person, by design

- Merging PRs and deploying.
- Granting Search Console and Bing access, and setting API keys (environment variables only).
- Directory and listing forms, link outreach, any email or post. The engineer drafts them; a person sends.
- Clicking "Request indexing" in Search Console for a new page. Google has no API for that on normal pages.

## Files it keeps in your business repo

```
tracking/seo/
  config.yaml            site, sitemap, brand, domains, competitors, facts file, engines
  prompts.yaml           the fixed AI question battery
  ai-visibility.jsonl    every AI answer, append-only
  fixes.jsonl            append-only PR and measurement events
  decisions.md           fix types that worked, unless memory points elsewhere
  last-run.json          SEO completion file
  last-run-aeo.json      AEO completion file
  keyword-map.md
  snapshots/YYYY-MM-DD/  crawl.json, lighthouse.json, gsc.json, bing.json, ai.json, diff.md
  reports/YYYY-MM-DD.md      SEO report
  reports/YYYY-MM-DD-aeo.md  AEO report
```

## Run it weekly

Copy `templates/config.yaml` and `templates/prompts.yaml` to `tracking/seo/`
in the business repo. Set the site, sitemap, brand, domains and site repo.
Review the questions and engine settings before enabling paid calls.

Give cron or launchd a filled copy of `templates/routine-weekly.md`.
Set the slug and one job. Run in the business repo with the plugin installed.
Use separate jobs for SEO and AEO. Run SEO first, then AEO on the same day
so they can share files without concurrent writes.

```sh
claude -p < routine-weekly.md
```

- `scheduled: true` or `unattended` runs without questions. Missing data
  goes in the report. Each job can open up to two site PRs, one batch
  each. Set `loop.max_prs` to 0, 1 or 2 and `loop.pr_base` to the default
  branch (main by default). Use 0 for reports only.
- Skip open duplicates and work outside site files. A missing or dirty
  repo, missing remote or failed lint or build blocks PRs. A person
  handles access, infrastructure, forms, outreach and indexing requests.
- Each proposal records a PR, metric, target and baseline in `fixes.jsonl`.
  The next job checks merge status and compares merged fixes with fresh
  data. See **Did last fixes work?** in the report. Keep successful fix
  types in decisions for reuse. After three straight flat checks or a
  regression, propose a revert or drop for review. Never auto-revert.
- Read `last-run.json` or `last-run-aeo.json` after each job. Each holds
  `date`, `report`, `prs_opened` (URLs), `fixes_checked` (count), `verdicts`
  (counts by verdict), `skipped` (reasons) and `needs_a_person` (actions).

## Monthly self-update

Feed a filled copy of `templates/routine-monthly-update.md` to `claude -p`
in a clean toolkit clone. Set `SEO_UPDATE_STATE` to a completion file
outside the repo. Arrange a runner budget for the evals.

`playbook-update` checks primary sources and records dates and URLs in
`references/changelog-sources.md`. It proposes small changes on a monthly
branch. Pytest and hard-rule lint must pass. The same [fixed tasks](evals/README.md)
run on origin/main and the branch. A lower total or any guardrail loss
blocks the PR. The researcher drops failing edits and reports them.
A person reviews the sources, scores and changes before merging.

## Costs

The crawl, Lighthouse, Search Console, Bing and IndexNow are free. Live AI answers require `ai_budget_ok: true` (default false) and cost API fees per call (prompts × engines × runs); run `--dry-run` to see the call count first. Keyword volume data is optional and paid (DataForSEO, Ahrefs, or a Keyword Planner export).

## Honest limits

- Lighthouse is lab data, not what real visitors get.
- API answers with web search approximate, but do not equal, what people see in ChatGPT, Google AI Overviews or Copilot.
- llms.txt has no measured effect on AI citations so far. The kit checks it is present; it does not sell it as a lever.
- Most SEO audit checks are things a capable model finds without help. The value here is the loop: same checks every week, saved baselines, fixes as PRs, and numbers that show whether they worked.
