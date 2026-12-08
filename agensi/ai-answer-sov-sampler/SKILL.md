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
- **Save every tool result exactly as returned.** Never edit, summarise or re-type an answer. The saved answers are the only evidence when someone questions a number.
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

- **Brand domain:** the site that should be cited, for example `example.com`.
- **Brand names:** every spelling and language customers use, for example `Example, Example Inc, 範例`. Missing aliases undercount mentions.
- **Main competitors** (optional, two to five). They make the share-of-voice table easier to read.
- **Market and language.** Questions in different languages are reported separately, because one brand often performs very differently across languages.

### 2. Design the question set

This step decides whether the report is worth anything.

- Write 20 to 40 questions **the way a real person types them**, as a full sentence with context, not as keywords. For example, write "I'm a freelancer in Taiwan, which accounting software do you recommend? It needs to issue invoices", not "accounting software best 2026".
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

For each question, engine and sample, get a quote with `quote_tool` and run it with `run_tool`, using the question **exactly as approved**. Don't add instructions such as "cite your sources" or "list brands", because that changes what you are measuring. Use the same tool settings, such as country or language, for every call and note them for the report. Every sample must be its own call.

These answers are not failures, and none of them uses up a retry:

- **The job is still running.** Call `check_job` with its `job_id` until it finishes. Save the finished result that `check_job` returns.
- **The price changed since the quote.** Nothing was charged. Get a new quote for the same call and run it. If the Perplexity tool answers this way again, quote it once more with `route` set to one of the values the tool lists. Keep that route for the rest of the run, so every sample is collected the same way, and note it in the report. If a new quote costs more than the price the user approved, ask before running it.
- **The quote says the tool is busy.** Nothing was charged. Wait a minute or two and quote again. Collect other calls, such as the other engine's, in the meantime.
- **An Agensi call times out.** The connection timed out, not necessarily the tool. A job keeps running when `check_job` times out: check it again later. Running the same quote again with `run_tool` is safe, because it returns that run and never charges twice. If `quote_tool` times out, quote again.

This answer is a failure, although nothing is charged:

- **The tool found no answer.** The result has no answer text and says `"found": false`, for example with `"reason": "not_found"`. The Perplexity tool does this fairly often. Retry it like any failed call, with the same settings and route.

Each sample gets exactly one line in `responses.jsonl`. Append it as soon as the sample has its final result:

```json
{"query": "<the question>", "engine": "chatgpt", "tool": "cloro", "sample": 1, "response": <the tool result exactly as returned>}
```

If a call fails, retry it once. If the retry works, its result is the sample; keep a count of retried calls for the report. If the retry fails too, record the failure and move on. Failures are reported, never hidden:

```json
{"query": "<the question>", "engine": "perplexity", "tool": "anyapi", "sample": 2, "error": "<the error message>"}
```

A result that says `"found": false` can also be saved as `response`, exactly as returned. The script reports it as `tool found no answer for this input` and counts it as a failed sample.

### 5. Score

```bash
python3 scripts/compute_sov.py score responses.jsonl \
  --brand-domain example.com --brand-names "Example,Example Inc" -o sov.json
```

The script prints one line per question and engine and the path of `sov.json`.

If some samples come back as `could not find answer text in tool output (top-level keys: ...)`, that tool's output format is one the script doesn't recognise. For those records only, replace `response` with `{"answer": "<the answer text, copied exactly>", "citations": ["<each cited URL, exactly as returned>"]}` and run `score` again. Copy, never paraphrase, and tell the user you did this.

A sample reported as `tool found no answer for this input` is different. The tool returned no answer, so there is nothing to copy: leave it as a failed sample.

### 6. Fact-check the answers that mention the brand

This step is your judgment, so label it as judgment in the report. For answers that state facts about the brand, such as prices, plans, features or terms, compare them with a source the user provides. Use four labels, not two: **correct / wrong / outdated / unverifiable**.

- Check whether a "wrong" fact used to be true. Prices change.
- Look at that answer's `citations` to find where the error came from. Often the AI faithfully repeated an out-of-date third-party page, and that page is what needs fixing.
- Without an auditable source for the right answer, don't call anything a hallucination.
- "Unverifiable" is usually the biggest group. Report it separately and keep it out of any accuracy percentage.

### 7. Report

For each question:

- the citation rate with its sample count (for example "2 of 3"),
- the mention rate,
- what the AI actually said, as a short quote from the saved answer,
- the top three cited domains.

Then:

- give the overall share of voice (`overall_share_of_voice`) and where the brand ranks,
- report failed samples whenever `failed_samples` is above zero, saying how many and why, and say how many calls had to be retried,
- mark any row with fewer than 3 usable samples as low confidence.

End with this sentence: "These results are a proxy measurement and a single-point-in-time snapshot. AI answers are not deterministic, so reading a trend needs repeated measurements."

## Judgment rules

- **Citation and mention are different.** `citation_rate` counts answers whose sources include the brand's domain or one of its subdomains. The tools' source lists can include pages the answer text never marks inline, so read a citation as "listed among the answer's sources", not "linked in the text". `mention_rate` counts answers whose own text names the brand, whether or not its site is among the sources. Source titles, link addresses and links whose text is only a domain don't count, because they are citation markers, not the answer naming the brand. High mentions with low citations is the most common and most fixable pattern: the AI knows the brand but sends the traffic elsewhere. It usually means the brand's facts live on third-party sites and its own pages don't offer answers worth citing.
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
| `brand_domain`, `brand_names` | What was matched. The domain is normalised, so `https://www.example.com/` becomes `example.com`. |
| `engines_used` | Engine and the tool it came from |
| `results[].engines.<engine>.summary` | `usable_samples`, `failed_samples`, `citation_rate`, `mention_rate`, `citation_stdev`, `share_of_voice` |
| `results[].engines.<engine>.samples[]` | Each scored answer: `answer`, `citations`, `cited_domains`, `brand_cited`, `brand_mentioned`, `citation_field`, or `error` |
| `overall_share_of_voice` | Top 25 cited domains across all answers. Each answer counts a domain once. |

`citation_field` records which list the citations were taken from. For ChatGPT answers the script uses `citationPills` and falls back to `sources` when an answer has none. Despite the name, `citationPills` can list every source the answer shows, not only the ones marked in the text.

## Out of scope

- Scheduling and ongoing monitoring. Each run is a snapshot.
- Checking whether AI crawlers can technically reach the brand's site. Low citation rates often have a technical cause, which is worth checking separately.
