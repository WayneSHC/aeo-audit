# Agensi 上架資料

填 Agensi 上架表單用的文案與檢查清單。英文區塊是要貼上平台的內容,中文是給自己看的說明。

套件一律用 `python3 agensi/build.py` 產生(輸出在 `dist/agensi/`)。不要手改 `dist/` 裡的檔案,
那會繞過組裝時的檢查(外連、外部程式、環境變數、frontmatter、檔案大小)。

價格、名稱、分類都是建議,最後由你決定。工具價格是 2026-12-05 查到的,上架前再確認一次。

## 上架前必做(兩個 listing 共通)

1. **名稱相似度(條款 6.3b)**:在市集搜尋 `crawler`、`robots.txt`、`share of voice`、`AI visibility`,
   確認沒有已驗證的 listing 名稱和這裡的相似度達 80%。撞名就改名,SKILL.md 的 `name` 不用動。
2. **沒有站外連結(條款 6.3a)**:套件已由 build.py 擋住;listing 的描述欄位同樣不能放 GitHub、個人網站、免費版連結。
3. **用自己的帳號實際跑一次**:在 Claude Code 之類的 agent 裡裝上套件,照 SKILL.md 走完整流程一遍。

## Listing B 上架前要補的實測(重要)

compute_sov.py 對兩個工具輸出格式的解析,是**依工具說明推測**的,還沒有用真實輸出驗證過。上架前:

1. 用自己的 Agensi 帳號,兩個工具各呼叫一次,把原始輸出各存成一個 JSON 檔,
   放進 `tests/fixtures/agensi/`(例如 `cloro-chatgpt.json`、`anyapi-perplexity.json`)。
2. 跑 `python3 tests/test_compute_sov.py`。有錄製檔時它會自動驗證:解析不報錯、抽得出答案、引用都是網址。
3. 若解析失敗,調整 `compute_sov.py` 的 `ANSWER_KEYS`、`CITATION_KEYS`、`WRAPPER_KEYS`,重新組裝。
4. 錄製檔裡是你問的問題與 AI 的回答;要不要進版控由你決定。

---

## Listing A:AI Crawler Block Finder(免費)

| 欄位 | 內容 |
|---|---|
| 名稱 | AI Crawler Block Finder: robots.txt vs CDN reality |
| skill name | `ai-crawler-block-finder` |
| 價格 | 免費 |
| 分類(建議) | SEO / Marketing |
| 標籤 | aeo, geo, ai-search, robots-txt, crawler, seo, chatgpt, perplexity, json-ld, cloudflare |
| 附加工具 | 選用:Strale「Page Speed Test」(US$0.0702/次)。只有使用者要求並同意報價時才會呼叫。工具在 live skill 裡實際跑過才有 +10% 排名加權。 |
| 需求 | Python 3.10+、能連到受測網站;建議裝 uv(或 `pip install httpx protego beautifulsoup4`)。不需要 API key。 |

### Summary

```
Can AI crawlers really reach and read your page? Compares robots.txt with what your server actually returns to 26 AI bots.
```

### Description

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

**Limitations:** this edition doesn't compare JavaScript-rendered and static pages, though empty shells are still caught. It doesn't measure Core Web Vitals unless you run an attached page-speed tool. Each run is a snapshot.
```

---

## Listing B:AI Answer Share-of-Voice Sampler(建議 US$9.99)

| 欄位 | 內容 |
|---|---|
| 名稱 | AI Answer Share-of-Voice Sampler |
| skill name | `ai-answer-sov-sampler` |
| 價格(建議) | US$9.99 一次性 |
| 分類(建議) | Marketing / SEO |
| 標籤 | ai-visibility, share-of-voice, aeo, geo, chatgpt, perplexity, brand-monitoring, llm-citations, seo, marketing |
| 附加工具 | 必要:cloro「ChatGPT answer with web search」(US$0.0037/次)、AnyAPI「Perplexity Search」(US$0.0026/次)。SKILL.md 以這兩個名稱指稱工具,名稱不同時要同步改 SKILL.md。 |
| 需求 | Python 3.9+(只用標準函式庫);買家需要 Agensi credit 支付工具呼叫。 |

付費 listing 的前置:完成 KYC 與收款方式設定。30 天內退款會收回創作者分潤。

### Summary

```
How often do ChatGPT and Perplexity cite your brand, and who do they cite instead? Repeated sampling, spread shown, no API keys needed.
```

### Description

```markdown
Ask ChatGPT the same question ten times and you get ten different answers. One screenshot of "ChatGPT recommended us" proves nothing. This skill measures AI visibility the way it has to be measured: as a probability, with the spread shown.

**How it works**

1. Your agent helps you design a fixed set of 20–40 realistic questions: category, comparison, problem, brand and pricing questions.
2. It quotes the cost and waits for your OK.
3. It asks each question several times through Agensi tools (ChatGPT with web search, and Perplexity Search), so you don't need OpenAI or Perplexity API keys.
4. An included, dependency-free Python script scores every saved answer.

**What you get**

- **Citation rate and mention rate per question and engine, kept apart.** "Mentioned but not linked" is the most common pattern and the most fixable one.
- **Spread (standard deviation)**, so you can tell a real change from noise.
- **Share of voice:** every domain the answers cite, ranked, whether competitors, media or forums.
- **A fact-check of what the AI says about you** (prices, plans, terms), labelled correct, wrong, outdated or unverifiable, with the cited source behind each error.
- **Every raw answer saved**, as evidence for every number.

**Typical tool cost:** about US$0.38 for 20 questions × 2 engines × 3 samples at the prices when this was listed. It's billed to your Agensi credits, and the exact quote is shown before anything runs.

**Requirements:** Python 3.9+ (standard library only) and Agensi credits for the tool calls.

**Network access:** the included script makes no network requests and reads no environment variables. Answers are fetched through Agensi tools.

**Honest limits:** this is a proxy measurement, because tool answers are not identical to what a signed-in user sees in the apps. Each run is a snapshot, so trends need repeated runs.
```

---

## 已知限制(v1)

- Listing A 的 HTML 報告與 `references/` 是繁體中文;英文買家由 agent 依 JSON 直接寫報告。
  要出英文版,做法是讓 build_report.py 支援語系,不是另存一份。
- Listing A 不含渲染比對與 CrUX:那兩項需要執行外部程式(Chromium)與讀 API key,
  放在 plugin 版的 `audit_extras.py`,不進 Agensi 套件。
- 兩邊的 SKILL.md 是分開寫的(plugin 版繁中、Agensi 版英文)。判讀準則改了,兩邊都要改。
