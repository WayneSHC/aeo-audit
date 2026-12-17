"""Turn measurements into English findings and one output row per page.

Standard library only. Nothing here measures anything: the numbers come from the
skill's `audit.py` (content, structured data, AI crawlers) and from `onpage.py`
(tags and headers). This module decides what each number means for the reader.

Two rules shape every finding:

* No composite score. A single number hides which check failed and invites
  comparing sites on a scale nobody can audit. The row carries counts of issues
  and warnings, and each finding carries the evidence it was drawn from.
* Severity follows what is objectively true of the page, not taste. "issue" is
  kept for things a crawler cannot read or a search engine will not index.
  Lengths and counts with no official limit are reported as numbers, not judged.

Messages are written here, in English, from the measured values. The Chinese
prose in the raw audit (`reason`, `note`) is never copied into a message.
"""

from __future__ import annotations

SEVERITIES = ("issue", "warning", "info", "not_measured", "pass")

# Share of the rendered page's sentences that are already in the served HTML.
RENDER_ISSUE_BELOW = 0.5
RENDER_WARNING_BELOW = 0.9

PAGE_CHECKS = [
    "http.status",
    "indexing.robots_meta",
    "indexing.canonical",
    "onpage.title",
    "onpage.meta_description",
    "onpage.h1",
    "onpage.lang",
    "onpage.hreflang",
    "onpage.viewport",
    "onpage.open_graph",
    "onpage.images_alt",
    "content.static_main",
    "content.render_gap",
    "structured_data.jsonld",
    "structured_data.faq_visible",
    "robots.declared",
]
SITE_CHECKS = ["site.robots_txt", "site.ai_crawlers_live", "site.sitemap"]

_ONPAGE_CHECKS = [c for c in PAGE_CHECKS if c.startswith(("indexing.", "onpage."))]
_OPEN_GRAPH_CORE = ("og:title", "og:description", "og:image")
_BLOCKED_CODES = ("http_block", "challenge_page", "differential_status",
                  "differential_size", "network_error")
_NOT_TESTED_CODES = ("declared_disallowed", "skipped")

ROW_KEYS = (
    "url", "finalUrl", "httpStatus", "redirectCount", "isSiteEntry", "error",
    "issueCount", "warningCount", "indexable",
    "title", "titleLength", "metaDescription", "metaDescriptionLength",
    "canonical", "canonicalStatus", "h1", "h1Count", "htmlLang", "hreflangCount",
    "mainContentChars", "staticContentState", "likelyJsShell", "sentenceCoverage",
    "jsonLdTypes", "jsonLdErrors",
    "aiBotsDisallowedByRobots", "aiBotsBlocked", "aiBotsIntermittent", "sitemapUrl",
    "findings", "rawAuditKey", "auditedAt",
)


def _finding(check: str, severity: str, message: str, **evidence) -> dict:
    return {"check": check, "severity": severity, "message": message, "evidence": evidence}


def _count(n: int, singular: str, plural: str | None = None) -> str:
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


def _names(items, cap: int = 8) -> str:
    items = list(items)
    if len(items) <= cap:
        return ", ".join(items)
    return ", ".join(items[:cap]) + f" and {len(items) - cap} more"


# --------------------------------------------------------------------------
# Tags and headers (from onpage.py)
# --------------------------------------------------------------------------

def _http(facts: dict | None, raw: dict) -> dict:
    if facts is None:
        status = raw.get("target", {}).get("final_status")
        if status == 200:
            return _finding("http.status", "pass", "The page returned HTTP 200.", status=status)
        return _finding("http.status", "issue",
                        f"The page did not return HTTP 200 (got {status or 'no response'}).",
                        status=status)
    status, hops = facts["status"], facts["redirect_count"]
    evidence = {"status": status, "final_url": facts["final_url"],
                "redirect_chain": facts["redirect_chain"]}
    if status != 200:
        return _finding("http.status", "issue",
                        f"The page returned HTTP {status}, not 200.", **evidence)
    if hops >= 2:
        return _finding("http.status", "warning",
                        f"The URL goes through {hops} redirects before the page is served. "
                        "Every extra hop costs crawlers a request; link straight to the "
                        "final URL.", **evidence)
    if hops == 1:
        return _finding("http.status", "info",
                        "The URL redirects once before the page is served. The other checks "
                        "describe the final URL.", **evidence)
    return _finding("http.status", "pass",
                    "The page returned HTTP 200 with no redirects.", **evidence)


def _robots_meta(f: dict) -> dict:
    evidence = {"robots_meta": f["robots_meta"], "x_robots_tag": f["x_robots_tag"],
                "noindex_sources": f["noindex_sources"]}
    if f["noindex"]:
        where = _names(f["noindex_sources"]) or "robots directives"
        return _finding("indexing.robots_meta", "issue",
                        f"The page carries a noindex directive ({where}). Search engines "
                        "will keep it out of their index.", **evidence)
    if f["nofollow"]:
        return _finding("indexing.robots_meta", "info",
                        "The page can be indexed, but a nofollow directive tells search "
                        "engines not to follow its links.", **evidence)
    return _finding("indexing.robots_meta", "pass",
                    "No noindex directive in the robots meta tag or the X-Robots-Tag header.",
                    **evidence)


def _canonical(f: dict) -> dict:
    status = f["canonical_status"]
    evidence = {"canonical_status": status, "canonicals": f["canonicals"],
                "final_url": f["final_url"]}
    if status == "self":
        return _finding("indexing.canonical", "pass",
                        "The canonical URL points to this page.", **evidence)
    if status == "other":
        return _finding("indexing.canonical", "issue",
                        "The canonical URL points to a different page. Search engines are "
                        "being told to index that page instead of this one.", **evidence)
    if status == "conflicting":
        return _finding("indexing.canonical", "issue",
                        f"The page declares {len(set(f['canonicals']))} different canonical "
                        "URLs. Search engines may ignore all of them.", **evidence)
    return _finding("indexing.canonical", "warning",
                    "The page has no canonical URL. Without one, duplicate versions of the "
                    "page can compete with each other.", **evidence)


def _title(f: dict) -> dict:
    evidence = {"title": f["title"], "title_length": f["title_length"],
                "title_count": f["title_count"]}
    if f["title"] is None:
        text = ("The page has no <title> element." if f["title_count"] == 0
                else "The page's <title> element is empty.")
        return _finding("onpage.title", "issue", text, **evidence)
    if f["title_count"] > 1:
        return _finding("onpage.title", "warning",
                        f"The page has {f['title_count']} <title> elements. Browsers and "
                        f"search engines use the first one ({f['title_length']} characters).",
                        **evidence)
    return _finding("onpage.title", "pass",
                    f"One <title> element, {_count(f['title_length'], 'character')}.",
                    **evidence)


def _meta_description(f: dict) -> dict:
    evidence = {"meta_description": f["meta_description"],
                "meta_description_length": f["meta_description_length"],
                "meta_description_count": f["meta_description_count"]}
    if f["meta_description"] is None:
        text = ("The page has no meta description." if f["meta_description_count"] == 0
                else "The page's meta description is empty.")
        return _finding("onpage.meta_description", "warning",
                        text + " Search engines will write their own snippet from the page "
                        "text.", **evidence)
    if f["meta_description_count"] > 1:
        return _finding("onpage.meta_description", "warning",
                        f"The page has {f['meta_description_count']} meta descriptions. "
                        "Keep one so the snippet is predictable.", **evidence)
    return _finding("onpage.meta_description", "pass",
                    "One meta description, "
                    f"{_count(f['meta_description_length'], 'character')}.", **evidence)


def _h1(f: dict) -> dict:
    evidence = {"h1": f["h1"][:5], "h1_count": f["h1_count"]}
    if f["h1_count"] == 0:
        return _finding("onpage.h1", "warning", "The page has no <h1> heading.", **evidence)
    if f["h1_count"] > 1:
        return _finding("onpage.h1", "warning",
                        f"The page has {f['h1_count']} <h1> headings. A single main heading "
                        "makes the topic of the page unambiguous.", **evidence)
    if not f["h1"][0]:
        return _finding("onpage.h1", "warning",
                        "The page's <h1> heading has no text.", **evidence)
    return _finding("onpage.h1", "pass", "One <h1> heading.", **evidence)


def _lang(f: dict) -> dict:
    if not f["html_lang"]:
        return _finding("onpage.lang", "warning",
                        "The <html> element has no lang attribute, so the page does not "
                        "declare its language.", html_lang=None)
    return _finding("onpage.lang", "pass",
                    f'The page declares its language as "{f["html_lang"]}".',
                    html_lang=f["html_lang"])


def _hreflang(f: dict) -> dict:
    total = len(f["hreflang"])
    evidence = {"hreflang": f["hreflang"][:50], "hreflang_count": total,
                "has_x_default": f["hreflang_has_x_default"],
                "self_reference": f["hreflang_self_reference"]}
    if total == 0:
        return _finding("onpage.hreflang", "info",
                        "No hreflang annotations. They only matter when the page has other "
                        "language or regional versions.", **evidence)
    if not f["hreflang_self_reference"]:
        return _finding("onpage.hreflang", "warning",
                        f"The page lists {_count(total, 'hreflang alternate')} but not "
                        "itself. Each version should list every version, its own URL "
                        "included.", **evidence)
    tail = "" if f["hreflang_has_x_default"] else " There is no x-default entry."
    return _finding("onpage.hreflang", "pass",
                    f"{_count(total, 'hreflang alternate')}, this page included.{tail}",
                    **evidence)


def _viewport(f: dict) -> dict:
    if not f["viewport"]:
        return _finding("onpage.viewport", "warning",
                        "The page has no viewport meta tag, so it is not set up for mobile "
                        "screens.", viewport=False)
    return _finding("onpage.viewport", "pass", "The page has a viewport meta tag.",
                    viewport=True)


def _open_graph(f: dict) -> dict:
    present = list(f["open_graph"])
    missing = [k for k in _OPEN_GRAPH_CORE if k not in f["open_graph"]]
    if not present:
        text = ("No Open Graph tags. Links to this page shared in chat and social apps "
                "get no preview title or image.")
    else:
        text = f"Open Graph tags present: {_names(present)}."
        if missing:
            text += f" Not present: {_names(missing)}."
    return _finding("onpage.open_graph", "info", text, open_graph=f["open_graph"],
                    missing=missing)


def _images_alt(f: dict) -> dict:
    total, missing = f["images"], f["images_missing_alt"]
    if total == 0:
        text = "The page has no <img> elements."
    else:
        text = f"{missing} of {_count(total, 'image')} have no alt attribute."
    return _finding("onpage.images_alt", "info", text, images=total,
                    images_missing_alt=missing)


_ONPAGE_BUILDERS = (_robots_meta, _canonical, _title, _meta_description, _h1, _lang,
                    _hreflang, _viewport, _open_graph, _images_alt)


# --------------------------------------------------------------------------
# Content and structured data (from audit.py)
# --------------------------------------------------------------------------

def _static_main(raw: dict) -> dict:
    sc = raw["static_content"]
    chars, state = sc["main_chars"], sc["state"]
    likely = bool(sc.get("likely_js_shell"))
    signals = sc.get("js_app_signals") or []
    evidence = {"main_chars": chars, "state": state, "likely_js_shell": likely,
                "js_app_signals": signals, "script_count": sc.get("script_count"),
                "thresholds": sc.get("thresholds")}
    if state == "ok":
        return _finding("content.static_main", "pass",
                        f"The HTML served to crawlers contains {chars} characters of main "
                        "content.", **evidence)
    if likely:
        signs = f" ({_names(signals)})" if signals else ""
        if state == "empty":
            text = (f"The HTML served to crawlers contains only {_count(chars, 'character')} "
                    f"of main content, and the page shows signs that its content is drawn "
                    f"by JavaScript{signs}. Most AI crawlers do not run JavaScript, so they read "
                    "next to nothing here. Server-side rendering or pre-rendering fixes "
                    "this.")
        else:
            text = (f"The HTML served to crawlers contains only {chars} characters of main "
                    f"content, and the page shows signs that more is added by "
                    f"JavaScript{signs}. Most AI crawlers do not run JavaScript, so they may "
                    "miss that part. Server-side rendering or pre-rendering puts it in "
                    "the HTML.")
        return _finding("content.static_main", "issue", text, **evidence)
    if not sc.get("script_count"):
        text = (f"The page has only {_count(chars, 'character')} of main content and runs "
                "no JavaScript, so crawlers read everything there is. The page is short, "
                "not broken: it needs more content before it is worth citing.")
    else:
        text = (f"The page has only {_count(chars, 'character')} of main content. Nothing "
                "in the HTML shows that JavaScript adds more; the rendered comparison "
                "settles that when it runs.")
    return _finding("content.static_main", "warning", text, **evidence)


def _render_gap(raw: dict, requested: bool) -> dict:
    rg = raw["render_gap"]
    if not requested:
        return _finding("content.render_gap", "not_measured",
                        "The rendered comparison was turned off for this run.")
    if not rg.get("measured"):
        return _finding("content.render_gap", "not_measured",
                        "The rendered comparison could not be completed, so content that "
                        "only appears after JavaScript runs was not measured.",
                        reason=rg.get("reason"))
    coverage = rg.get("sentence_coverage")
    if coverage is None:
        return _finding("content.render_gap", "info",
                        "The rendered page has no full sentences to compare with the HTML.",
                        **rg)
    missing = rg.get("sentences_missing_from_static", 0)
    total = rg.get("rendered_sentence_count", 0)
    pct = round(coverage * 100)
    if coverage >= RENDER_WARNING_BELOW:
        return _finding("content.render_gap", "pass",
                        f"{pct}% of the sentences on the rendered page are already in the "
                        "HTML that crawlers receive.", **rg)
    head = (f"{missing} of {_count(total, 'sentence')} on the rendered page are not in the "
            f"HTML that crawlers receive ({pct}% coverage). Most AI crawlers do not run "
            "JavaScript, so ")
    if coverage < RENDER_ISSUE_BELOW:
        return _finding("content.render_gap", "issue",
                        head + "most of this page is invisible to them.", **rg)
    return _finding("content.render_gap", "warning",
                    head + "they miss those sentences.", **rg)


def _jsonld(raw: dict) -> dict:
    sd = raw["structured_data"]
    errors = sd.get("parse_errors") or []
    evidence = {"entity_count": sd.get("entity_count", 0), "types": sd.get("types") or [],
                "has_organization": sd.get("has_organization"),
                "organization_has_id": sd.get("organization_has_id"),
                "same_as_count": sd.get("same_as_count"), "parse_errors": errors[:10]}
    if errors:
        verb = "has" if len(errors) == 1 else "have"
        return _finding("structured_data.jsonld", "issue",
                        f"{_count(len(errors), 'JSON-LD block')} {verb} a syntax error. A "
                        "block that does not parse is ignored entirely.", **evidence)
    if not evidence["entity_count"]:
        return _finding("structured_data.jsonld", "info",
                        "No JSON-LD structured data on the page.", **evidence)
    kinds = f": {_names(evidence['types'], 12)}" if evidence["types"] else ""
    return _finding("structured_data.jsonld", "pass",
                    f"{_count(evidence['entity_count'], 'JSON-LD entity', 'JSON-LD entities')} "
                    f"found{kinds}.", **evidence)


def _faq_visible(raw: dict) -> dict:
    sd = raw["structured_data"]
    mismatched = sd.get("faq_answers_not_in_visible_text") or []
    evidence = {"has_faqpage": bool(sd.get("has_faqpage")), "not_in_visible_text": mismatched[:10],
                "not_in_visible_text_count": len(mismatched)}
    if mismatched:
        verb = "does" if len(mismatched) == 1 else "do"
        return _finding("structured_data.faq_visible", "warning",
                        f"{_count(len(mismatched), 'FAQ answer')} in the FAQPage markup "
                        f"{verb} not appear in the visible page text. Markup that does not "
                        "match the page tends to be ignored.", **evidence)
    if sd.get("has_faqpage"):
        return _finding("structured_data.faq_visible", "pass",
                        "Every FAQ answer in the FAQPage markup also appears in the visible "
                        "page text.", **evidence)
    return _finding("structured_data.faq_visible", "info",
                    "No FAQPage markup, so there is nothing to compare.", **evidence)


# --------------------------------------------------------------------------
# AI crawlers (from audit.py)
# --------------------------------------------------------------------------

def _reach(bot: dict) -> str:
    """How much a block on this crawler costs the site: major, minor or training."""
    if bot.get("purpose") != "retrieval":
        return "training"
    return "major" if bot.get("impact") in ("high", "medium") else "minor"


def _bot_entry(bot: dict, **extra) -> dict:
    entry = {"ua": bot["ua"], "vendor": bot.get("vendor"), "purpose": bot.get("purpose"),
             "impact": bot.get("impact")}
    entry.update(extra)
    return entry


def _declared(raw: dict) -> tuple[dict, list[str]]:
    bots = raw.get("bots") or []
    disallowed = [b for b in bots if b.get("declared_allowed") is False]
    unknown = [b for b in bots if b.get("declared_allowed") is None]
    names = [b["ua"] for b in disallowed]
    evidence = {
        "checked": len(bots), "bot_list_reviewed": raw.get("bot_list_reviewed"),
        "disallowed": [_bot_entry(b, **{k: v for k, v in (
            ("declared_via", b.get("declared_via")),
            ("may_ignore_robots_txt", b.get("robots_txt") == "may_ignore" or None)) if v})
            for b in disallowed],
        "could_not_evaluate": [b["ua"] for b in unknown],
    }
    if not raw.get("robots_txt_present"):
        status = (raw.get("robots_txt") or {}).get("status")
        if status is None or status == 429 or status >= 500:
            # Not the same as "no rules": the rules exist or not, and nobody could read them.
            what = "could not be fetched" if status is None else f"returned HTTP {status}"
            return _finding("robots.declared", "not_measured",
                            f"robots.txt {what}, so the rules it declares for AI crawlers "
                            "could not be read.", **evidence), names
        return _finding("robots.declared", "pass",
                        "No robots.txt rules apply, so no AI crawler is disallowed from "
                        "this URL.", **evidence), names

    by_reach = {key: [b["ua"] for b in disallowed if _reach(b) == key]
                for key in ("major", "minor", "training")}
    parts: list[str] = []
    if by_reach["major"]:
        parts.append("robots.txt disallows this URL for these answer-engine crawlers: "
                     f"{_names(by_reach['major'])}. A page they cannot fetch cannot be "
                     "cited in their answers.")
    if by_reach["minor"]:
        lead = "Also disallowed, with less reach" if parts else (
            "robots.txt disallows this URL for these lower-reach answer-engine crawlers")
        parts.append(f"{lead}: {_names(by_reach['minor'])}.")
    if by_reach["training"]:
        parts.append(f"Disallowed training crawlers: {_names(by_reach['training'])}. "
                     "Blocking those is usually a deliberate choice and does not affect "
                     "citations.")
    ignoring = [b["ua"] for b in disallowed if b.get("robots_txt") == "may_ignore"]
    if ignoring:
        parts.append("Their vendors say these act on a user's request and may not follow "
                     f"robots.txt: {_names(ignoring)}.")
    if unknown:
        parts.append(f"The rules could not be evaluated for: {_names(b['ua'] for b in unknown)}.")

    if by_reach["major"]:
        severity = "issue"
    elif by_reach["minor"] or unknown:
        severity = "warning"
    elif by_reach["training"]:
        severity = "info"
    else:
        severity = "pass"
        parts.append("robots.txt does not disallow this URL for any of the "
                     f"{_count(len(bots), 'AI crawler')} checked.")
    return _finding("robots.declared", severity, " ".join(parts), **evidence), names


def _site_robots_txt(raw: dict) -> dict:
    rt = raw.get("robots_txt") or {}
    status = rt.get("status")
    evidence = {"url": rt.get("url"), "status": status, "error": rt.get("error")}
    if status == 200:
        return _finding("site.robots_txt", "pass", "robots.txt was fetched and read.",
                        **evidence)
    if status in (404, 410):
        return _finding("site.robots_txt", "info",
                        f"The site has no robots.txt (HTTP {status}). Crawlers treat that "
                        "as permission to fetch everything.", **evidence)
    if status is None:
        return _finding("site.robots_txt", "warning",
                        "robots.txt could not be fetched because the connection failed. "
                        "Crawlers that cannot read it may hold back from the whole site.",
                        **evidence)
    if 400 <= status < 500 and status != 429:
        return _finding("site.robots_txt", "warning",
                        f"robots.txt returned HTTP {status}. Most crawlers treat that like "
                        "a missing file, but the rules you meant to publish are not being "
                        "read.", **evidence)
    return _finding("site.robots_txt", "warning",
                    f"robots.txt returned HTTP {status}. Crawlers may treat an error on "
                    "robots.txt as a block on the whole site.", **evidence)


def _block_reason(bot: dict, browser_bytes) -> str:
    live = bot["live"]
    code = live.get("reason_code")
    if code == "http_block":
        return f"HTTP {live.get('status')}"
    if code == "challenge_page":
        return "bot-challenge page"
    if code == "differential_status":
        return f"HTTP {live.get('status')} where a browser gets 200"
    if code == "differential_size":
        return f"{live.get('bytes')} bytes where a browser gets {browser_bytes}"
    if code == "network_error":
        return "connection failed"
    return "blocked"


def _live(raw: dict, requested: bool) -> tuple[dict, list[str] | None, list[str] | None]:
    """The live-probe finding, plus the blocked and intermittent crawler names."""
    check = "site.ai_crawlers_live"
    if not requested:
        return _finding(check, "not_measured",
                        "Live AI-crawler requests were turned off for this run."), None, None

    groups: dict[str, list[dict]] = {k: [] for k in (
        "blocked", "intermittent", "undetermined", "allowed", "not_tested")}
    for bot in raw.get("bots") or []:
        live = bot.get("live") or {}
        code = live.get("reason_code")
        if code in _NOT_TESTED_CODES or (code is None and live.get("status") is None):
            groups["not_tested"].append(bot)
        elif code == "intermittent":
            groups["intermittent"].append(bot)
        elif code == "server_error":
            groups["undetermined"].append(bot)
        elif code in _BLOCKED_CODES or live.get("blocked") is True:
            groups["blocked"].append(bot)
        else:
            groups["allowed"].append(bot)

    tested = sum(len(groups[k]) for k in ("blocked", "intermittent", "undetermined", "allowed"))
    samples = raw.get("probe_confirmations") or 1
    browser_bytes = raw.get("target", {}).get("html_bytes")

    def detail(bot: dict) -> dict:
        live = bot["live"]
        return _bot_entry(bot, result=live.get("reason_code"), status=live.get("status"),
                          bytes=live.get("bytes"), blocked_samples=live.get("blocked_samples"),
                          samples=live.get("samples"))

    evidence = {
        "samples_per_bot": samples,
        "blocked": [detail(b) for b in groups["blocked"]],
        "intermittent": [detail(b) for b in groups["intermittent"]],
        "undetermined": [detail(b) for b in groups["undetermined"]],
        "allowed": [b["ua"] for b in groups["allowed"]],
        "not_tested": [b["ua"] for b in groups["not_tested"]],
    }
    if tested == 0:
        why = ("robots.txt already disallows every crawler on the list"
               if groups["not_tested"] and all(
                   (b.get("live") or {}).get("reason_code") == "declared_disallowed"
                   for b in groups["not_tested"])
               else "no crawler was requested")
        return _finding(check, "not_measured",
                        f"No live AI-crawler requests were made for this page: {why}.",
                        **evidence), None, None

    parts = [f"The page was requested as {_count(tested, 'AI crawler user agent')}, "
             f"{_count(samples, 'time')} each."]
    if groups["blocked"]:
        parts.append("Blocked: " + _names(
            f"{b['ua']} ({_block_reason(b, browser_bytes)})" for b in groups["blocked"]) + ".")
    if groups["intermittent"]:
        parts.append("Blocked some of the time: " + _names(
            f"{b['ua']} ({b['live'].get('blocked_samples')} of {b['live'].get('samples')} "
            "requests)" for b in groups["intermittent"]) + ".")
    if groups["undetermined"]:
        parts.append("No verdict, because the server returned an error: "
                     + _names(b["ua"] for b in groups["undetermined"]) + ".")
    trouble = groups["blocked"] or groups["intermittent"] or groups["undetermined"]
    if not trouble:
        parts.append("All of them were served the page.")
    elif groups["allowed"]:
        parts.append(f"The other {len(groups['allowed'])} were served the page.")

    reach_blocked = {_reach(b) for b in groups["blocked"]}
    reach_flaky = {_reach(b) for b in groups["intermittent"]}
    if "major" in reach_blocked:
        severity = "issue"
        parts.append("Blocks like these usually come from a CDN or firewall rule and do "
                     "not show up in robots.txt.")
    elif "minor" in reach_blocked or reach_flaky & {"major", "minor"}:
        severity = "warning"
    elif trouble:
        severity = "info"
    else:
        severity = "pass"
    if severity != "issue" and reach_blocked == {"training"}:
        parts.append("Only training crawlers are blocked, which is usually a deliberate "
                     "choice.")
    if groups["intermittent"]:
        parts.append("An on-and-off block is typical of a CDN scoring bot traffic, not of "
                     "a site policy.")
    if groups["not_tested"]:
        parts.append(f"Not requested, because robots.txt disallows them or the check was "
                     f"skipped: {_names(b['ua'] for b in groups['not_tested'])}.")
    return (_finding(check, severity, " ".join(parts), **evidence),
            [b["ua"] for b in groups["blocked"]],
            [b["ua"] for b in groups["intermittent"]])


def _site_sitemap(info: dict | None) -> dict:
    if info is None:
        return _finding("site.sitemap", "not_measured",
                        "The sitemap was not looked up for this page.")
    evidence = {k: info.get(k) for k in ("sitemap_url", "source", "status", "url_count")}
    if not info.get("sitemap_url"):
        if info.get("source") == "robots.txt":
            text = ("robots.txt lists a sitemap, but it could not be read as one. Crawlers "
                    "that rely on it will not find the pages it is meant to list.")
        else:
            text = ("No sitemap was found: robots.txt does not list one and there is none "
                    "at /sitemap.xml. A sitemap helps crawlers find every page.")
        return _finding("site.sitemap", "warning", text, **evidence)
    where = " (listed in robots.txt)" if info.get("source") == "robots.txt" else ""
    count = info.get("url_count") or 0
    tail = (f"{_count(count, 'URL')} on this host {'was' if count == 1 else 'were'} read "
            "from it." if count else "Its URLs were not read for this run.")
    return _finding("site.sitemap", "pass", f"A sitemap was found{where}. {tail}", **evidence)


# --------------------------------------------------------------------------
# Rows
# --------------------------------------------------------------------------

def page_findings(raw: dict, facts: dict | None, *, render_requested: bool) -> list[dict]:
    out = [_http(facts, raw)]
    if facts is None:
        out += [_finding(check, "not_measured",
                         "The page's HTML could not be read, so this was not checked.")
                for check in _ONPAGE_CHECKS]
    else:
        out += [build(facts) for build in _ONPAGE_BUILDERS]
    out += [_static_main(raw), _render_gap(raw, render_requested), _jsonld(raw),
            _faq_visible(raw), _declared(raw)[0]]
    return out


def site_findings(raw: dict, sitemap_info: dict | None, *,
                  ai_check_requested: bool) -> list[dict]:
    return [_site_robots_txt(raw), _live(raw, ai_check_requested)[0],
            _site_sitemap(sitemap_info)]


def _blank_row(url: str) -> dict:
    row = dict.fromkeys(ROW_KEYS)
    row.update(url=url, isSiteEntry=False, findings=[])
    return row


def error_row(url: str, message: str, *, http_status: int | None = None,
              final_url: str | None = None) -> dict:
    """A row for a page that could not be audited. It is reported but never charged."""
    row = _blank_row(url)
    row.update(error=message, httpStatus=http_status, finalUrl=final_url)
    return row


def build_row(url: str, raw: dict, facts: dict | None, sitemap_info: dict | None, *,
              is_site_entry: bool, render_requested: bool, ai_check_requested: bool) -> dict:
    """One dataset row: flat columns for spreadsheets plus the full list of findings.

    Site-level findings (robots.txt, the live crawler requests, the sitemap) are
    measured once per site, so they are attached to the site's first row only.
    """
    findings = page_findings(raw, facts, render_requested=render_requested)
    blocked = intermittent = None
    if is_site_entry:
        findings += site_findings(raw, sitemap_info, ai_check_requested=ai_check_requested)
        _, blocked, intermittent = _live(raw, ai_check_requested)
    findings.sort(key=lambda f: SEVERITIES.index(f["severity"]))   # stable: keeps check order

    target = raw.get("target", {})
    sc, sd, rg = raw["static_content"], raw["structured_data"], raw["render_gap"]
    row = _blank_row(url)
    row.update(
        finalUrl=facts["final_url"] if facts else target.get("url"),
        httpStatus=facts["status"] if facts else target.get("final_status"),
        redirectCount=facts["redirect_count"] if facts else None,
        isSiteEntry=is_site_entry,
        issueCount=sum(f["severity"] == "issue" for f in findings),
        warningCount=sum(f["severity"] == "warning" for f in findings),
        mainContentChars=sc.get("main_chars"),
        staticContentState=sc.get("state"),
        likelyJsShell=bool(sc.get("likely_js_shell")),
        sentenceCoverage=(rg.get("sentence_coverage")
                          if render_requested and rg.get("measured") else None),
        jsonLdTypes=sd.get("types") or [],
        jsonLdErrors=len(sd.get("parse_errors") or []),
        aiBotsDisallowedByRobots=_declared(raw)[1],
        aiBotsBlocked=blocked,
        aiBotsIntermittent=intermittent,
        sitemapUrl=(sitemap_info or {}).get("sitemap_url") if is_site_entry else None,
        findings=findings,
        auditedAt=raw.get("audited_at"),
    )
    if facts:
        row.update(
            indexable=facts["status"] == 200 and not facts["noindex"],
            title=facts["title"], titleLength=facts["title_length"],
            metaDescription=facts["meta_description"],
            metaDescriptionLength=facts["meta_description_length"],
            canonical=facts["canonical"], canonicalStatus=facts["canonical_status"],
            h1=facts["h1"][0] if facts["h1"] else None, h1Count=facts["h1_count"],
            htmlLang=facts["html_lang"], hreflangCount=len(facts["hreflang"]),
        )
    return row
