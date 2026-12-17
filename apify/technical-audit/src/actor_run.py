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
- The site check is charged after its row is written, never before.
- Progress is saved after every row. A run that the platform restarts carries on
  from there; it does not audit or charge for a page twice.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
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
# Where progress is kept in the run's key-value store, and the shape it has.
STATE_KEY = "AUDIT-STATE"
STATE_VERSION = 1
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


def json_safe(value):
    """A copy of `value` in which every string can be written as UTF-8.

    A page can carry half of a surrogate pair: JSON-LD may spell one as an escape
    and still be valid JSON. Storage rejects such a string, and one page would
    then fail the whole run.
    """
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {json_safe(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    return value


def _input_digest(cfg: Mapping) -> str:
    """Identifies the job, so progress saved for one input is never applied to another."""
    job = {key: cfg[key] for key in sorted(cfg) if key != "allow_hosts"}
    return hashlib.sha256(json.dumps(job, sort_keys=True).encode("utf-8")).hexdigest()


class _Progress:
    """Where a run has got to.

    Apify restarts a run's container with the same input and the same storage when
    it moves the run to another server, and when a user resurrects a run. Without
    a record of what is done, the restarted process would audit, and charge for,
    the same pages again.
    """

    def __init__(self, digest: str) -> None:
        self.digest = digest
        self.site = 0                       # index of the start URL being worked on
        self.done = 0                       # rows that start URL has already produced
        self.audited = 0
        self.failed = 0
        self.seen: set[str] = set()         # see runner.audit_site
        self.sites: dict[str, str] = {}

    def restore(self, saved) -> None:
        """Take over a saved record, if it is one and it belongs to this input."""
        if not isinstance(saved, dict) or saved.get("version") != STATE_VERSION:
            return
        if saved.get("input") != self.digest:
            return
        try:
            numbers = [int(saved[key]) for key in ("site", "done", "audited", "failed")]
            seen = {str(url) for url in saved["seen"]}
            sites = {str(origin): str(first) for origin, first in saved["sites"].items()}
        except (KeyError, TypeError, ValueError, AttributeError):
            return
        self.site, self.done, self.audited, self.failed = numbers
        self.seen, self.sites = seen, sites

    def snapshot(self) -> dict:
        return {"version": STATE_VERSION, "input": self.digest, "site": self.site,
                "done": self.done, "audited": self.audited, "failed": self.failed,
                "seen": sorted(self.seen), "sites": dict(self.sites)}


async def _push_free(actor, row: dict) -> None:
    """Write a row nobody is charged for. Failing to write it must not stop the run."""
    try:
        await actor.push_data(row)
    except Exception:  # noqa: BLE001
        traceback.print_exc(file=sys.stderr)


async def run(actor, raw_input, *, audit_site: Callable, allow_hosts: Iterable[str] = frozenset(),
              at_home: bool = False) -> dict | None:
    """Audit every URL in `raw_input`. Returns the run's totals, or None if it was refused.

    `actor` is the Apify `Actor` or anything with the same seven methods.
    `audit_site` is `runner.audit_site`; it is passed in so that this module stays
    importable without the HTTP libraries. `at_home` says the run is on the Apify
    platform, where a pricing mistake costs real money.
    """
    allow_hosts = frozenset(allow_hosts)
    try:
        cfg = actor_input.normalise_input(raw_input, allow_private=bool(allow_hosts))
    except ValueError as exc:
        await actor.fail(status_message=f"Invalid input: {exc}")
        return None

    manager = actor.get_charging_manager()
    info = manager.get_pricing_info()
    if at_home and info.is_pay_per_event and PAGE_EVENT not in info.per_event_prices:
        # An event the platform does not know is not charged. Every audit would be
        # done for nothing, and nothing in the run would show it.
        await actor.fail(status_message=(
            f'Configuration error: this Actor charges per event, but the "{PAGE_EVENT}" '
            "event has no price. Nothing was audited."))
        return None

    progress = _Progress(_input_digest(cfg))
    progress.restore(await actor.get_value(STATE_KEY))
    cfg["allow_hosts"] = allow_hosts

    async def save() -> None:
        try:
            await actor.set_value(STATE_KEY, progress.snapshot())
        except Exception:  # noqa: BLE001  the audit itself is still good
            traceback.print_exc(file=sys.stderr)

    stopped = False
    total = len(cfg["urls"])

    for index, url in enumerate(cfg["urls"]):
        if index < progress.site:
            continue                        # finished before this process started
        if not affords(manager, PAGE_COST):
            stopped = True
            break
        await actor.set_status_message(f"Auditing site {index + 1} of {total}: {url}")
        pages = audit_site(url, cfg,
                           can_probe=lambda: affords(manager, [*PAGE_COST, SITE_EVENT]),
                           seen=progress.seen, sites=progress.sites, done=progress.done)
        try:
            while True:
                try:
                    # The audit blocks for seconds to minutes; keep the event loop free.
                    item = await asyncio.to_thread(next, pages, None)
                except Exception as exc:  # noqa: BLE001  one site must not sink the batch
                    traceback.print_exc(file=sys.stderr)
                    await _push_free(actor, findings.error_row(
                        url, f"An unexpected error stopped the audit of this site "
                             f"({type(exc).__name__})."))
                    progress.failed += 1
                    break
                if item is None:
                    break
                row, raw = json_safe(item[0]), json_safe(item[1])
                if raw is None:
                    await _push_free(actor, row)
                    progress.failed += 1
                else:
                    key = f"raw-{progress.audited:04d}"
                    try:
                        await actor.set_value(key, raw)
                        row["rawAuditKey"] = key
                        result = await actor.push_data(row, charged_event_name=PAGE_EVENT)
                    except Exception as exc:  # noqa: BLE001  one result must not sink the batch
                        traceback.print_exc(file=sys.stderr)
                        await _push_free(actor, findings.error_row(
                            row.get("url") or url,
                            f"The result for this page could not be saved "
                            f"({type(exc).__name__})."))
                        progress.failed += 1
                    else:
                        if result.event_charge_limit_reached and not result.charged_count:
                            stopped = True      # the platform would not take it
                            break
                        progress.audited += 1
                        if row.get("isSiteEntry") and probe_ran(raw):
                            # Only once the row is in: nobody pays for a check whose
                            # result they did not get.
                            try:
                                await actor.charge(SITE_EVENT)
                            except Exception:  # noqa: BLE001  the row is delivered either way
                                traceback.print_exc(file=sys.stderr)
                progress.done += 1
                await save()
                if not affords(manager, PAGE_COST):
                    stopped = True
                    break
        finally:
            await asyncio.to_thread(pages.close)
        if stopped:
            break
        progress.site, progress.done = index + 1, 0
        await save()

    message = f"Audited {_plural(progress.audited, 'page')}"
    if progress.failed:
        message += (f"; {_plural(progress.failed, 'page')} could not be audited "
                    "(see the error column)")
    if stopped:
        message += (". The run's spending limit was reached, so any pages beyond it "
                    "were not audited")
    await actor.set_status_message(message + ".")
    return {"audited": progress.audited, "failed": progress.failed, "stopped_at_limit": stopped}
