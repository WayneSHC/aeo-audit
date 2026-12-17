"""Apify entry point. The only file here that uses the Apify SDK.

Everything it does is in `actor_run.run`; this file connects that to the real
`Actor` and to the audit workflow in `runner.py`.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apify import Actor  # noqa: E402

import actor_run  # noqa: E402
import runner  # noqa: E402


async def main() -> None:
    async with Actor:
        at_home = Actor.is_at_home()
        hosts = actor_run.allow_hosts_from_env(os.environ, at_home=at_home)
        await actor_run.run(Actor, await Actor.get_input() or {},
                            audit_site=runner.audit_site, allow_hosts=hosts, at_home=at_home)


if __name__ == "__main__":
    asyncio.run(main())
