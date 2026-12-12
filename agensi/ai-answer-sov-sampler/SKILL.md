---
name: ai-answer-sov-sampler
description: Measures how often ChatGPT and Perplexity cite or mention a brand when answering the questions its customers ask, and which domains those answers cite instead (share of voice). Samples every question several times because AI answers vary, collects the answers through Agensi tools so no OpenAI or Perplexity API key is needed, and computes citation rate, mention rate, spread and share of voice with an included script. Use when someone wants to know whether AI assistants recommend their brand or its competitors, wants AI visibility numbers they can show a manager, or wants to check what AI answers say about their prices or plans.
---

# AI Answer Share-of-Voice Sampler

Measures how likely AI answers are to cite or mention a brand, and which sites they cite for the same questions.

## Three premises to state before any numbers

Skip any of these and the numbers can't be handed to anyone.

1. **This is a proxy measurement.** Answers collected through tools are not what a signed-in person sees in the ChatGPT or Perplexity apps, which use different system prompts, retrieval, personalisation and location. Every report says "proxy measurement" and never claims to show what customers see.
2. **AI answers are not deterministic.** Ask the same question ten times and you get ten different answers. Visibility is a probability (cited in k of n samples), not yes or no. One sample means nothing, so the default is 3 samples per question per engine.
3. **A change only counts if it beats the spread.** That is what `citation_stdev` is for. A citation rate moving from 0.4 to 0.5 with a standard deviation of 0.5 is noise, not improvement.

## Ground rules

- **Every number comes from `scripts/compute_sov.py`.** You collect answers and judge facts. The script does the counting. Don't compute, round or adjust rates yourself.
- **Show the cost and get a clear yes before calling any paid tool.**
- **Save every answer exactly as returned.** For each sample, save the answer's full text and the URLs it cites, copied character for character (step 4 says which fields). Never edit, summarise or shorten them. The saved answers are the only evidence when someone questions a number.
- **Don't change the questions to make the numbers look better.** Once the question set is approved it is the measuring stick, and changing it breaks every comparison.
- **Answer in the user's language.** If they write in Chinese, use Traditional Chinese with Taiwan terminology unless they wrote in Simplified Chinese.

## Requirements

- Python 3.9 or newer. The script uses only the standard library, so there is nothing to install.
- Agensi credits for the tool calls. Prices are quoted before anything runs.
- The Agensi tools attached to this skill:
  - **ChatGPT answer with web search** (by cloro), for the `chatgpt` engine.
  - **Perplexity Search** (by AnyAPI), for the `perplexity` engine.

  Either tool alone works. Both together give a fuller picture.

## Network access

`scripts/compute_sov.py` makes **no network requests** and reads no environment variables. It reads the JSONL file you give it and writes one JSON file. You fetch every answer yourself through Agensi tool calls, which are billed to the user's Agensi credits.

## Workflow

### 1. Gather the inputs

- **Brand domains:** the brand's site, for example `example.com`. Its subdomains, such as `shop.example.com`, count automatically. If the brand has other sites, such as a regional domain or a separate product site, list them too, or answers citing them won't count as citing the brand.
- **Brand names:** every spelling and language customers use, for example `Example, Example Inc, 範例`. Missing aliases undercount mentions. Ask about product names as well, because an answer may name only the product. A name counts wherever it appears in the answer text, even inside another word, and case is ignored. So leave out short or common words, such as a product called "One", which would also match "someone". If you leave a name out, say so in the report, because answers that use only that name aren't counted as mentions.
- **Main competitors** (optional, two to five). They make the share-of-voice table easier to read.
- **Market and language.** Questions in different languages are reported separately, because one brand often performs very differently across languages. The ChatGPT tool also needs the market's country, and it refuses a few countries, which its parameters list. If it refuses the market's country, tell the user before quoting and run from a country they choose, then say in the report which country the ChatGPT answers came from.

### 2. Design the question set

This step decides whether the report is worth anything.

- Write 20 to 40 questions **the way a real person types them**, as a full sentence with context, not as keywords. For example, write "I'm a freelancer in Taiwan, which accounting software do you recommend? It needs to issue invoices", not "accounting software best 2026".
- Name the market in the questions, as "in Taiwan" does above, unless the market is the US. The Perplexity tool has no location setting. In testing it answered as if the person asking were in Washington, D.C., so a question that doesn't say where can get an answer for the US, sometimes in English.
- Mix the intents. A starting point is brand 15%, category 30%, comparison 25%, problem 20% and transactional 10%.

| Type | Example | Value |
|---|---|---|
| Brand | "What does Example Inc do?" | Low. These people are already looking for you. |
| Category | "Which accounting apps work well for small studios?" | **High** |
| Comparison | "Example or Acme for a five-person team?" | **High** |
| Problem | "How do I choose accounting software?" | Medium to high |
| Transactional | "How much is Example's annual plan?" | Medium. This is where factual errors show up. |

- Show the list to the user and get approval. Someone who knows the customers should review it.
- Save the approved list as `queries.txt` and treat it as fixed.

A first small run of about 5 questions, to check that the questions work, is a good idea before the full run. `references/query-design.md` (Traditional Chinese) covers this step in more depth.

### 3. Quote the cost, then ask

1. Call `quote_tool` for each attached tool to get the current price per call.
2. Run the estimate with those prices:

   ```bash
   python3 scripts/compute_sov.py estimate --queries 20 --samples 3 \
     --price chatgpt=<quoted price> --price perplexity=<quoted price>
   ```

3. Show `total_calls` and `estimated_usd` to the user, and continue only after a clear yes. If the output has a `warning`, explain it: fewer than 3 samples has little statistical meaning.

### 4. Collect the answers

Collect one question at a time. For each question and engine, quote all of that question's samples as one batch: call `quote_tool` with `requests`, repeating the same request once per sample, then run it with `run_tool`. The batch is priced and approved once, but each sample is still its own call with its own answer. Keep a batch to one question, so its answers stay short enough to read in full.

Send the question **exactly as approved**. Don't add instructions such as "cite your sources" or "list brands", because that changes what you are measuring. Use the same settings, such as the ChatGPT tool's country, for every call and note them for the report, including that the Perplexity tool has no location setting.

The batch result lists one entry per sample under `results`. Each entry holds the same `data` as a single call would.

These answers are not failures, and none of them uses up a retry:

- **Some uses are still running.** A use whose `status` is `starting` or `running` hasn't finished. The ChatGPT tool sometimes still shows `starting` after the other uses are done. Call `check_job` with the batch id until every use has finished. A running use's note may say to check its own job id: that returns only that use, never the batch as a whole, so check the batch id again before saving.
- **The price changed since the quote.** Nothing was charged. Quote the same batch again and run it. If the Perplexity tool answers this way again, quote it once more with `route` set to one of the values the tool lists, in every request. Keep that route for the rest of the run, so every sample is collected the same way, and note it in the report. If a new quote costs more than the price the user approved, ask before running it.
- **The quote says the tool is busy.** Nothing was charged. Wait a minute or two and quote again. Collect other batches, such as the other engine's, in the meantime.
- **An Agensi call times out.** The connection timed out, not necessarily the tool. The uses keep running when `check_job` times out: check again later. Running the same quote again with `run_tool` is safe, because it returns that run and never charges twice. If `quote_tool` times out, quote again.

This answer is a failure, although nothing is charged:

- **The tool found no answer.** The use's result has no answer text and says `"found": false`, for example with `"reason": "not_found"`. The Perplexity tool does this fairly often.

Retry each failed use once, in a new batch that holds only the failed samples, with the same settings and route. If the retry works, its result is the sample; keep a count of retried calls for the report. If the retry fails too, record the failure and move on. Failures are reported, never hidden.

The failed use wasn't charged, so its retry still fits within the cost the user approved: run it without asking again. Ask first only if the retry's quote costs more per call than the price they approved.

#### Save each sample

Each sample gets exactly one line in `responses.jsonl`. Append the lines as soon as a batch has its final results. Save only what scoring needs:

| Engine | `answer` | `citations` |
|---|---|---|
| `chatgpt` (cloro) | `data.result.text` | the `url` of each item in `data.result.citationPills`. If that list is empty, use `data.result.sources` instead and note it for the report. |
| `perplexity` (AnyAPI) | `data.data.answer` | the `url` of each item in `data.data.citations` |

```json
{"query": "<the question>", "engine": "chatgpt", "tool": "cloro", "sample": 1, "response": {"answer": "<the answer text>", "citations": ["<URL>", "<URL>"]}}
```

- Copy the answer text whole and character for character, including any reference lines at its end. Never summarise, shorten or translate it.
- List each URL once, in the order it first appears, copied exactly. `citationPills` often repeats a URL. Keeping one copy changes no number, because each answer counts a domain once.
- Save nothing else from the result. The ChatGPT tool also returns other fields, such as suggested follow-up questions (`followUpForm`), which can name the brand even when the answer doesn't. They aren't the answer, so they don't count as mentions.
- If a result doesn't have these fields, the tool's format has changed. Save that use's whole entry from `results`, exactly as returned, as `response`. The script then tries to read it.

A failed sample gets an `error` line instead. For a use that found no answer, the tool's reason will do, such as `found: false, reason: not_found`:

```json
{"query": "<the question>", "engine": "perplexity", "tool": "anyapi", "sample": 2, "error": "<the error message>"}
```

### 5. Score

```bash
python3 scripts/compute_sov.py score responses.jsonl \
  --brand-domain example.com --brand-names "Example,Example Inc" -o sov.json
```

If the brand has more than one site (step 1), give them all, comma-separated: `--brand-domain example.com,example.net`.

The script prints one line per question and engine, with the counts behind the rates, such as `cited 2/3  mentioned 3/3  text links 1/3  usable 3/3`, and then the path of `sov.json`.

If some samples come back as `could not find answer text in tool output (top-level keys: ...)`, the result saved for them is in a format the script doesn't recognise. For those records only, replace `response` with the short form from step 4, copied exactly, and run `score` again. Copy, never paraphrase, and tell the user you did this.

If a sample comes back as `tool output is a whole batch`, a whole batch result was saved as one sample. Give each entry of `results` its own line, as step 4 describes, and run `score` again.

A sample reported as `tool found no answer for this input` is different. The tool returned no answer, so there is nothing to copy: leave it as a failed sample.

### 6. Fact-check the answers that mention the brand

This step is your judgment, so label it as judgment in the report. For answers that state facts about the brand, such as prices, plans, features or terms, compare them with a source the user provides. Use four labels, not two: **correct / wrong / outdated / unverifiable**.

- Check whether a "wrong" fact used to be true. Prices change.
- Look at that answer's `citations` to find where the error came from. Often the AI faithfully repeated an out-of-date third-party page, and that page is what needs fixing.
- Without an auditable source for the right answer, don't call anything a hallucination.
- "Unverifiable" is usually the biggest group. Report it separately and keep it out of any accuracy percentage.

### 7. Report

Start with one table, with a row for each question and engine, filled from that row's `summary` in `sov.json`:

| Question | Engine | Cited | Linked in text | Mentioned | Top cited domains | What the answer said |
|---|---|---|---|---|---|---|
| Which accounting apps work well for small studios? | ChatGPT | 2 of 3 | – | 3 of 3 | example.net (3), example.com (2), example.org (2) | "Example is a popular choice for small studios…" |
| | Perplexity | 1 of 3 | 0 of 3 | 2 of 3 | example.org (3), example.net (2), example.com (1) | "Acme and Example both offer…" |

- **Cited**, **Linked in text** and **Mentioned** are `cited_samples`, `text_linked_samples` and `mentioned_samples`, each out of `usable_samples`. Write them as "2 of 3", not as 0.667 or a percentage.
- **Linked in text** is for Perplexity. ChatGPT's `text_linked_samples` is `null`, so write "–".
- **Top cited domains** are the first three entries of that row's `share_of_voice`, with their counts. For Perplexity these are its search results (see Judgment rules).
- **What the answer said** is a short quote copied from one of that row's saved answers, preferably one that names the brand or a competitor.
- Mark any row with fewer than 3 usable samples as low confidence.

Then:

- give the overall share of voice (`overall_share_of_voice`) and where the brand ranks, and the same for links in the answer text (`overall_text_link_share_of_voice`),
- report failed samples whenever `failed_samples` is above zero, saying how many and why, and say how many calls had to be retried,
- if any answers came back in another language, or answered for another country than the questions' market, say which and how many.

End with this sentence: "These results are a proxy measurement and a single-point-in-time snapshot. AI answers are not deterministic, so reading a trend needs repeated measurements."

## Judgment rules

- **Citation and mention are different.** `citation_rate` counts answers whose sources include the brand's domain or one of its subdomains. The tools' source lists can include pages the answer text never marks inline, so read a citation as "listed among the answer's sources", not "linked in the text". `mention_rate` counts answers whose own text names the brand, whether or not its site is among the sources. Source titles, link addresses and links whose text is only a domain don't count, because they are citation markers, not the answer naming the brand. High mentions with low citations is the most common and most fixable pattern: the AI knows the brand but sends the traffic elsewhere. It usually means the brand's facts live on third-party sites and its own pages don't offer answers worth citing.
- **Perplexity's sources are search results.** The Perplexity tool's `citations` lists the pages its search returned, often about ten, and the answer usually uses only some of them, which it lists at the end of its text. So a Perplexity citation means the brand's page was among the search results, not that the answer used it. `text_link_rate` counts what the answer itself used: the share of answers whose own text links to the brand. Report it next to every Perplexity `citation_rate`, and use `text_link_share_of_voice` and `overall_text_link_share_of_voice` for the sites Perplexity's answers actually used. The ChatGPT tool's answers carry no links in their text, because their sources come separately as `citationPills`, so their `text_link_rate` is `null`: leave it out for ChatGPT.
- **Share of voice is the most useful part.** It lists **every** cited domain, not just the brand's. Check three things:
  - Are the top domains competitors, or media, forums and comparison sites? The latter means no brand owns the category yet, which is an opportunity.
  - Where does the brand rank, and how big is the gap?
  - Are unwanted sources showing up, such as outdated articles or negative forums?
- **Keep engines apart.** Don't average ChatGPT and Perplexity into one number. They retrieve differently. Keep languages apart for the same reason.
- **Brand questions inflate the numbers.** Questions that name the brand naturally cite it, so never present them as proof of visibility.
- **A failed sample is not a missed citation.** The script already leaves failures out of the denominator. Say how many there were.

## Never

- Present proxy numbers as what customers see.
- Invent, round or adjust any number, or edit a saved answer.
- Change the question set partway through a run.
- Call a paid tool before the user approves the cost.

## Output reference (`sov.json`)

| Field | Meaning |
|---|---|
| `measurement_type`, `measurement_caveat` | Always `proxy`, plus the caveat to keep in the report |
| `brand_domains`, `brand_names` | What was matched. Domains are normalised, so `https://www.example.com/` becomes `example.com`. `brand_domain` repeats the first domain. |
| `engines_used` | Engine and the tool it came from |
| `results[].engines.<engine>.summary` | `usable_samples`, `failed_samples`, `cited_samples`, `mentioned_samples`, `citation_rate`, `mention_rate`, `citation_stdev`, `share_of_voice`, `text_linked_samples`, `text_link_rate`, `text_link_share_of_voice`, `source_category_samples` |
| `results[].engines.<engine>.samples[]` | Each scored answer: `answer`, `citations`, `cited_domains`, `cited_source_categories`, `text_link_domains`, `brand_cited`, `brand_linked_in_text`, `brand_mentioned`, `citation_field`, or `error` |
| `overall_share_of_voice` | Top 25 cited domains across all answers. Each answer counts a domain once. Each host is its own row, so the brand's subdomains and other sites appear separately. |
| `overall_text_link_share_of_voice` | The same, counting only links written in the answer text. With these tools, only Perplexity's answers have them. |
| `source_category_labels` | Source category ids and their labels. The labels are in Traditional Chinese because the domain table targets Taiwanese sources. |
| `overall_source_categories` | `usable_samples` and, per category, how many usable answers cite it, across all queries and engines |
| `overall_unclassified_domains` | Top 15 cited domains that are not in the category table, counted by answers |

`source_category_samples` counts, per category, the usable answers that cite at least one source of that kind: the brand's own site, forums (PTT, Dcard, Mobile01, Reddit), social, video, maps, news, blogs, industry platforms, reference, government, or unclassified. The table only knows Taiwanese and major global sites, so report categories only for Taiwanese markets, and only when the user asks where AI answers draw from. Write "4 of 9 answers cite forums", never a share. Do not draw conclusions from the `unclassified` count: competitors' own sites land there, and nearly every answer has one.

`cited_samples`, `mentioned_samples` and `text_linked_samples` count the usable answers behind each rate, so the report can say "2 of 3" without working it out from the rate.

`text_link_domains` lists the domains of every link written in the answer text: the reference lines at its end, inline links and bare URLs. `text_link_rate` is the share of usable answers whose text links to a brand domain. It and `text_linked_samples` are `null` when none of a row's answers has a link in its text, because then there is nothing to count.

`citation_field` records which list the script took the citations from. Samples saved in the short form from step 4 show `citations`, because the list was picked when they were saved. For ChatGPT answers step 4 uses `citationPills`, which despite the name can list every source the answer shows, not only the ones marked in the text.

## Out of scope

- Scheduling and ongoing monitoring. Each run is a snapshot.
- Checking whether AI crawlers can technically reach the brand's site. Low citation rates often have a technical cause, which is worth checking separately.
