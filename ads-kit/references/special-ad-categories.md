# Special ad categories: housing, employment, credit

ads-kit's own text (MIT). Read this before you set up, build or review ads for a business whose ads may be about homes, jobs or credit. The rules below were checked against the official Meta and Google pages listed at the end, on **2026-11-30**. Platforms change these rules: when a platform page says something else, the platform page wins, and you say so in the report.

## What it is

Meta and Google limit how ads for housing, jobs and credit may pick their audience, so that an ad for a home, a job or a loan does not leave people out by age, gender, family, where they live in a small area, or other traits the law protects. On Meta, the campaign must also **declare** its category. An undeclared campaign in one of these categories is an account-level risk, not only an ad rejection.

## Who decides

**A person picks the category for each business.** The agent never picks it alone and never changes it.

- `none`: the ads are not about housing, jobs or credit.
- `housing`: ads to sell or rent homes, homesites or lots, apartments, and similar offers. Example: "Acme Homes" (made up) sells homesites in a new neighbourhood, so its category is `housing`.
- `employment`: job ads, hiring events, recruiting.
- `credit`: loans, credit cards, financing and other financial products (Meta calls this "financial products and services"; it replaced the older "credit" value in January 2025).

**UNCONFIRMED: the exact scope of housing.** Meta's Business Help Center pages that list what counts as housing did not load when these rules were checked. It is not confirmed whether homesites and lots, home insurance, mortgages and home improvement fall under housing, or (for mortgage and home insurance) under financial products and services. When unsure, the person asks before any ad runs, and picks the stricter answer.

Where it is stored:

- `tracking/ads/config.yaml`: `special_ad_category` and `special_ad_countries` (the countries the ads reach, ISO two-letter codes, default `[US]`).
- mktdata (when live): the owner sets the same two values on the Settings screen (`set_config`, owner only, screen only). `get_config` shows them. **mktdata then checks every new ad (`create_ad`) and every restart (`restart_ad`) against the rules below before it runs, and refuses one that breaks a rule.** The agent never calls `set_config`.

## The rules (category not `none`)

### Meta

- The **campaign declares the category**: `special_ad_categories` holds `HOUSING`, `EMPLOYMENT` or `FINANCIAL_PRODUCTS_SERVICES` (an older campaign may show `CREDIT`), and `special_ad_category_country` lists every country the ads reach. A person sets this when they make the campaign.
- **Age**: 18 to 65+, no narrower.
- **Gender**: all genders.
- **Location**: country, region or city, or a radius around an address or a pin. The radius is **at least 15 miles (25 km)** in the US and Canada, and at least 15 km in Europe. **No ZIP or postal codes**, and none of these location types: sub-city, neighbourhood, sub-neighbourhood, metro area, small geo area, electoral district. **No excluded locations.**
- **Detailed targeting**: no behaviors, no demographics (life events, family status, income, education, work, relationship status and the like), and no detailed-targeting exclusions. Interests only from Meta's own approved list for these categories.
- **Audiences**: no lookalike audiences (and no lookalike expansion), and no saved audiences. Custom audiences (website visitors, a customer list) may be included or excluded; a customer list must be one Meta marks eligible for these campaigns. Special Ad Audiences were retired in 2022. Advantage+ audience is fine within the same limits.
- API answers to know: error `2909035` = a targeting rule was broken; `2859024` = a business admin must first accept Meta's non-discrimination certification.

### Google Ads

- Google's personalized-advertising policy covers housing, employment and consumer finance ads aimed at the **US and Canada**.
- **Not allowed**: targeting or excluding by **age, gender, parental status or marital status**, and **ZIP / postal code** targeting. (A Canadian FSA, the first three characters of a postal code, is allowed.)
- **Allowed**: city and country targeting, a radius of **at least 1 km**, household income, homeownership, in-market and affinity audiences.
- Customer Match and remarketing lists are restricted only when built from age, gender, family or ZIP signals. The advertiser answers for that; nobody can check it from outside, so flag it for the person.
- Google has **no campaign setting that declares the category**. Google enforces it by reviewing the ads. So on Google only the targeting is checked.

## What each skill does

| Skill | With a category set |
|---|---|
| `ads-setup` | Asks the category in plain words (above), with "a person decides; when unsure, ask". Writes it and the countries to `config.yaml`. mktdata live: compares with `get_config`; different or missing → `needs_a_person`: "set the special ad category to `<x>` and the countries to `<y>` on the mktdata Settings screen (owner)". |
| `ads-build` | Builds audiences inside the rules: a radius around the site of at least 15 miles / 25 km on Meta and at least 1 km on Google; no age, gender, parental-status or ZIP targeting; no lookalikes; broad interests only, from Meta's approved list. The Meta campaign in `plan.md` declares the category and the countries; a person makes it that way. |
| `ads-review` | Flags a live Meta campaign without the category, and any targeting that breaks a rule, at the top of the review and in `needs_a_person`. Proposes no `create_ad` or `restart_ad` into such a campaign (mktdata would refuse it). |
| `ads-tracking-check` | Reports the category state: what config says, what `get_config` says, and whether the live Meta campaigns declare it. |

## mktdata refusal codes

When mktdata refuses a change for these rules, `get_proposal` / `list_actions` show `failed` with one of these codes (`mktdata-requests.md`). The category name comes first: `housing_rule_age`, `employment_rule_age`, `credit_rule_age`.

| Code | Meaning | Fix (a person, in the ad platform) |
|---|---|---|
| `<category>_rule_category_missing` | The Meta campaign does not declare the category | Set the special ad category on the campaign |
| `<category>_rule_country` | The Meta campaign's category countries do not cover every country in Settings | Add the countries on the campaign |
| `<category>_rule_age` | Age narrower than 18 to 65+ (Google: an age band excluded or left out) | Open the age range |
| `<category>_rule_gender` | Not all genders | Target all genders |
| `<category>_rule_parental_status` | Google: parental status targeting | Remove it |
| `<category>_rule_zip` | ZIP or postal codes, or another banned small-area location | Use a city, region or a radius |
| `<category>_rule_radius` | Radius too small (Meta under 15 mi / 25 km, 15 km in Europe; Google under 1 km) | Widen the radius |
| `<category>_rule_location_exclusion` | Meta: an excluded location | Remove the exclusion |
| `<category>_rule_detailed_targeting` | Meta: behaviors, demographics or detailed-targeting exclusions | Remove them |
| `<category>_rule_lookalike` | Meta: a lookalike audience or lookalike expansion | Remove it |
| `<category>_rule_audience` | Meta: a customer list not eligible for these campaigns | Remove it or use an eligible list |
| `special_check_unavailable` | mktdata could not read the targeting, or could not judge it, so it did not run the change | Try again later; if it repeats, a person checks the ad set |

mktdata also notes warnings that do not block: interests (it cannot check Meta's approved list), a customer list whose eligibility is unknown, an ad set not tuned for the category, and Google customer lists or interest audiences. Put them in the review for a person to check.

## Sources (official pages, checked 2026-11-30)

- Meta Marketing API, special ad categories: https://developers.facebook.com/docs/marketing-api/audiences/special-ad-category/
- Meta Marketing API, campaign fields (`special_ad_categories`, `special_ad_category_country`): https://developers.facebook.com/documentation/ads-commerce/marketing-api/reference/ad-campaign-group
- Meta Marketing API, real-estate ads: https://developers.facebook.com/documentation/ads-commerce/marketing-api/real-estate-ads
- Meta advertising standards, discriminatory practices: https://transparency.meta.com/policies/ad-standards/unacceptable-content/discriminatory-practices/
- Meta advertising standards, financial services: https://transparency.meta.com/policies/ad-standards/restricted-goods-services/financial-services/
- Meta, Special Ad Audiences retired: https://developers.facebook.com/blog/post/2022/08/15/updating-special-ad-audiences-for-housing-employment-and-credit-advertisers/
- Google Ads policy, personalized advertising: https://support.google.com/adspolicy/answer/143465
- Google Ads policy: https://support.google.com/adspolicy/answer/16700442
- Google Ads policy: https://support.google.com/adspolicy/answer/9997418
- Google Ads API v26, campaign fields (no category field): https://developers.google.com/google-ads/api/fields/v26/campaign

This page is a working summary for the agent, not legal advice.
