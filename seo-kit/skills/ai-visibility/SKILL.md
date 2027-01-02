---
name: ai-visibility
description: >
  Run the business's fixed battery of buyer questions through AI engines with
  web search on (OpenAI, Perplexity, Gemini, Anthropic APIs), and log whether
  the business is named, where, which sites are cited, and any dollar figures
  to check by hand. Tracked week over week. Use when someone asks "are we
  showing up in ChatGPT / Perplexity / AI answers", "AI visibility", "GEO",
  "AEO", "what does AI say about us", or when aeo-loop reaches its AI step.
metadata:
  version: 0.1.0
---

# AI visibility

Script: `<kit>/scripts/ai_visibility.py`. Business files: `tracking/seo/prompts.yaml` (the questions), `tracking/seo/ai-visibility.jsonl` (every answer, append-only), `tracking/seo/snapshots/<date>/ai.json` (the summary).

Only make paid calls with `ai_budget_ok: true` and an enabled engine with a key.
In a scheduled run use the existing battery. If it is missing or needs review,
skip with a reason and put setup in `needs_a_person`. Never wait for a reply.

## First time

1. Copy `<kit>/templates/prompts.yaml` to `<biz>/tracking/seo/prompts.yaml`. Rewrite the questions from the pack: what each persona would really ask an assistant (who to hire, what it costs, X vs Y, how to do the job). 15 to 25 questions. Mix: about a quarter branded ("what is `<brand>`"), the rest category, cost and comparison. Show them to the person before the first paid run.
2. In `config.yaml` → `ai_engines`, enable the engines that have a key in the environment, and set each `model` from the vendor's current docs. Never guess a model id.
   One OpenRouter key can stand in for all four vendor keys; set `models` and keep `search: native` so each model uses its own provider's web search.
3. `--dry-run` first: it prints the engines, skipped engines and the call count. Calls = prompts × engines × runs.

## Run

```
uv run <kit>/scripts/ai_visibility.py --config <biz>/tracking/seo/config.yaml \
  --prompts <biz>/tracking/seo/prompts.yaml --log <biz>/tracking/seo/ai-visibility.jsonl \
  --out <snapshot>/ai.json --runs 3 --max-calls 300
```

Three runs per question, because answers vary run to run. Keep the questions fixed week to week; changing them breaks the trend (log any change as a decision).

## Read the result

- **Mention rate** per engine (share of answers that name the business) and **citation rate** (share that link our domains). These are the trend lines.
- **Top cited domains:** where the engines get their answers. Domains that keep showing up and do not mention the business are the off-site gap (directories, review sites, lists, forums). In one study of brands, web mentions correlated with AI visibility (0.66–0.71) more than domain rating did; correlation is not cause ([Ahrefs, 2025-12-12](https://ahrefs.com/blog/ai-brand-visibility-correlations/)). Put the gap list in `needs_a_person`.
- **Unverified figures:** dollar amounts near the business name that are not in the facts file. Check each by hand. A wrong price or old fact in AI answers can come from an old page, an old directory listing or a stale cache: find the source domain in the log row. On our own site, fix it with `seo-fix`. On another site, put it in `needs_a_person`.

## Say this in every report

API answers with web search are a proxy. The consumer apps (ChatGPT, Google AI Overviews, Copilot) can answer differently. Bing Webmaster Tools has an AI Performance report for citations in Copilot, Bing's AI summaries and some partners; read it by hand if the person has access ([Bing, 2026-02-10](https://blogs.bing.com/webmaster/February-2026/Introducing-AI-Performance-in-Bing-Webmaster-Tools-Public-Preview)). Search Console has a generative AI performance report for AI Overviews and AI Mode with impressions, clicks and average CTR ([Google, 2026-12-01](https://developers.google.com/search/blog/2026/12/search-generative-ai-insights)); read it by hand too.

Bing's AI Performance report also has preview views for intents, topics and citation share (your share of all citations for a grounding query; [Bing, 2026-06-16](https://blogs.bing.com/search/2026/6/New-AI-Visibility-Insights-in-Bing-Webmaster-Tools-Intents-Topics-Citation-Share-Compare/)). Treat them as directional, not as a ranking.

## What moves citations (evidence, short)

- Cited sources, quotations and specific statistics in the page text ([GEO paper](https://arxiv.org/abs/2311.09735), Aggarwal et al., KDD 2024). Keyword stuffing gave little to no improvement in the same tests.
- Mentions on other sites (correlation studies; not proven causal).
- Being indexed at all. Google requires it for AI Overviews ([Google, updated 2026-12-02](https://developers.google.com/search/docs/fundamentals/ai-optimization-guide)). Check Bing too, for Copilot.
- llms.txt: no measured effect in a study of about 300,000 domains ([SE Ranking, 2026-10-15](https://seranking.com/blog/llms-txt/)). Cheap to keep, not a lever.
More detail: `<kit>/references/ai-visibility-audit.md`.
