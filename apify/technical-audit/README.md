# SEO & AI-Readiness Technical Audit

Checks whether search engines and AI crawlers can fetch, read and index a page, and
returns one row per page with the measured evidence behind every finding.

Two of its checks are ones a crawl of the HTML alone cannot make:

- **Live requests as AI crawlers.** A site can allow GPTBot in robots.txt and still
  serve it a 403 or a challenge page from its CDN. This Actor requests the page with
  each crawler's user agent and compares the response with what a browser gets.
- **Static HTML against the rendered page.** Most AI crawlers do not run JavaScript.
  The page is loaded in headless Chromium and the rendered text is compared, sentence
  by sentence, with the HTML the server sent.

Every finding carries the numbers it was derived from, so a result can be checked by
hand. Nothing here is a score.

## What it checks

Each finding has a `check` id, a `severity`, an English `message` and an `evidence`
object.

| Check | What is measured |
| :--- | :--- |
| `http.status` | Final HTTP status and the redirect chain that led to it |
| `indexing.robots_meta` | `noindex` / `nofollow` in the robots meta tag or the `X-Robots-Tag` header |
| `indexing.canonical` | Canonical link: self-referencing, pointing elsewhere, missing or conflicting |
| `onpage.title` | `<title>` present, how many, and its length |
| `onpage.meta_description` | Meta description present, how many, and its length |
| `onpage.h1` | Number of `<h1>` headings and their text |
| `onpage.lang` | `lang` attribute on `<html>` |
| `onpage.hreflang` | `hreflang` alternates, `x-default`, and whether the page lists itself |
| `onpage.viewport` | Viewport meta tag |
| `onpage.open_graph` | Open Graph tags found |
| `onpage.images_alt` | Images, and how many have no `alt` attribute |
| `content.static_main` | Characters of main content in the HTML as served, and signs of a JavaScript-only page |
| `content.render_gap` | Share of the rendered page's sentences that are already in the static HTML |
| `structured_data.jsonld` | JSON-LD blocks: the types found and any that fail to parse |
| `structured_data.faq_visible` | Whether `FAQPage` answers also appear in the visible text |
| `robots.declared` | Which AI crawlers robots.txt disallows for this page |
| `site.robots_txt` | Whether robots.txt could be fetched (once per site) |
| `site.ai_crawlers_live` | Which AI crawlers are blocked in practice (once per site) |
| `site.sitemap` | Whether a sitemap was found, and how many URLs it lists (once per site) |

Severities:

- `issue`: the page objectively cannot be read or will not be indexed. Examples: a
  `noindex`, a canonical pointing at another URL, a search crawler receiving a 403.
- `warning`: something is missing or inconsistent, with a likely but not certain cost.
- `info`: a measured value with no judgement attached. Title and description lengths
  are always `info`, because no search engine publishes a limit for them.
- `pass`: checked and fine.
- `not_measured`: the check did not run, and the message says why.

Blocking a crawler that only collects training data (GPTBot, ClaudeBot, CCBot and
similar) is reported as `info`. That is usually a decision the site made on purpose.
Blocking a crawler that fetches pages to answer a user's question (OAI-SearchBot,
ChatGPT-User, PerplexityBot, Claude-SearchBot, Googlebot and similar) is an `issue`
or a `warning`, depending on how much traffic that crawler stands for.

## How the live AI-crawler check works

For the entry page of each site, the Actor first fetches the page as a browser. It
then requests the same URL once per crawler in its list (about two dozen), using that
crawler's user agent with ` (+aeo-audit; open-source AEO auditor)` appended, so the
site's logs show what the request was.

A crawler is reported as blocked when it gets a 401, 403 or 429, a CDN challenge
page, a non-200 status where the browser got 200, or less than 40% of the bytes the
browser got.

Bot management on CDNs is often probabilistic: the same user agent can be refused on
one request and served on the next. Each crawler is therefore tried
`probeConfirmations` times (3 by default), 1.5 seconds apart. A crawler blocked on
some attempts and not others is reported as intermittent, with the count, instead of
being forced into a yes or a no.

Crawlers that robots.txt already disallows are not requested: the site has said no,
and the finding reports the rule.

With the defaults this is about 80 requests per site, spread over a couple of
minutes. It runs once per site in a run, on the first URL you list for that site,
whatever `maxPagesPerSite` is and however many of the site's URLs you list.

## Input

| Field | Default | Meaning |
| :--- | :--- | :--- |
| `urls` | required | 1 to 100 page URLs. The first URL of each site is that site's entry page; further URLs of the same site are audited as single pages. No page is audited twice in a run. |
| `maxPagesPerSite` | 1 | Pages to audit per site, 1 to 50. Pages after the entry page come from the site's sitemap, same host only, in sitemap order. |
| `checkAiCrawlers` | true | Send the live requests described above. Off: only robots.txt rules are reported. |
| `probeConfirmations` | 3 | Requests per crawler, 1 to 5. |
| `renderCheck` | true | Compare static HTML with the page rendered in Chromium. |
| `timeoutSecs` | 25 | Timeout for each request and page load, 5 to 60 seconds. |

```json
{
    "urls": ["https://example.com/pricing"],
    "maxPagesPerSite": 5,
    "checkAiCrawlers": true,
    "probeConfirmations": 3,
    "renderCheck": true,
    "timeoutSecs": 25
}
```

## Output

One dataset row per page. Flat columns for a spreadsheet, plus the full `findings`
list. An abridged row:

```json
{
    "url": "https://example.com/pricing",
    "finalUrl": "https://example.com/pricing",
    "httpStatus": 200,
    "isSiteEntry": true,
    "error": null,
    "issueCount": 2,
    "warningCount": 1,
    "indexable": true,
    "title": "Pricing - Example",
    "canonicalStatus": "self",
    "h1Count": 1,
    "mainContentChars": 180,
    "likelyJsShell": true,
    "sentenceCoverage": 0.12,
    "jsonLdTypes": ["Organization"],
    "aiBotsDisallowedByRobots": ["GPTBot"],
    "aiBotsBlocked": ["PerplexityBot"],
    "aiBotsIntermittent": [],
    "findings": [
        {
            "check": "content.render_gap",
            "severity": "issue",
            "message": "Only 12% of the sentences on the rendered page are in the HTML served to crawlers.",
            "evidence": {"sentence_coverage": 0.12, "static_main_chars": 180, "rendered_main_chars": 4210}
        }
    ],
    "rawAuditKey": "raw-0000",
    "auditedAt": "2026-12-16T09:30:00+00:00"
}
```

`rawAuditKey` names a record in the run's key-value store that holds the complete
measurement for that page, including every crawler's status code and byte count. Its
field names are English; the explanatory notes inside it are in Traditional Chinese,
because the measuring code is shared with an open-source tool written for that
audience. The dataset rows are English throughout.

Site-level findings (`site.*`) appear on the row where `isSiteEntry` is true.

A page that could not be audited still gets a row. Its `error` column says why:
the URL returned a 404, was not HTML, was larger than 5 MB, timed out, or led to a
non-public address.

## What you are charged for

Two events:

- `page-audited`: once for each page that was audited and written to the dataset.
- `ai-crawler-check`: once per site, when the live crawler requests were made. It is
  separate because it is the slow part: a couple of minutes per site against a few
  seconds for everything else. With `checkAiCrawlers` off it is never charged.

Rows with an `error` are not charged.

If you set a maximum charge for the run, the Actor checks it before starting each
piece of work. When the remaining budget does not cover the crawler check, that
check is skipped and the finding says so. When it does not cover another page, the
run stops and its status message says how many pages were done.

A run that is restarted, because Apify moved it to another server or because you
resurrected it, carries on where it stopped. Pages already in the dataset are not
audited or charged again.

## Limits worth knowing

- **Results are as seen from a data-center IP.** The Actor runs on Apify's servers.
  A CDN may treat those addresses differently from a crawler's own network, or from
  a home connection. A block reported here is a block that happened; whether the
  real crawler meets the same block depends on how the site's rules are written.
  Sites that verify crawlers by IP range will refuse these requests whatever their
  policy towards the real crawler is.
- **A user agent is not an identity.** The requests carry each crawler's user agent
  and nothing else of it. This measures how the site answers that user agent.
- **Sampling.** Three attempts cannot fully pin down a probabilistic block. The
  number of blocked attempts is always in the evidence.
- **Sitemap pages only.** Extra pages come from the sitemap. Links are not followed,
  and a site without a sitemap gets its entry page only.
- **Requests per page.** Each page is fetched once as a browser, and robots.txt and
  the sitemap once per site. The live crawler requests come on top, for the entry
  page only.
- **Size and time.** A response is read up to 5 MB. A request that has not finished
  after twice the timeout is abandoned, and a site that stalls on every request
  has its page stopped with an error row instead of holding up the run.
- **Public addresses only.** URLs that point at private, loopback or link-local
  addresses are refused, including when a public page redirects to one or when the
  hostname's DNS answer changes after it was checked.
- **Not measured:** Core Web Vitals, backlinks, rankings, or whether an AI assistant
  actually cites the page.

## Source

The measuring code is open source under Apache-2.0:
<https://github.com/WayneSHC/aeo-audit>. The Actor's own code is in
`apify/technical-audit/` in that repository, and the crawler list with its sources
is in `skills/aeo-technical-audit/data/ai-bots.json`.
