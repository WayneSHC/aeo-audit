# Agensi 上架資料

填 Agensi 上架表單用的文案與檢查清單。英文區塊是要貼上平台的內容,中文是給自己看的說明。

套件一律用 `python3 agensi/build.py` 產生(輸出在 `dist/agensi/`)。不要手改 `dist/` 裡的檔案,
那會繞過組裝時的檢查(外連、外部程式、環境變數、frontmatter、檔案大小)。

Listing B 的價格、名稱、分類都是建議,最後由你決定。工具價格會變,listing 不寫價格。

## 上架前必做(兩個 listing 共通)

1. **名稱相似度(條款 6.3b)**:在市集搜尋 `crawler`、`robots.txt`、`share of voice`、`AI visibility`,
   確認沒有已驗證的 listing 名稱和這裡的相似度達 80%。撞名就改名,SKILL.md 的 `name` 不用動。
2. **沒有站外連結(條款 6.3a)**:套件已由 build.py 擋住;listing 的描述欄位同樣不能放 GitHub、個人網站、免費版連結。
3. **用自己的帳號實際跑一次**:在 Claude Code 之類的 agent 裡裝上套件,照 SKILL.md 走完整流程一遍。

## Listing B 的實測(已完成)

1. 2026-12-08 兩個工具各錄了一次真實輸出,放在 `tests/fixtures/agensi/`(`cloro-chatgpt.json`、`anyapi-perplexity.json`)。
   跑 `python3 tests/test_compute_sov.py` 時,有錄製檔就自動驗證:解析不報錯、抽得出答案、引用都是網址。
2. 2026-12-08 小規模試跑、2026-12-09 完整試跑(20 題 × 2 個引擎 × 3 次),都照 SKILL.md 走完。找到的問題已經修進
   SKILL.md 和 compute_sov.py。
3. 工具的輸出格式之後變了、解析不過時,調整 `compute_sov.py` 的 `ANSWER_KEYS`、`CITATION_KEYS`、`WRAPPER_KEYS`,重新組裝。
4. 錄製檔不進版控(2026-12-09 決定):裡面有試跑時問的問題和 AI 的回答,ChatGPT 那份還有當時的帳戶餘額。
   檔案只留在本機,用 `.git/info/exclude` 排除;沒有錄製檔時測試照跑,只是少了第 1 點那幾項驗證。

---

## Listing A:AI Crawler Block Finder(免費,已上架)

2026-12-06 上架:https://www.agensi.io/skills/ai-crawler-block-finder-robots-txt-vs-cdn-reality

這一節的英文內容是 2026-12-07 從 Agensi 公開頁同步回來的,就是上架中的版本。2026-12-08 在後台補上 Demo、換掉 use cases、
拿掉第 3 個試用請求結尾的句點,這裡已跟著改。2026-12-17 在 Description 最後加了一段指到 Listing B,這裡也已跟著改。相容性說明、完整標籤和平台產生的欄位,
公開頁沒顯示,取自同一頁內嵌的 listing 資料。在後台改了文案,這裡要跟著改;改了 skill 本身(SKILL.md、scripts/、references/),
要重新組裝、上傳新版,再回頭對一次這裡的說法。

| 欄位 | 內容 |
|---|---|
| 名稱 | AI Crawler Block Finder: robots.txt vs CDN reality |
| skill name | `ai-crawler-block-finder` |
| 價格 | 免費 |
| 分類 | Marketing & SEO |
| 相容性 | Universal(不限定 agent),另附 Compatibility Note |
| 附加工具 | 沒有加。之後要加的話:Strale「Page Speed Test」(2026-12-05 查到 US$0.0702/次),只在使用者要求並同意報價時呼叫;工具在 live skill 裡實際跑過才有 +10% 排名加權。加了以後,Description 的 Limitations 要補回「除非用了附加的 page-speed 工具」那半句。 |
| 需求 | Python 3.10+、能連到受測網站;建議裝 uv(或 `pip install httpx protego beautifulsoup4`)。不需要 API key。 |
| 沒填 | logo、截圖、影片、文件網址、支援方式。 |

### Summary

```
Can AI crawlers really reach and read your page? Compares robots.txt with what your server actually returns to 26 AI bots.
```

### What it does

一行一格,共 6 格。

```
Requests your page as 26 AI crawlers and compares what robots.txt allows with what the server returns
Samples each crawler 3 times and reports intermittent CDN or firewall blocking as k of N, not a yes or no
Separates retrieval crawlers (OAI-SearchBot) from training crawlers (GPTBot) so you block the right one
Flags JavaScript-only empty shells that return 200 but give bots almost no text
Checks the hidden data search engines read for syntax errors, missing company details and mismatched FAQs
Delivers a prioritized fix list with evidence, robots.txt changes as a diff and an optional HTML report
```

### Who it's for

| Who they are | What they get | A request they could try |
|---|---|---|
| SEO and AEO consultants | A client-ready audit where every number traces back to a script, not a black-box score | Audit my client's pricing page for AI crawler access and list the top three fixes |
| Marketers asking why ChatGPT never cites them | A plain answer on whether AI search crawlers are blocked, and what to change | Why can't Perplexity find our pricing page? |
| Website owners worried about data scraping | See which AI training crawlers can reach your writing, kept apart from the search crawlers that bring visibility | Check which bots are allowed to train on my blog posts |
| Developers who run the CDN or firewall | Which bot rules block AI search crawlers, with the status codes as evidence | Check whether our CDN blocks OAI-SearchBot or PerplexityBot on our home page |

### Description

公開頁的標題是 About this skill。最後一段是 2026-12-17 加的,連到 Listing B。公開頁說明裡的連結沒有顏色也沒有底線,所以 B 的名稱用粗體。

```markdown
Most AI crawler checkers only read robots.txt. The blocks that actually hide a site from ChatGPT, Perplexity and Claude usually happen somewhere else: in the CDN or firewall, often for one bot and not another, and sometimes only part of the time.

This skill runs a small, readable script against one URL and reports:

- **robots.txt vs. reality for 26 AI crawlers.** Each crawler is requested with its own user agent and compared with a normal browser. It catches 403s and 404s served only to bots, challenge pages, and pages cut down to a fraction of their content for bots.
- **Intermittent blocking, measured honestly.** CDN bot detection is often probabilistic, so each crawler is sampled 3 times and reported as k of N instead of a coin-flip yes or no.
- **Crawlers that ignore robots.txt are tested anyway.** OpenAI and Perplexity say ChatGPT-User and Perplexity-User may fetch pages even when robots.txt blocks them, so a Disallow for them is never reported as a block.
- **Retrieval and training crawlers kept apart.** Blocking GPTBot doesn't hide you from ChatGPT search. Blocking OAI-SearchBot does. The report never mixes them up.
- **Empty-shell detection.** A page can return 200 to every bot and still give them almost no text if its content depends on JavaScript. This is flagged before any "allowed" count.
- **JSON-LD checks.** Syntax errors (which make a block invisible), a missing Organization, @id or sameAs, and FAQ answers that don't match the visible text.

You get a prioritized list of findings with the evidence behind each one, robots.txt fixes as a diff, and an optional single-file HTML report (in Traditional Chinese).

There's no composite score. Every number traces back to a readable line of the script.

**Requirements:** Python 3.10+ and network access to the audited site. uv is recommended (or pip install httpx protego beautifulsoup4). No API keys.

**Network access:** the script contacts only the audited site, with at most 80 read-only GET requests, labelled as audit traffic. Nothing is sent anywhere else.

**Limitations:** this edition doesn't compare JavaScript-rendered and static pages, though empty shells are still caught. It doesn't measure Core Web Vitals. Each run is a snapshot.

**Reachable isn't the same as cited.** This skill checks whether AI crawlers can reach and read your page, not how often AI answers cite you. To measure that in ChatGPT and Perplexity, see the paid companion skill, [**AI Answer Share-of-Voice Sampler: ChatGPT Brand Visibility**](https://www.agensi.io/skills/ai-answer-share-of-voice-sampler-chatgpt-brand-visibility).
```

### Known limitations

```
Doesn't compare JavaScript-rendered and static pages, though empty shells are still caught. Doesn't measure Core Web Vitals. A default run takes a few minutes, and each run is a snapshot. It checks technical access, not how often AI answers cite you.
```

### Technical details

```
Two standalone Python scripts. scripts/audit.py collects the evidence and writes one JSON file. scripts/build_report.py turns that JSON into a single-file HTML report (Traditional Chinese) and makes no network requests.

Run: uv run --script scripts/audit.py <URL> -o audit.json
uv installs the three declared packages (httpx, protego, beautifulsoup4) into a throwaway environment. Without uv: python3 -m pip install httpx protego beautifulsoup4.

Options: --confirm N sets requests per crawler (default 3); --skip-probe checks only robots.txt, content and JSON-LD; --timeout S sets the per-request timeout (default 25).

Requests: one GET for /robots.txt, one GET for the page with a browser user agent, then up to 3 GETs per AI crawler, 1.5 seconds apart. At most 80 in total (28 with --confirm 1, 2 with --skip-probe). A default run takes a few minutes.

No API keys, no environment variables, no telemetry. Needs an agent that can run shell commands and reach the network, such as Claude Code, Codex CLI, Cursor or Gemini CLI.
```

### Compatibility Note

公開頁沒顯示。

```
Needs an agent that can run shell commands and reach the internet (Claude Code, Codex CLI, Cursor, Gemini CLI). Python 3.10+.
```

### Demo

後台「See it in action (demo)」那一區的 The request 和 The result 兩格。公開頁的標題是 Example session with this skill installed,
預設收起,按 Show full output 才展開;Result 照 Markdown 顯示(小標題、表格、diff 區塊)。

內容是 2026-12-08 對一個埋好問題的測試站首頁實跑一次的結果,數字都出自那次 audit.py 輸出的 JSON。網址寫成 example.com:
存檔時 Agensi 擋下測試站的真實網址(listing 不能連到其他網站),所以 Result 開頭加了一句說明。

Request:

```
Audit https://example.com/ for AI crawler access. It's a test site I built with some deliberate problems, so tell me what you find.
```

Result:

````markdown
## AI crawler audit: test site home page

*A real run on a test site built with planted problems. Its address is shown as example.com because listings can't link to other websites.*

Audited 2026-12-08 12:29 UTC · crawler list reviewed 2026-12-05 · the page returns HTTP 200 (3,716 bytes) to a browser. 21 of the 26 crawlers were requested 3 times each. The other 5 were skipped because robots.txt already blocks them.

## Top 3 findings

**1. Perplexity-User gets a 404 that browsers never see.** All 3 requests got 404, while a browser gets 200. robots.txt allows this crawler, so the block is on the server. Perplexity uses it to fetch pages live when someone asks a question.
`Perplexity-User: live.status 404, blocked_samples 3 of 3`

**2. DuckAssistBot gets an almost empty page, with a 200 status.** It received 61 bytes against the browser's 3,716 (2%), in all 3 requests. A status-code check would call this allowed.
`DuckAssistBot: live.status 200, live.bytes 61, blocked_samples 3 of 3`

**3. robots.txt blocks two major search crawlers, and a third by fallback.** Googlebot (Google Search, AI Overviews, AI Mode) and PerplexityBot (Perplexity's search index) are disallowed by name. Applebot isn't named, so it follows the Googlebot rules.
`Googlebot, PerplexityBot: declared_allowed false · Applebot: declared_allowed false, declared_via "Googlebot"`

The test changes only the user agent, not the IP address, so confirm findings 1 and 2 in your server or CDN logs.

## Crawlers

Retrieval crawlers fetch pages to answer questions:

| Crawler | Vendor | robots.txt | Live, blocked | Reason |
|---|---|---|---|---|
| Perplexity-User | Perplexity | allowed | 3/3 | 404 for this bot, 200 for a browser |
| DuckAssistBot | DuckDuckGo | allowed | 3/3 | 2% of the browser's content |
| PerplexityBot | Perplexity | disallowed | not requested | blocked by robots.txt |
| Googlebot | Google | disallowed | not requested | blocked by robots.txt |
| Applebot | Apple | disallowed via Googlebot | not requested | not named, so it follows the Googlebot rules |
| ChatGPT-User | OpenAI | disallowed | 0/3 | OpenAI says it may ignore robots.txt; fetched normally |
| OAI-SearchBot | OpenAI | allowed | 0/3 | ok |
| Claude-SearchBot | Anthropic | allowed | 0/3 | ok |
| Claude-User | Anthropic | allowed | 0/3 | ok |
| bingbot | Microsoft | allowed | 0/3 | ok |
| Meta-WebIndexer | Meta | allowed | 0/3 | ok |
| Meta-ExternalFetcher | Meta | allowed | 0/3 | ok |
| Amzn-SearchBot | Amazon | allowed | 0/3 | ok |
| Amzn-User | Amazon | allowed | 0/3 | ok |
| MistralAI-Index | Mistral | allowed | 0/3 | ok |
| MistralAI-User | Mistral | allowed | 0/3 | ok |
| Diffbot | Diffbot | allowed | 0/3 | ok |

Training crawlers collect training data. Blocking them doesn't hide a site from AI answers:

| Crawler | Vendor | robots.txt | Live, blocked | Reason |
|---|---|---|---|---|
| Amazonbot | Amazon | allowed | 1/3 | intermittent: one HTTP 403 |
| GPTBot | OpenAI | disallowed | not requested | blocked by robots.txt |
| Applebot-Extended | Apple | disallowed | not requested | blocked by robots.txt |
| Google-Extended | Google | allowed | 0/3 | ok |
| ClaudeBot | Anthropic | allowed | 0/3 | ok |
| CCBot | Common Crawl | allowed | 0/3 | ok |
| Bytespider | ByteDance | allowed | 0/3 | ok |
| Meta-ExternalAgent | Meta | allowed | 0/3 | ok |
| MistralAI-Training | Mistral | allowed | 0/3 | ok |

- ChatGPT-User's Disallow is not a block. Keeping it out would take a server or CDN rule. Visibility in ChatGPT search depends on OAI-SearchBot, which is allowed.
- Amazonbot was blocked 1 time in 3. That pattern usually comes from probabilistic bot detection, not site policy. Re-run before acting on it.
- Blocking GPTBot and Applebot-Extended is a copyright call, not a visibility problem. The exception to watch is Google-Extended: blocking it would also take the page out of grounding in Google's AI products outside Search, such as the Gemini app. Google Search, AI Overviews and AI Mode aren't affected.

## Readability and structured data

- The static HTML has 1,452 characters of main content (`state: ok`). `likely_js_shell` is false and the page runs no scripts (`script_count: 0`), so any crawler that gets the page sees what a visitor sees.
- JSON-LD has an Organization with an `@id` and 2 `sameAs` links, plus a FAQPage.
- The third JSON-LD block (`block: 2`, counting from 0) fails to parse: `invalid JSON: Expecting property name enclosed in double quotes: line 6 column 1 (char 124)`. Search engines ignore the whole block.
- One FAQ answer exists only in the markup. The answer to "Does this site describe a real business?" (it starts "No. This answer is published only in the structured data and…") isn't in the visible text.

## Not measured in this edition

Rendered vs. static comparison, and Core Web Vitals. Empty JavaScript shells are still caught from the static HTML. Googlebot renders JavaScript, but most AI retrieval crawlers don't.

## Fix list

1. **Unblock the retrieval crawlers.** Remove the server or CDN rules that send Perplexity-User a 404 and DuckAssistBot a near-empty page. Then change robots.txt. Applebot follows Googlebot, so this unblocks it too:

```diff
--- a/robots.txt
+++ b/robots.txt
@@ -5,6 +5,2 @@
 
-# A retrieval crawler, disallowed by name
-User-agent: PerplexityBot
-Disallow: /
-
 # A training crawler, disallowed by name
@@ -17,6 +13,2 @@
 
-# A search crawler, disallowed by name
-User-agent: Googlebot
-Disallow: /
-
 # A training control token
```

2. **JavaScript rendering:** nothing to do. The page doesn't depend on JavaScript.
3. **Fix the broken JSON-LD block.** The parser expected a quoted property name at line 6, column 1, which usually means a trailing comma before a closing brace.
4. **Organization, `@id` and `sameAs`:** already in place.
5. **Match the FAQ markup to the page.** Show that answer on the page or drop it from the FAQPage. Don't expect FAQ rich results from it, since Google limited them in 2023. The benefit is that language models can read it.

This is a single-point-in-time check of technical reachability. It does not measure how often AI answers actually cite the site.
````

### Tags

存了 14 個,公開頁只顯示前 8 個。前 4 個不在草稿裡,是平台加的;後 10 個是草稿的標籤。

```
marketing, research, marketing-seo, python, aeo, geo, ai-search, robots-txt, crawler, seo, chatgpt, perplexity, json-ld, cloudflare
```

### Requires 與權限

| 欄位 | 上架值 |
|---|---|
| Requires | `Python 3.10+`、`Network access to the audited site` |
| Optional | `uv (Python tool runner)` |
| Tools | Terminal / Shell、Read Files、Write Files、Network Access,其他都沒勾 |
| File Scopes | `*.json`、`*.html` |

Note for buyers:

```
Only audit sites you own or are allowed to test. The script never changes the site.
```

Permissions notes:

```
Network access goes only to the site being audited: at most 80 read-only GET requests, labelled as audit traffic. It writes only its JSON output and, if asked, one HTML report.
```

### FAQ

**Does it change anything on my site?**
No. It only sends read-only GET requests and suggests changes, with robots.txt edits as a diff. A person decides what to apply.

**Do I need API keys or an account?**
No. It needs Python 3.10+ and network access to the site you audit.

**Should I allow GPTBot so ChatGPT can find me?**
GPTBot collects training data. Blocking it doesn't hide you from ChatGPT search; blocking OAI-SearchBot does. The report keeps the two apart.

**Why is there no overall score?**
A weighted score nobody can check turns the audit back into a black box. You get findings ordered by severity, each with its evidence.

**Can a live block be a false positive?**
Yes. The test changes only the user agent, not the IP address, so a CDN that verifies crawlers by IP may block the test and still let the real crawler through. Confirm live blocks in your CDN's bot logs.

### Use cases

後台「Tags, Categories, Usecases」那一區(預設收起),一行一格,共 4 格。公開頁沒顯示。
原本是平台產生的 4 句,2026-12-08 換成下面這 4 句。

```
Check whether the crawlers behind ChatGPT, Perplexity and Claude can reach and read a page
Find CDN or firewall rules that block AI crawlers even when robots.txt allows them
Tell training crawlers like GPTBot apart from search crawlers like OAI-SearchBot
Catch broken JSON-LD and FAQ markup that doesn't match the visible page
```

### 不是我們寫的欄位

下面兩個欄位存在 listing 資料裡,草稿沒有,公開頁也沒顯示。best_for 是平台自動產生的(資料裡有產生時間)。
usage_example 拿 mysite.com 當例子,這是真的網域,不是保留給範例用的 example.com。2026-12-08 查過,編輯頁沒有這一欄,改不了。

best_for:

```
Audits a URL’s robots.txt and responses from 26 AI crawlers, returning findings and fixes.
```

usage_example:

```
Audit https://mysite.com to see if AI bots are blocked.
```

---

## Listing B:AI Answer Share-of-Voice Sampler(US$9.99,已上架)

2026-12-11 送審,同一天審核通過上架。2026-12-16 改了名稱,網址跟著名稱變,舊網址會轉到新網址:
https://www.agensi.io/skills/ai-answer-share-of-voice-sampler-chatgpt-brand-visibility

這一節是逐欄文案,欄位照 Listing A 排;英文區塊直接貼,中文是說明。2026-12-11 上架後,和公開頁內嵌的 listing 資料逐欄對過:
除了平台在標籤最前面加的分類標籤 `marketing`,每一欄都和這裡一字不差。
2026-12-16 在後台改了名稱、Summary、標籤和 Use cases,這裡已跟著改,這四欄改完又和公開頁的資料對過一次。
原本的名稱裡沒有 visibility、brand、ChatGPT 這幾個字,改名是為了讓市集搜尋找得到。套件裡的標題(SKILL.md 和 build.py 的 title)維持短名稱。
套件用 `python3 agensi/build.py` 產生 `dist/agensi/ai-answer-sov-sampler.zip`。改了 SKILL.md 或腳本,要重新組裝、上傳新版,再回頭對一次這裡的說法。
在後台改了文案,這裡要跟著改。

付費 listing 要先接好收款方式(台灣走 Zoneless),送審前已接好。身分驗證是領款的條件:收入可領之後 12 個月內沒完成,那筆錢會失效(條款 7.3b)。30 天內退款會收回創作者分潤。

| 欄位 | 內容 |
|---|---|
| 名稱 | AI Answer Share-of-Voice Sampler: ChatGPT Brand Visibility(58 字元,表單上限 60) |
| skill name | `ai-answer-sov-sampler` |
| 價格 | US$9.99 一次性(表單的價格框標示只收整數,9.99 照樣存進去、送審也過了) |
| 分類 | Marketing & SEO |
| 相容性 | Universal(不限定 agent),另附 Compatibility Note:要能呼叫 Agensi 工具、能跑 Python |
| 附加工具 | 必要:cloro「ChatGPT answer with web search」、AnyAPI「Perplexity Search」。存檔時表單會問要不要加工具,這兩個都要加,不能按「Continue without tools」。SKILL.md 以這兩個名稱指稱工具,名稱不同時要同步改 SKILL.md。工具價格會變,listing 和 SKILL.md 都不寫價格(Agensi 文件 /docs/skills-that-use-tools 的送審清單)。工具在 live skill 裡實際跑過才有 +10% 排名加權。 |
| 需求 | Python 3.9+(只用標準函式庫)、能呼叫 Agensi 工具的 agent;工具呼叫從買家的 Agensi 餘額扣。不需要 API key。 |
| 沒填 | logo、截圖、影片、文件網址、支援方式。 |

### Summary

```
Measure your AI visibility: how often ChatGPT and Perplexity cite and mention your brand, and who they cite instead. Share of voice from repeated samples, spread shown, no API keys.
```

### What it does

一行一格,共 6 格。

```
Asks each of your 20–40 customer questions several times on ChatGPT and Perplexity through Agensi tools
Measures citation rate and mention rate separately for each question and engine, as k of n with the spread
Ranks every domain the answers cite, so you see which competitors, media and forums AI points people to
Separates the pages Perplexity's search found from the pages its answer actually links to
Fact-checks what answers say about your prices and plans: correct, wrong, outdated or unverifiable
Quotes the total before any paid tool runs and saves every answer word for word as evidence
```

### Who it's for

| Who they are | What they get | A request they could try |
|---|---|---|
| SEO and AEO consultants | AI visibility numbers a client can check, with the sample count behind every rate | Measure how often ChatGPT and Perplexity cite my client against their three main competitors |
| Marketing managers asked whether ChatGPT recommends them | A probability with its spread instead of one screenshot | How often does Perplexity mention us when people ask for project management software? |
| Brand and PR teams | Which sites AI answers cite instead of yours, and what they say about you | Which sites do AI answers cite when people compare us with our biggest competitor? |
| Product marketers | Wrong or outdated prices and plans in AI answers, traced to the page they came from | Check whether ChatGPT gets our pricing right |

### Description

公開頁的標題是 About this skill。

```markdown
Do ChatGPT and Perplexity cite your brand in one answer out of ten, or in nine? This skill asks each of your customer questions several times through Agensi tools and reports how often you're cited and mentioned, as k of n with the spread. There's no 0–100 score: a script does the counting, so every number can be checked.

**How it works**

1. Your agent helps you write a fixed set of 20–40 questions the way customers ask them: category, comparison, problem, brand and pricing questions.
2. It gets the current tool prices, shows the total and waits for your OK.
3. It asks each question several times through Agensi tools (ChatGPT with web search, and Perplexity Search), so you don't need OpenAI or Perplexity API keys.
4. An included Python script with no dependencies scores every saved answer. Your agent collects answers and judges facts; the script does all the counting.

**What you get**

- **Citation rate and mention rate per question and engine, kept apart.** Cited means your site is among the answer's sources; mentioned means the answer's own text names you. "Mentioned but not cited" is a common pattern, and a fixable one.
- **Spread (standard deviation)**, so you can tell a real change from noise.
- **Share of voice:** every domain the answers cite, ranked, whether competitors, media, forums or comparison sites.
- **Perplexity's search results kept apart from what its answer used.** The Perplexity tool returns about ten search results per answer, and the answer links to only some of them. Both are reported, so a page that was only found isn't counted as used.
- **A fact-check of what the answers say about you** (prices, plans, terms), labelled correct, wrong, outdated or unverifiable, with the cited source behind each error.
- **Every answer saved word for word**, as evidence for every number. Failed samples are reported, never hidden.

**Tool uses:** each sample is one tool use. A typical run is 120: 20 questions × 2 engines × 3 samples. Your agent shows the total price before anything runs, and the uses are billed to your Agensi balance.

**Requirements:** Python 3.9+ (standard library only), an agent that can call Agensi tools, and an Agensi balance for the tool uses. No API keys.

**Network access:** the included script makes no network requests and reads no environment variables. Answers are fetched through Agensi tools.

**Limitations:** this is a proxy measurement. Answers collected through tools are not what a signed-in person sees in the ChatGPT or Perplexity apps. Each run is a snapshot, so trends need repeated runs.
```

### Known limitations

```
A proxy measurement: answers come through Agensi tools, not from the ChatGPT or Perplexity apps a signed-in person uses. Each run is a snapshot, so trends need repeated runs. The Perplexity tool has no location setting and in testing answered as if the person asking were in the US, so questions should name the market. The ChatGPT tool can't run from a few places, including China, Hong Kong and Macau; the skill then asks which country to use instead. Tool uses are billed to your Agensi balance. It doesn't check whether AI crawlers can reach your site, and it doesn't schedule or monitor runs.
```

### Technical details

```
One standalone Python script, scripts/compute_sov.py, standard library only. Your agent collects answers with Agensi tool calls and saves one JSON line per sample: the answer text and the URLs it cites. The script reads that file and writes one JSON file.

Estimate: python3 scripts/compute_sov.py estimate --queries 20 --samples 3 --price chatgpt=<quoted> --price perplexity=<quoted>
Score: python3 scripts/compute_sov.py score responses.jsonl --brand-domain example.com --brand-names "Example,Example Inc" -o sov.json

For each question and engine: usable and failed samples, citation rate, mention rate, standard deviation, share of voice and, for Perplexity, the share of answers whose own text links to the brand. Failed samples are counted separately and left out of every rate.

Tool uses: one per sample, quoted before anything runs. Answers are collected one question at a time, one batch per engine.

No API keys, no environment variables, no telemetry. The script makes no network requests. Needs an agent that can call Agensi tools and run Python 3.9+.
```

### Compatibility Note

公開頁不顯示(Listing A 是這樣)。

```
Needs an agent that can call Agensi tools through the Agensi connector, such as Claude Code, and run Python 3.9+.
```

### Demo

後台「See it in action (demo)」那一區的 The request 和 The result 兩格。公開頁的標題是 Example session with this skill installed,
預設收起,按 Show full output 才展開;Result 照 Markdown 顯示,三張表都正常。上傳 ZIP 後表單會自己編一段示範請求和結果,一定要換掉。

內容是 2026-12-11 以 Matomo(開源網站分析工具,選它是因為名稱可以公開,我們和它沒有關係)實跑一小輪的結果:
5 題 × ChatGPT、Perplexity × 每格 2 次,共 20 個回答,工具費 US$0.07。數字出自那次 compute_sov.py 輸出的 sov.json,
引文從存下的回答原文複製;事實核對對照 matomo.org 當天的公開頁。每格 2 次低於 skill 預設的 3 次,所以 Result 開頭寫明每一列都是低信心。

連結檢查:Listing A 的測試站完整網址在存檔時被擋過。這份 Demo 的網域都不帶 https://,matomo.org 這類真實網域在草稿自動存檔和送審時都沒被擋。

Request:

```
Measure how often ChatGPT and Perplexity recommend Matomo when people ask which web analytics tool to use. Its sites are matomo.org and matomo.cloud. Use the 5 questions we approved, in US English, 2 samples each.
```

Result:

````markdown
## AI answer share of voice: Matomo

*A real run from 11 December 2026 for Matomo, an open-source web analytics platform, picked because its name can be shown. We're not affiliated with Matomo. Nothing is renamed and the numbers are unchanged.*

**Proxy measurement.** Answers were collected through Agensi tools, not from the ChatGPT or Perplexity apps a signed-in person uses.

- 5 questions × 2 engines × 2 samples: 20 answers, all usable, none retried. Tool fees: US$0.07.
- 2 samples is below the skill's default of 3, so every row below is low confidence.
- The ChatGPT tool was set to the US. The Perplexity tool has no location setting. All 20 answers were in English.
- None of the questions name the brand.

## By engine

| Engine | Brand cited | Linked in the answer text | Brand mentioned |
|---|---|---|---|
| ChatGPT | 9 of 10 | – | 9 of 10 |
| Perplexity | 4 of 10 (in its search results) | 3 of 10 | 8 of 10 |

Both engines name Matomo in most answers. Perplexity names it twice as often as its search returns Matomo's own pages.

## Per question

| Question | Engine | Cited | Linked in text | Mentioned | Top cited domains | What the answer said |
|---|---|---|---|---|---|---|
| I run a small WordPress blog and want visitor stats without showing a cookie banner. What analytics tool should I use? | ChatGPT | 1 of 2 | – | 1 of 2 | github.com (2), independentwp.com (2), ingest.plausible.io (2) | "For a small WordPress blog, I'd recommend Independent Analytics." Matomo came third in the other answer. |
| | Perplexity | 0 of 2 | 0 of 2 | 0 of 2 | convertnow.tools (2), plausible.io (2), wordpress.com (2) | "For a small blog, Independent Analytics is a good pick" |
| Our company in the EU wants to stop using Google Analytics because of GDPR. What are good alternatives? | ChatGPT | 2 of 2 | – | 2 of 2 | betterineurope.eu (2), commission.europa.eu (2), cookieconfirm.com (2) | Matomo second after Plausible in both: "Best for: Companies wanting something closer to Google Analytics in functionality." |
| | Perplexity | 2 of 2 | 1 of 2 | 2 of 2 | eualts.eu (2), europealternative.com (2), europeantechmap.eu (2) | "Matomo is the best-known option and can be self-hosted or used in the cloud" |
| What's the best open-source web analytics platform for a mid-sized online store? | ChatGPT | 2 of 2 | – | 2 of 2 | bootstrap.build (2), conclick.io (2), itechguides.com (2) | "For a mid-sized online store, my top recommendation is Matomo." |
| | Perplexity | 0 of 2 | 0 of 2 | 2 of 2 | bootstrap.build (2), cgt.octabyte.io (2), contentsquare.com (2) | "Matomo is the strongest pick for a mid-sized online store." Both answers, with no Matomo page in the search results. |
| Which website analytics tools let us keep all the visitor data on our own servers? | ChatGPT | 2 of 2 | – | 2 of 2 | analytics-alternatives.com (2), bootstrap.build (2), goatcounter.com (2) | Matomo first in both: "Closest alternative to Google Analytics." |
| | Perplexity | 2 of 2 | 2 of 2 | 2 of 2 | cgt.octabyte.io (2), joncphillips.com (2), leadfeeder.com (2) | "Plausible Community Edition, Matomo, and Umami can all be self-hosted" |
| We're a nonprofit with almost no budget. Which website analytics tool would you recommend? | ChatGPT | 2 of 2 | – | 2 of 2 | analytics.google.com (2), humblytics.com (2), kurums.com (2) | Google Analytics 4 first, then "3. Matomo — best for privacy and data ownership" |
| | Perplexity | 0 of 2 | 0 of 2 | 2 of 2 | appterly.com (2), blog.techsoup.org (2), devcollaborative.com (2) | "Matomo's free self-hosted version is an option, though it requires hosting" |

With 2 samples most domains tie at 2, and the script lists ties alphabetically. matomo.org also has 2 in every row where Cited is 2 of 2, but sorts after the three shown.

## Share of voice: domains cited, across all 20 answers

| Rank | Domain | Answers | What it is |
|---|---|---|---|
| 1 | **matomo.org** | 13 | the brand |
| 2 | plausible.io | 12 | competitor |
| 3 | wordpress.org | 9 | WordPress plugin directory |
| 4 | leadfeeder.com | 7 | a software company's blog posts comparing analytics tools |
| 5 | bootstrap.build | 6 | articles ranking analytics tools |
| 5 | umami.is | 6 | competitor |

Six more domains appear in 4 answers each, including posthog.com and github.com.

Matomo's site is the most cited, one answer ahead of Plausible's. Among the links Perplexity's answers actually used, Plausible leads 4 to 3.

## Fact-check (judgment)

15 distinct claims about Matomo, checked against matomo.org on the same day: 12 correct, 0 wrong, 0 outdated, 3 unverifiable (kept out of any ratio).

- Correct: self-hosting is free, while heatmaps and funnels cost extra. Matomo's ecommerce page says the same.
- Correct: Matomo's operating company is registered in New Zealand. Both ChatGPT answers to the EU question pointed this out.
- Correct, with the caveat kept: one answer listed "Can be configured without cookies." for Matomo. Matomo's own FAQ adds that switching cookies off doesn't by itself remove the need for consent in most European countries, and the same answer said consent requirements "depend on configuration and jurisdiction".
- Unverifiable: "Closest alternative to Google Analytics", "Large plugin ecosystem", and a comparison table that marks Matomo as having no consent manager. These are opinions, or not stated on Matomo's pages.

## What to look at first (judgment)

1. The WordPress question is the gap. Perplexity didn't name Matomo in either answer, and ChatGPT named it in one, third after Plausible and Independent Analytics. Both engines led with WordPress plugins and Plausible. Matomo does have a WordPress plugin, and ChatGPT cited its plugin page in 6 of its 10 answers.
2. Perplexity names Matomo more than it uses Matomo's pages. For the store and nonprofit questions it named Matomo in all 4 answers, but its search returned no Matomo page, so it drew on articles that rank analytics tools. Pages that answer those two questions directly are worth checking.
3. Plausible is one answer behind overall and ahead in the links Perplexity's answers used.

These results are a proxy measurement and a single-point-in-time snapshot. AI answers are not deterministic, so reading a trend needs repeated measurements.
````

### Tags

順序照重要性排:Listing A 存了 14 個標籤,公開頁只顯示前 8 個,而且平台加的類別標籤排在最前面。
現在存的是 13 個:平台在最前面加了分類標籤 `marketing`,後面 12 個和下面一樣。最後 3 個是 2026-12-16 加的;
後台新增的標籤接在既有標籤後面,所以它們不在公開頁顯示的前 8 個裡,只進搜尋。

```
share-of-voice, ai-visibility, chatgpt, perplexity, aeo, geo, brand-monitoring, llm-citations, seo, ai-search, brand-mentions, competitor-analysis
```

### Requires 與權限

| 欄位 | 上架值 |
|---|---|
| Requires | `Python 3.9+`、`Agensi balance for tool uses` |
| Optional | 不填 |
| Tools | Terminal / Shell、Read Files、Write Files。Network Access 不勾:腳本不連網,工具呼叫走 Agensi 連線。表單若有和外部工具、MCP 相關的勾選項,照實勾。 |
| File Scopes | `*.txt`、`*.jsonl`、`*.json` |

Note for buyers:

```
Every sample is one paid tool use. Your agent shows the total and waits for your OK before calling any tool.
```

Permissions notes:

```
The script makes no network requests and reads no environment variables. Answers come from Agensi tool calls billed to your Agensi balance. It writes only queries.txt, responses.jsonl and sov.json.
```

### FAQ

**Do I need OpenAI or Perplexity API keys?**
No. Answers are collected through Agensi tools and billed to your Agensi balance. Your agent shows the price before anything runs.

**Is this what my customers see in ChatGPT?**
No. It's a proxy measurement: the apps use different system prompts, retrieval, personalisation and location. Use it to compare questions, competitors and runs, not as a picture of what one person sees.

**Why ask each question more than once?**
AI answers change from one ask to the next. "Cited in 2 of 3 answers", with its spread, tells you how likely you are to appear. One answer doesn't.

**What's the difference between cited and mentioned?**
Cited means your site is among the answer's sources. Mentioned means the answer's own text names your brand. Mentioned but not cited usually means the AI knows you but sends readers to other sites.

**How many tool uses does a run take?**
One per sample: questions × engines × samples. A typical run is 20 × 2 × 3 = 120. A first run of about 5 questions is a cheap way to check that the questions work.

### Use cases

後台「Tags, Categories, Usecases」那一區(預設收起),一行一格,共 4 格。公開頁不顯示。
2026-12-16 換成下面這 4 句,第 3 句沒變。

```
Measure AI visibility: how often ChatGPT and Perplexity cite or mention a brand for customer questions
Get share of voice against competitors: which brands, media and forums AI answers cite instead
Catch wrong or outdated prices and plans in AI answers, with the page they came from
Track AI visibility and brand mentions between runs, with spread to separate change from noise
```

### 不是我們寫的欄位

平台自己產生的欄位,2026-12-11 從公開頁內嵌的 listing 資料讀回來:best_for 是下面這段,usage_example 是空的。
2026-12-16 改名後再讀一次,兩個都沒變。

```
Samples customer questions repeatedly in ChatGPT and Perplexity; reports citation/mention rates, spread, and cited domains.
```

---

## 已知限制(v1)

- Listing A 的 HTML 報告與 `references/` 是繁體中文;英文買家由 agent 依 JSON 直接寫報告。
  要出英文版,做法是讓 build_report.py 支援語系,不是另存一份。
- Listing A 不含渲染比對與 CrUX:那兩項需要執行外部程式(Chromium)與讀 API key,
  放在 plugin 版的 `audit_extras.py`,不進 Agensi 套件。
- 兩邊的 SKILL.md 是分開寫的(plugin 版繁中、Agensi 版英文)。判讀準則改了,兩邊都要改。
