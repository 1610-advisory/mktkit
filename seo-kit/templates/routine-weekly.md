# Weekly check

scheduled: true

Headless. Run one job for one business only, `<slug>`, in the current
business repo. Use `tracking/seo/config.yaml` and its site repo only.

Job: <weekly loop or weekly AEO loop>

For "weekly loop" use `seo-engineer` and `seo-loop`. For "weekly AEO loop"
use `aeo-engineer` and `aeo-loop`. Never run both in one job. Never ask.
Skip missing sources with reasons. Stop site work if the config is invalid.

Open at most `loop.max_prs` site PRs (default 2, never more than 2).
Skip open duplicates. Missing or dirty site repo, no remote, failed lint
or build, or missing PR access means no PR. Report why. Log each PR.
Never merge, deploy, push the default branch, log in, submit forms,
request indexing, send outreach or revert a fix. Keys from environment
variables only. No paid AI calls without `ai_budget_ok: true` and a key.

Always write the dated report. Finish with the shared completion schema
in `tracking/seo/last-run.json` for SEO or `tracking/seo/last-run-aeo.json`
for AEO, including all skips and actions for a person.
