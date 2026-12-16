"""What one Actor run does. Standard library only; the Apify SDK is passed in.

`main.py` hands over the real `Actor`. The tests hand over a stand-in, which is
how the charging rules below are tested without the SDK or an Apify account.

Charging rules:

- `page-audited`: once for every page that was audited and written to the dataset.
- `ai-crawler-check`: once per site, when live AI-crawler requests were actually
  made. They take a few minutes of compute per site, which is why they are
  charged apart from the page.
- A page that could not be audited is written as an error row and not charged.
- No work is started that the run's spending limit no longer covers.
"""

from __future__ import annotations

import asyncio
import sys
import traceback
from typing import Callable, Iterable, Mapping

import actor_input
import findings

PAGE_EVENT = "page-audited"
SITE_EVENT = "ai-crawler-check"
# Apify's own event, charged with every dataset item when the Actor's owner has
# priced it. Unpriced, it costs nothing and drops out of the sums below.
ITEM_EVENT = "apify-default-dataset-item"
PAGE_COST = (PAGE_EVENT, ITEM_EVENT)
ALLOW_HOSTS_ENV = "AEO_ACTOR_ALLOW_HOSTS"
_NOT_PROBED = ("skipped", "declared_disallowed")


def allow_hosts_from_env(environ: Mapping[str, str], *, at_home: bool) -> frozenset[str]:
    """Private hosts that may be requested, for testing against a local server.

    Read from a comma-separated environment variable, and only off the Apify
    platform: on it the variable is ignored whatever it says.
    """
    if at_home:
        return frozenset()
    return frozenset(host.strip().lower()
                     for host in environ.get(ALLOW_HOSTS_ENV, "").split(",") if host.strip())


def affords(manager, events: Iterable[str]) -> bool:
    """Whether one of each of `events` still fits under the run's spending limit."""
    info = manager.get_pricing_info()
    if not info.is_pay_per_event:
        return True
    events = list(events)
    counts = [manager.calculate_max_event_charge_count_within_limit(e) for e in events]
    limited = [(e, n) for e, n in zip(events, counts) if n is not None]   # None: free or no limit
    if not limited:
        return True
    if len(limited) == 1:
        return limited[0][1] >= 1
    prices = [info.per_event_prices.get(e) for e, _ in limited]
    if all(price is not None for price in prices):
        remaining = info.max_total_charge_usd - manager.calculate_total_charged_amount()
        return remaining >= sum(prices)
    # Prices unknown, which is the SDK's local test mode. If each event still fits
    # as many times as there are events, one of each fits too.
    return min(n for _, n in limited) >= len(limited)


def probe_ran(raw: dict) -> bool:
    """Whether live AI-crawler requests were made in this audit."""
    for bot in raw.get("bots") or []:
        live = bot.get("live") or {}
        code = live.get("reason_code")
        if code in _NOT_PROBED:
            continue
        if code is not None or live.get("status") is not None:
            return True
    return False


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


async def run(actor, raw_input, *, audit_site: Callable,
              allow_hosts: Iterable[str] = frozenset()) -> dict | None:
    """Audit every URL in `raw_input`. Returns the run's totals, or None if the input was refused.

    `actor` is the Apify `Actor` or anything with the same six methods.
    `audit_site` is `runner.audit_site`; it is passed in so that this module stays
    importable without the HTTP libraries.
    """
    allow_hosts = frozenset(allow_hosts)
    try:
        cfg = actor_input.normalise_input(raw_input, allow_private=bool(allow_hosts))
    except ValueError as exc:
        await actor.fail(status_message=f"Invalid input: {exc}")
        return None
    cfg["allow_hosts"] = allow_hosts

    manager = actor.get_charging_manager()
    audited = failed = 0
    stopped = False
    total = len(cfg["urls"])

    for index, url in enumerate(cfg["urls"], start=1):
        if not affords(manager, PAGE_COST):
            stopped = True
            break
        await actor.set_status_message(f"Auditing site {index} of {total}: {url}")
        pages = audit_site(url, cfg,
                           can_probe=lambda: affords(manager, [*PAGE_COST, SITE_EVENT]))
        try:
            while True:
                try:
                    # The audit blocks for seconds to minutes; keep the event loop free.
                    item = await asyncio.to_thread(next, pages, None)
                except Exception as exc:  # noqa: BLE001  one site must not sink the batch
                    traceback.print_exc(file=sys.stderr)
                    await actor.push_data(findings.error_row(
                        url, f"An unexpected error stopped the audit of this site "
                             f"({type(exc).__name__})."))
                    failed += 1
                    break
                if item is None:
                    break
                row, raw = item
                if raw is None:
                    await actor.push_data(row)
                    failed += 1
                else:
                    key = f"raw-{audited:04d}"
                    await actor.set_value(key, raw)
                    row["rawAuditKey"] = key
                    if row.get("isSiteEntry") and probe_ran(raw):
                        await actor.charge(SITE_EVENT)
                    result = await actor.push_data(row, charged_event_name=PAGE_EVENT)
                    if result.event_charge_limit_reached and not result.charged_count:
                        stopped = True      # the platform would not take it
                        break
                    audited += 1
                if not affords(manager, PAGE_COST):
                    stopped = True
                    break
        finally:
            await asyncio.to_thread(pages.close)
        if stopped:
            break

    message = f"Audited {_plural(audited, 'page')}"
    if failed:
        message += f"; {_plural(failed, 'page')} could not be audited (see the error column)"
    if stopped:
        message += (". The run's spending limit was reached, so any pages beyond it "
                    "were not audited")
    await actor.set_status_message(message + ".")
    return {"audited": audited, "failed": failed, "stopped_at_limit": stopped}
