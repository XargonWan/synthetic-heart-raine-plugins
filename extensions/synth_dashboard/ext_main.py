"""Dashboard extension: an overview of what is installed and what it measures.

The page does not read the Core. It asks this process (``GET ./api/overview``), and this
process asks the Core only through the gateway: ``extensions.list`` for what is installed
and ``stats.snapshot`` for what the Core and each extension recorded. A card per
extension appears and disappears with the installation; what it shows is whatever that
extension publishes with ``ctx.stats``.

The page began as the WebUI's Control Deck, a panel of knobs for every setting. Editing
settings is the WebUI's Settings tab; it needs the Core's HTTP API, which an extension
does not use, so it did not come along.
"""

from __future__ import annotations

from typing import Any

from synth_sdk.runtime import Context, WebRequest, WebResponse

#: Periods the page offers, in days.
PERIODS = (1, 3, 7)
DEFAULT_DAYS = 1
#: Series names the Core records for everything that is not an extension.
EXTENSION_SERIES = "ext."


def _slice(snapshot: dict[str, Any], prefix: str) -> dict[str, Any]:
    """The series of ``snapshot`` that start with ``prefix``, named without it."""
    cut = len(prefix)
    return {
        part: {
            name[cut:]: value
            for name, value in (snapshot.get(part) or {}).items()
            if name.startswith(prefix)
        }
        for part in ("counters", "timings", "gauges")
    }


def _outside_extensions(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        part: {
            name: value
            for name, value in (snapshot.get(part) or {}).items()
            if not name.startswith(EXTENSION_SERIES)
        }
        for part in ("counters", "timings", "gauges")
    }


def _order(row: dict[str, Any]) -> tuple[int, str]:
    # What runs comes first, then what is on but not running, then what is off.
    rank = 0 if row["running"] else 1 if row["enabled"] else 2
    return rank, str(row["name"]).lower()


def build_overview(
    extensions: list[dict[str, Any]], snapshot: dict[str, Any], days: int
) -> dict[str, Any]:
    """What the page draws: the Core's own statistics and a card per extension."""
    cards = []
    for row in sorted(extensions, key=_order):
        cards.append(
            {
                "id": row["id"],
                "name": row["name"],
                "version": row["version"],
                "description": row.get("description", ""),
                "kind": row.get("kind", ""),
                "enabled": row["enabled"],
                "running": row["running"],
                "provides": row["provides"],
                "stats": _slice(snapshot, str(row["stats_prefix"])),
            }
        )
    return {
        "days": days,
        "today": snapshot.get("today"),
        "core": _outside_extensions(snapshot),
        "extensions": cards,
    }


def _days(request: WebRequest) -> int:
    try:
        wanted = int(request.query.get("days", DEFAULT_DAYS))
    except (TypeError, ValueError):
        return DEFAULT_DAYS
    return wanted if wanted in PERIODS else DEFAULT_DAYS


async def main(ctx: Context) -> None:
    async def on_request(request: WebRequest) -> WebResponse:
        if request.method != "GET" or request.path.strip("/") != "overview":
            return WebResponse(status=404, body={"detail": "Not found"})
        days = _days(request)
        extensions = await ctx.extensions.all()
        snapshot = await ctx.stats.snapshot(days=days)
        return WebResponse(
            body=build_overview(extensions, snapshot, days),
            headers={"cache-control": "no-store"},
        )

    ctx.web.on_request(on_request)
    ctx.log.info("serving the Dashboard")
    await ctx.stopping.wait()
