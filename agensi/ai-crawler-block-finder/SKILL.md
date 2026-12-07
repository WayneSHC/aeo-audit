---
name: ai-crawler-block-finder
description: Checks whether AI search crawlers can actually reach and read a web page. Compares what robots.txt declares with what the server really returns to 26 AI crawler user agents (OAI-SearchBot, ChatGPT-User, PerplexityBot, Claude-SearchBot, GPTBot, Google-Extended and more), and catches CDN or WAF blocks, intermittent bot challenges, pages thinned out only for bots, JavaScript-only empty shells and broken JSON-LD. Use when someone gives a URL and asks why ChatGPT or Perplexity can't find or cite their site, whether to allow GPTBot or OAI-SearchBot, or wants a technical AEO or GEO audit of a page.
---

# AI Crawler Block Finder

Finds out whether AI search engines can **reach** a page and **read** it. Most tools only read robots.txt. The real blocking usually happens elsewhere, in the CDN or firewall, and it often hits one crawler and not another. This skill tests both layers and reports them separately.

## Ground rules

- **Every number in the report comes from `scripts/audit.py`.** Don't estimate, eyeball or invent figures. Your job is to run it, read its JSON, rank the findings and explain them plainly.
- **Only audit sites the user owns or is allowed to test.** The script sends a few dozen read-only requests, labelled as audit traffic.
- **Never change the site.** Don't write to robots.txt, edit a CMS or submit anything. Give suggested changes, with robots.txt edits as a diff, and let a person decide.
- **Answer in the user's language.** If they write in Chinese, use Traditional Chinese with Taiwan terminology unless they wrote in Simplified Chinese.

## Requirements

- Python 3.10 or newer, and network access to the site being audited.
- Recommended: uv. `uv run --script scripts/audit.py <URL>` reads the three packages declared at the top of the script (httpx, protego, beautifulsoup4) and installs them into a throwaway environment.
- Without uv: `python3 -m pip install httpx protego beautifulsoup4`, then `python3 scripts/audit.py <URL>`.
- No API keys and no accounts.

## Network access

`scripts/audit.py` contacts **only the site being audited**:

- One GET for `/robots.txt` and one GET for the page, with a desktop browser user agent.
- For each of the 26 AI crawlers that robots.txt does not already block: 3 GETs of the same page, 1.5 seconds apart, using that crawler's user-agent string plus the suffix `(+aeo-audit; open-source AEO auditor)`, so the site can tell these are audit requests. The 4 crawlers whose vendors say they may ignore robots.txt are tested even when robots.txt blocks them. That's at most 80 requests in total. `--confirm 1` cuts it to at most 28, and `--skip-probe` sends only the first 2.
- Nothing else. It contacts no other host, sends no telemetry, uploads nothing and reads no environment variables. The only file it writes is its JSON output.

`scripts/build_report.py` makes no network requests at all.

## Workflow

### 1. Confirm the target

Ask which URL to audit. If you only get a domain, audit the home page, but point out that AI engines usually cite product, pricing and FAQ pages, not the home page, and offer to audit those too (one run per URL). Confirm the user owns the site or has permission to test it.

### 2. Run the audit

```bash
uv run --script scripts/audit.py https://example.com/pricing -o audit.json
```

| Option | What it does |
|---|---|
| `-o PATH` | Where to write the JSON (default: `aeo-audit-<host>-<date>.json`) |
| `--confirm N` | Requests per crawler (default 3). CDN bot detection is probabilistic, so a single request is not reproducible. Use 1 only when speed matters more than repeatability. |
| `--skip-probe` | Skip the per-crawler requests. Only robots.txt, content and JSON-LD are checked. |
| `--timeout S` | Per-request timeout in seconds (default 25) |

With the default settings the pauses between samples alone can add up to 78 seconds, on top of the time the site takes to answer up to 80 requests. Tell the user a run takes a few minutes. The script prints the path of the JSON file when it finishes.

### 3. Read the JSON

| Field | Meaning |
|---|---|
| `bots[]` | One entry per crawler: `ua`, `vendor`, `purpose` (`retrieval` or `training`), `impact`, `declared_allowed` (robots.txt verdict), `basis`. `robots_txt: may_ignore` marks crawlers whose vendors say they may ignore robots.txt. `declared_via` names the crawler whose robots.txt rules were applied instead (see rule 2). |
| `bots[].live` | What the server really did: `status`, `blocked` (true / false / null), `reason`, `samples`, `blocked_samples`, `consistent` |
| `robots_txt_present` | Whether robots.txt exists. A missing file means everything is allowed by default. |
| `static_content` | How much text a crawler that does not run JavaScript actually gets: `main_chars`, and `state` (`ok` / `thin` / `empty`, by character count only). `likely_js_shell` is true only when the static HTML shows evidence that the content is rendered by JavaScript; that evidence is listed in `js_app_signals`. `script_count` is the number of executable scripts on the page. See rule 4. |
| `structured_data` | JSON-LD: `parse_errors`, `has_organization`, `organization_has_id`, `same_as_count`, `has_faqpage`, `faq_answers_not_in_visible_text` |
| `render_gap` | Always `measured: false` in this edition (see rule 5) |
| `core_web_vitals` | Always `available: false` in this edition (see step 6) |
| `bot_list_reviewed` | Date the crawler list was last reviewed. Put it in the report. |

The `reason` and `note` strings inside the JSON are written in Traditional Chinese. Translate them for the user; don't paste them untranslated into an English report.

### 4. Write the findings

Apply the judgment rules below. That interpretation is the value you add, so don't just read numbers back.

### 5. Optional: HTML report (Traditional Chinese)

```bash
python3 scripts/build_report.py audit.json report.html
```

This writes a single shareable HTML file. Its text is Traditional Chinese. Offer it to users who read Chinese. For everyone else, write the report in their language, in chat or as Markdown, from the same JSON.

### 6. Optional: Core Web Vitals

This edition does not measure Core Web Vitals. If the user asks for them and a page-speed tool is attached to this skill, quote its price first and run it only after the user agrees. Report the result in a separate section, labelled as an SEO and user-experience signal, and copy the numbers exactly as the tool returned them.

## Judgment rules

Getting one of these wrong is the fastest way to lose credibility with someone who knows the field.

1. **Keep training crawlers and retrieval crawlers apart.** `GPTBot`, `ClaudeBot`, `CCBot` and the other `purpose: training` crawlers collect training data. Blocking them does **not** reduce visibility in AI answers. That is a copyright and data-governance decision for legal and content owners. The exception is `Google-Extended`: it is also a training crawler and also a call for legal, but blocking it also takes the content out of grounding in Google's generative AI products outside Search, such as the Gemini app. Report that as a trade-off and never say it has no effect on visibility. What it doesn't affect is Google Search, AI Overviews and AI Mode. `OAI-SearchBot`, `ChatGPT-User`, `PerplexityBot`, `Claude-SearchBot`, `Googlebot` and the other `purpose: retrieval` crawlers fetch pages to answer questions. Blocking those is what makes a brand disappear from answers. Never recommend allowing GPTBot to improve AI visibility.
2. **What robots.txt declares and what the server does are two different layers.** Report them separately. Two live findings deserve the top of the list, because they appear in no robots.txt and site owners rarely know about them:
   - Unequal treatment: the browser gets 200 and the crawler gets 403, 404 or a challenge page.
   - Thinned-out serving: the crawler gets less than 40% of the content the browser gets.

   robots.txt doesn't bind every crawler the same way. Two cases need care:
   - `robots_txt: may_ignore` (ChatGPT-User, Perplexity-User, Meta-ExternalFetcher, Amzn-User): the vendor says the crawler may ignore robots.txt, so a Disallow for it is not a block. The script tests it anyway; report the `live` result. If the owner wants it blocked, robots.txt is not enough. It takes a CDN or WAF rule.
   - `declared_via`: robots.txt doesn't name this crawler, so its verdict follows the crawler it falls back to (Applebot follows Googlebot's rules). Say so, or the owner won't understand why a crawler they never mentioned is blocked.

   A live block can also be a false positive. The probe changes only the user agent, not the IP address, so a CDN that verifies crawlers by the vendor's IP ranges may block the probe and still let the real crawler through. When you report a live block, ask the owner to confirm it in the CDN's bot logs.
3. **Intermittent blocking is its own finding.** `live.blocked: null` with `consistent: false` means the crawler was blocked in some samples and not others. Report it as k of N (`blocked_samples` of `samples`). Don't call it blocked or allowed. It is usually probabilistic bot detection at the CDN, not site policy. Suggest re-running later before acting on it.
4. **Reachable is not the same as readable, and short is not the same as empty.** A 200 status only proves the crawler got a response. `static_content.state` only counts characters (`empty` is under 200, `thin` under 500). Whether JavaScript is the cause is a separate field:
   - `likely_js_shell: true`: the static HTML shows that the content is rendered by JavaScript. The evidence is in `js_app_signals`, for example `empty-mount:#root` (an empty app root), `asks-for-js:noscript` (a "please enable JavaScript" message) or `script-fills:#app` (an inline script that writes the content in). If `state` is `empty`, crawlers that don't run JavaScript see essentially nothing, whatever the status codes say. Lead the report with that, before any "N of M crawlers allowed" figure, or the report will read as good news. Quote the signals as the evidence. The fix is server-side rendering or pre-rendering. If `state` is `thin`, part of the main content probably arrives through JavaScript; recommend the same fix for the content that matters.
   - `likely_js_shell: false` and `script_count: 0`: the page runs no JavaScript, so crawlers get everything a visitor sees. The page is simply short. Don't call it a shell and don't recommend server-side rendering or pre-rendering. If the page should be cited, it needs more content.
   - `likely_js_shell: false` with scripts on the page: there's no evidence either way. Say the page is short. If `js_app_signals` lists a `framework-data:` item, mention that the page uses a JavaScript framework. Suggest opening the page in a browser: rendering is the problem only if the browser shows clearly more text than `main_chars`.

   Recommend server-side rendering or pre-rendering only when `likely_js_shell` is true.
5. **This edition does not compare rendered and static pages.** Say so in the report instead of guessing. Empty-shell detection (rule 4) still works, because it comes from the static HTML. Note that Googlebot renders JavaScript but most AI retrieval crawlers don't, so a page can rank in Google and still be invisible to AI search.
6. **JSON-LD with a syntax error is ignored entirely.** Treat `parse_errors` as "this block doesn't exist". Also check for a missing Organization entity, a missing `@id`, no `sameAs` links to authoritative profiles, and FAQ answers that don't appear in the visible text (`faq_answers_not_in_visible_text`). Search engines treat those as inconsistent.
7. **Don't over-promise FAQPage.** Google restricted FAQ rich results in 2023 to mostly government and health sites. FAQPage markup is now mainly valuable because language models can read it. Don't promise that search results will look different.
8. **Keep Core Web Vitals out of the AI conclusions.** LCP, INP and CLS are user-experience signals. AI crawlers don't interact with pages or notice layout shift. If CWV were measured, list them separately as an SEO item.
9. **Don't invent a composite score.** If asked for an overall score, explain why there isn't one: a weighted formula nobody can verify turns the report back into a black box. Give an issue list ordered by severity instead.
10. **It's a snapshot.** CDN behaviour and site configuration change, so a re-run can differ. Trends need repeated runs.

## Fix list

Put the fixes after the findings, in this order. Each item states exactly what to change, never just "optimise".

1. Retrieval crawlers blocked, by robots.txt or by the server. A robots.txt Disallow for a `may_ignore` crawler doesn't count (rule 2). Biggest impact, and usually the easiest fix. Give robots.txt changes as a diff, and name the CDN or WAF rule to check for live blocks.
2. Key content that only appears after JavaScript runs, only when `likely_js_shell` is true (rule 4). A page that is just short needs more content, not server-side rendering.
3. JSON-LD syntax errors.
4. Missing Organization entity, `@id` or `sameAs` links.
5. Structured data that doesn't match the visible content.

## Report outline

1. Page, audit time (`audited_at`) and crawler list review date (`bot_list_reviewed`).
2. The three most important findings, each with the JSON evidence behind it.
3. Crawler table, split into retrieval and training. Columns: crawler, vendor, robots.txt verdict, live result (k/N), reason.
4. Content readability (`main_chars`, `state`, and `likely_js_shell` with its `js_app_signals`) and structured data.
5. Not measured in this edition: render comparison, and Core Web Vitals unless a tool was used.
6. Fix list.
7. Closing caveat: "This is a single-point-in-time check of technical reachability. It does not measure how often AI answers actually cite the site."

## References

They're written in Traditional Chinese. Read them directly when you need them, and explain in the user's language.

- `references/ai-bots.md`: what each crawler is for and where its vendor documents it.
- `references/remediation.md`: robots.txt templates, rendering options and JSON-LD templates.
- `references/methodology.md`: how each number is calculated and its known limits. Use it when a client questions a figure.

## Out of scope

- Changing the site in any way.
- Monitoring over time. Each run is a snapshot.
- Measuring how often AI answers mention or cite the brand. That needs sampling AI answers, which is a different job.
