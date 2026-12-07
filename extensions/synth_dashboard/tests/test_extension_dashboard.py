"""The Dashboard: a card per installed extension, drawn from what the Core says through the
gateway, and a page that asks nothing but its own extension."""

from __future__ import annotations

import asyncio
import importlib.util
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from core.extensions.manifest import load_manifest
from synth_sdk.runtime import WebRequest

SRC = Path(__file__).resolve().parent.parent


def load_main() -> Any:
    spec = importlib.util.spec_from_file_location("dashboard_ext_main", SRC / "ext_main.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ext = load_main()

ROWS = [
    {
        "id": "official/zen",
        "name": "Zen",
        "version": "0.1.1",
        "description": "an endpoint",
        "kind": "plugin",
        "enabled": False,
        "running": False,
        "provides": ["engine:llm"],
        "stats_prefix": "ext.official.zen.",
    },
    {
        "id": "official/telegram_bot",
        "name": "Telegram Bot",
        "version": "0.1.1",
        "description": "",
        "kind": "plugin",
        "enabled": True,
        "running": True,
        "provides": ["interface:telegram_bot"],
        "stats_prefix": "ext.official.telegram_bot.",
    },
    {
        "id": "official/quiet",
        "name": "Quiet",
        "version": "1.0.0",
        "description": "",
        "kind": "plugin",
        "enabled": True,
        "running": False,
        "provides": [],
        "stats_prefix": "ext.official.quiet.",
    },
]
SNAPSHOT = {
    "today": "2026-11-29",
    "counters": {"ext.official.telegram_bot.sent": 7, "llm.calls": 3},
    "timings": {"ext.official.telegram_bot.send": {"count": 2, "p50": 0.1}},
    "gauges": {"ext.official.telegram_bot.chats": 4.0, "vessel.up": 1.0},
}


def test_there_is_a_card_per_installed_extension_running_ones_first() -> None:
    overview = ext.build_overview(ROWS, SNAPSHOT, 1)
    assert [c["id"] for c in overview["extensions"]] == [
        "official/telegram_bot",  # running
        "official/quiet",  # on, not running
        "official/zen",  # off
    ]
    assert ext.build_overview([], SNAPSHOT, 1)["extensions"] == []


def test_each_card_holds_only_its_own_series_and_the_core_the_rest() -> None:
    overview = ext.build_overview(ROWS, SNAPSHOT, 1)
    bot = overview["extensions"][0]["stats"]
    assert bot["counters"] == {"sent": 7}
    assert bot["gauges"] == {"chats": 4.0}
    assert set(bot["timings"]) == {"send"}
    assert overview["extensions"][1]["stats"] == {
        "counters": {},
        "timings": {},
        "gauges": {},
    }
    assert overview["core"]["counters"] == {"llm.calls": 3}
    assert overview["core"]["gauges"] == {"vessel.up": 1.0}


def test_the_route_answers_overview_with_the_period_asked_and_nothing_else() -> None:
    calls: dict[str, Any] = {}

    class Extensions:
        async def all(self) -> list[dict[str, Any]]:
            return ROWS

    class Stats:
        async def snapshot(self, prefix: str = "", days: int = 1) -> dict[str, Any]:
            calls["days"] = days
            return SNAPSHOT

    handlers: list[Any] = []
    stopping = asyncio.Event()
    stopping.set()
    ctx = SimpleNamespace(
        extensions=Extensions(),
        stats=Stats(),
        web=SimpleNamespace(on_request=handlers.append),
        log=SimpleNamespace(info=lambda *_: None),
        stopping=stopping,
    )

    async def run() -> None:
        await ext.main(ctx)
        (handler,) = handlers

        def get(path: str, days: str = "3", method: str = "GET") -> WebRequest:
            return WebRequest(method, path, {"days": days}, {}, b"")

        got = await handler(get("overview"))
        assert got.status == 200 and got.body["days"] == 3 and calls["days"] == 3
        assert (await handler(get("overview", days="99"))).body["days"] == 1
        assert (await handler(get("overview", days="x"))).body["days"] == 1
        assert (await handler(get("elsewhere"))).status == 404
        assert (await handler(get("overview", method="POST"))).status == 404

    asyncio.run(run())


def test_the_manifest_reads_through_the_gateway_not_the_core_api() -> None:
    manifest = load_manifest(SRC / "synth-extension.toml")
    assert manifest.id == "scarlet-raine/synth_dashboard"
    assert [(u.slot, u.id) for u in manifest.provides.ui] == [("more", "dashboard")]
    web = manifest.provides.web
    assert web is not None and web.static == "web" and web.routes and web.same_origin
    assert set(manifest.permissions.capabilities) == {
        "log",
        "web.static",
        "web.routes",
        "web.origin",
        "extensions.list",
        "stats.read",
    }
    assert (SRC / "guide.md").is_file() and (SRC / "icon.svg").is_file()


def test_the_extensions_view_asks_only_its_own_extension() -> None:
    page = (SRC / "web" / "index.html").read_text(encoding="utf-8")
    script = (SRC / "web" / "dashboard.js").read_text(encoding="utf-8")
    # Relative references only: the page is served under /x/<id>/ and /<alias>/.
    assert 'src="/' not in page and 'href="/' not in page
    for name in ("theme.js", "control_deck.js", "dashboard.js"):
        assert f'src="{name}"' in page
    # Every request goes to ./api/..., never to the Core's own /api.
    fetched = re.findall(r"fetch\(\s*(['\"])([^'\"]+)\1", script)
    assert fetched and all(url.startswith("./api/") for _, url in fetched)
    assert not re.search(r"['\"]/api/", script)
    # What the server sends is text, never markup.
    assert "innerHTML" not in script and "insertAdjacentHTML" not in script
    assert "export {" not in script and "\nimport " not in script


#: What the Control Deck may ask of the WebUI, as the person using it: the same calls the
#: Dashboard made before it became an extension, and nothing else.
DECK_CALLS = {
    "/api/config",
    "/api/components",
    "/api/about",
    "/api/emotion-state",
    "/api/components/run",
    "/api/components/toggle",
    "/api/agent/run",
}


def test_the_control_deck_calls_only_the_webui_endpoints_it_always_did() -> None:
    script = (SRC / "web" / "control_deck.js").read_text(encoding="utf-8")
    called = set(re.findall(r"api(?:Get|Post)\(\s*'(/api/[a-z/_-]+)'", script))
    assert called == DECK_CALLS
    # Every request goes through those two helpers, to a path written out in full.
    assert len(re.findall(r"\bfetch\(", script)) == 2
    assert not re.search(r"(?<!function )api(?:Get|Post)\(\s*[^'\s]", script)
    # Questions are asked inside the page, not with the browser's own box.
    assert "window.confirm" not in script and "window.prompt" not in script
    assert "export {" not in script and "\nimport " not in script


def test_the_theme_hand_off_reads_the_parent_and_tolerates_having_none() -> None:
    theme = (SRC / "web" / "theme.js").read_text(encoding="utf-8")
    assert "window.parent" in theme and "try {" in theme
    for name in ("--bg", "--surface", "--accent", "--text", "--error"):
        assert f"'{name}'" in theme
