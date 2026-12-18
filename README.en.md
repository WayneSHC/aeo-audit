# aeo-audit

**Open-source AEO auditing toolkit with a fully auditable methodology.**

*[繁體中文說明](README.md)*

It measures two things: whether AI search engines can actually reach and read your site,
and how often your brand is cited in AI answers.

Every AI-visibility tool on the market is a black box — it hands you a 73 and never tells you
how it got there. This one does the opposite: **every number in the report traces back to a
readable piece of code**, and there is deliberately no composite score.

At its core this is three standalone Python scripts. **You can run it as a command-line tool
with no AI agent involved**; you can also install it as a skill and let an agent interpret the
results, rank the fixes, and write them up. Both paths compute the same numbers.

> **A note on language before you invest time.** The code, CLI flags and JSON keys are English,
> but the human-readable output — bot annotations, the generated HTML report, and the skill
> instructions — is **Traditional Chinese**. The measurements are language-independent and the
> JSON is perfectly usable as-is, but if you need an English report today you will be reading
> the JSON, not the HTML. Translation is a welcome contribution; see the bottom of this file.

---

## 1. As a command-line tool (no AI agent required)

```bash
git clone https://github.com/WayneSHC/aeo-audit.git
cd aeo-audit
```

The technical audit needs **no API key of any kind** — it talks directly to the target site over
HTTP and goes through no third-party service:

```bash
uv run --script skills/aeo-technical-audit/scripts/audit.py https://example.com
```

```bash
python3 skills/aeo-technical-audit/scripts/build_report.py aeo-audit-example.com-*.json
```

The first command writes the raw measurements as JSON; the second turns them into an HTML
report. The report generator is standard library only — nothing to install.

**No [uv](https://docs.astral.sh/uv/)?** A plain virtualenv works just as well:

```bash
python3 -m venv venv && ./venv/bin/pip install "httpx>=0.27" "protego>=0.3" "beautifulsoup4>=4.12"
```

```bash
./venv/bin/python skills/aeo-technical-audit/scripts/audit.py https://example.com
```

Render-gap detection needs Chromium (~150MB, one time only). **Skipping it is fine** — every
other check is unaffected and the report marks that section as not measured:

```bash
uv run --script skills/aeo-technical-audit/scripts/render_probe.py --install
```

Visibility measurement needs an API key of your own; any one of the three will do.
`--queries` takes a plain text file with one question per line — copy the example and edit it:

```bash
cp skills/aeo-visibility-check/queries.example.txt queries.txt
```

```bash
export PERPLEXITY_API_KEY=...   # or OPENAI_API_KEY / GEMINI_API_KEY
uv run --script skills/aeo-visibility-check/scripts/measure.py \
  --queries queries.txt --brand-domain example.com --brand-names "Your Brand" -n 3
```

It estimates the call count and cost and waits for your confirmation before spending anything.
How you design the question set determines whether the results mean anything at all — see
[`query-design.md`](skills/aeo-visibility-check/references/query-design.md).

Afterwards you can build a one-page summary (HTML, prints to A4 PDF; the text is in Traditional
Chinese), or compare two runs taken within 24 hours to check that the measurement reproduces:

```bash
python3 skills/aeo-visibility-check/scripts/build_summary.py aeo-visibility-example.com-*.json
python3 skills/aeo-visibility-check/scripts/compare_runs.py first-run.json second-run.json
```

### What gets measured per bot

Every crawler is one complete record in the JSON, with the declared layer and the live probe
reported separately:

```json
{
  "ua": "OAI-SearchBot", "vendor": "OpenAI",
  "purpose": "retrieval", "impact": "high",
  "note": "ChatGPT 搜尋索引。擋掉等於放棄 ChatGPT 可見度。",
  "declared_allowed": true, "basis": "no-robots-txt",
  "live": {"status": 200, "bytes": 559, "blocked": false, "reason": "ok"}
}
```

`declared_allowed` is what robots.txt says. `live` is what actually happened when the request
was sent with that User-Agent. **When the two disagree, something at the CDN layer is blocking
you** — and that is exactly what robots.txt-only tools cannot see.

(That `note` field is real output, and it is the language caveat from the top of this file made
concrete: it reads *"ChatGPT's search index. Blocking it means giving up ChatGPT visibility."*
The measured fields around it are language-independent.)

Common flags:

| Flag | Effect |
|---|---|
| `--skip-render` | Skip the render comparison (the slowest check) |
| `--skip-probe` | Read robots.txt only; send no bot requests |
| `--confirm N` | Probes per bot (default 3). `1` is fastest but not reproducible |
| `--crux-key` | Supply a CrUX key to pull Core Web Vitals field data |
| `-o` | Output filename |

**About `--confirm`:** CDN bot management is probabilistic. Probing `openai.com` with one
User-Agent at five-second intervals returned `403 / 200 / 200 / 403` — and it is not rate
limiting, since eight back-to-back requests all returned 200. Each bot is therefore probed
several times and every verdict carries a "blocked k of N times" ratio. **Read the ratio,
not the label**: the label flips at the boundary between "always blocked" and "sometimes
blocked", the ratio does not. Details in
[`references/methodology.md`](skills/aeo-technical-audit/references/methodology.md)
(Traditional Chinese).

## 2. As a skill for an AI agent

The difference is that the agent decides which checks to run, interprets the output, ranks the
fixes by impact, and writes the findings up in a form you can hand to a client. The numbers
still come entirely from the scripts above — the agent does not estimate anything itself.

Claude Code:

```bash
claude plugin marketplace add WayneSHC/aeo-audit
```

```bash
claude plugin install aeo-audit@aeo-audit
```

Confirm the components were picked up — it should report `Skills (2)`:

```bash
claude plugin details aeo-audit
```

Then just ask in plain language:

> Take a look at how example.com is doing in AI search

**Other agent platforms.** `SKILL.md` contains no platform-specific tool names or frontmatter
fields; the only hard requirement is that the agent can run shell commands. That said, **this
has only been tested on Claude Code** — skill loading differs across platforms, so treat
anything else as unverified.

**Agensi.** A lighter edition of the technical audit is free on the Agensi skill marketplace:
[AI Crawler Block Finder](https://agensi.io/skills/ai-crawler-block-finder-robots-txt-vs-cdn-reality).
It checks AI crawler access and JSON-LD, but doesn't compare JavaScript-rendered and static
pages or measure Core Web Vitals.

A paid Agensi edition of the visibility measurement is also available:
[AI Answer Share-of-Voice Sampler](https://agensi.io/skills/ai-answer-share-of-voice-sampler-chatgpt-brand-visibility).
It asks ChatGPT and Perplexity through Agensi's tools, so it needs no API key of your own;
each tool call is charged to your Agensi balance on top of the price. It doesn't cover Gemini
and has no one-page summary or two-run comparison. For both full skills, install from this
repo as shown above.

**Apify.** The technical audit is also packaged as an Apify Actor: many URLs in, one row of
English findings per page. Its source is in [`apify/technical-audit/`](apify/technical-audit/).
It is not published yet.

## What's in the box

| Skill | Purpose | API key |
|---|---|---|
| `aeo-technical-audit` | AI crawler reachability, SSR/CSR render gap, JSON-LD, Core Web Vitals | Not required |
| `aeo-visibility-check` | Multi-engine citation rate, competitor Share of Voice | Required (any one) |

## Three positions this tool takes

**1. Training crawlers and retrieval crawlers are not the same thing.**
Blocking `GPTBot` or `ClaudeBot` — training crawlers — does **not** hurt your AI
visibility. That is a copyright and data-governance decision. Blocking `OAI-SearchBot` or
`PerplexityBot` — retrieval crawlers — does. Conflating the two is how you end up with advice
like "allow GPTBot to improve AI visibility", which is simply wrong. A few tokens straddle
both: `Google-Extended` controls Google's model training and also grounding in products such
as the Gemini app (Search excluded). The tool still files it under training, and the
interpretation spells out the visibility cost of blocking it.

**2. robots.txt is a declaration; the CDN is the enforcement.**
Real blocking usually happens at the CDN or WAF. This tool measures both layers and catches
differential serving — browser gets a 200, the bot gets a 404. That is the most insidious kind
of block, because the site owner usually has no idea it is happening.

**3. AI answers are non-deterministic, so visibility is a probability.**
Ask the same question ten times and you get ten answers. A single measurement is meaningless,
so citation rate is always computed over n samples and reported with its standard deviation —
so you can tell a real improvement from noise.

## Known limitations

Stated up front rather than buried at the bottom:

- Visibility measurement is a **proxy**. What the API returns is not what a user sees on
  chatgpt.com — different system prompts, retrieval pipelines and personalization. Do not
  present it as equivalent to product behaviour.
- A single run is **a snapshot at one point in time**. Trends, competitor tracking and
  scheduled monitoring need time-series data and are out of scope here.
- Google AI Overviews has no official API and is not supported.
- Core Web Vitals has **no direct causal link** to AI visibility. It is reported separately and
  never folded into the AEO assessment.
- The AI crawler list goes stale. Check `list_reviewed` in
  `skills/aeo-technical-audit/data/ai-bots.json`.
- Human-readable output is Traditional Chinese, as noted at the top.

Full computation details and known bias directions are in
[`methodology.md`](skills/aeo-technical-audit/references/methodology.md) (Traditional Chinese).

## License and contributing

The open-source edition is **Apache-2.0**.

This project follows an open-core model: the open-source edition does one-off audits, the
commercial edition does continuous monitoring and fact-base maintenance, and revenue from the
latter funds maintenance of the former. Because code moves between the two, contributors need
to sign a [CLA](CLA.md) — a bot prompts you on your first PR and you sign by pasting one line.
You keep your own copyright. If you would rather not sign, issues, bug reports and corrections
to the methodology are all welcome and require no signature.

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a PR (Traditional Chinese). The two most
valuable kinds of contribution:

1. **Corrections to the AI crawler list** — when names or purpose classifications change. This
   is the data that needs continuous maintenance.
2. **Engine adapter fixes** — vendor APIs change often. If one breaks, open an issue with the
   error message.

**English translation is genuinely wanted** — the HTML report generator
(`skills/aeo-technical-audit/scripts/build_report.py`) and the bot annotations in
`data/ai-bots.json` are the two places that matter most.

One rule above all others: **any logic that produces a number in the report must live in
`scripts/`, never in the prose of `SKILL.md`.** There can only be one implementation of the
methodology — otherwise the skill path and the CLI path drift apart, and that would destroy the
one thing that makes this project different.
