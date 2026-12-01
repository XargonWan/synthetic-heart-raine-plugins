"""agpeer as an extension: its manifest, its sandbox and gates, and the whole thing against a fake
agpeer core (a real HTTP server on a local port). Nothing here reaches a real agpeer."""

from __future__ import annotations

import asyncio
import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web

from core.extensions.actions import clean_specs
from core.extensions.manifest import load_manifest

SRC = Path(__file__).resolve().parent.parent
MANIFEST = load_manifest(SRC / "synth-extension.toml")


def load(name: str) -> Any:
    sys.path.insert(0, str(SRC))
    try:
        for stale in ("agpeer", "ext_main"):
            sys.modules.pop(stale, None)
        spec = importlib.util.spec_from_file_location(name, SRC / f"{name}.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(SRC))


ag = load("agpeer")
ext = load("ext_main")


def defaults() -> dict[str, Any]:
    return {f.key: f.default for f in MANIFEST.config if f.default is not None}


# ------------------------------------------------------------------ the package itself


def test_the_manifest_is_hers_and_asks_for_the_least() -> None:
    assert MANIFEST.id == "scarlet-raine/agpeer" and MANIFEST.authors == (
        "Scarlet-Raine",
    )
    assert set(MANIFEST.permissions.capabilities) == {
        "log",
        "config",
        "actions.provide",
    }
    assert MANIFEST.python_requirements == ("aiohttp>=3.9",)
    assert (SRC / "guide.md").is_file() and (SRC / "icon.svg").is_file()


def test_it_never_imports_syntH() -> None:
    for name in ("agpeer.py", "ext_main.py"):
        text = (SRC / name).read_text(encoding="utf-8")
        assert not re.search(
            r"^\s*(from|import)\s+(core|plugins|interface|engines)\b", text, re.M
        )


def test_every_setting_the_code_reads_is_declared_and_none_is_left_over() -> None:
    used = set(
        re.findall(r'_cfg_\w+\(\s*"(AGPEER_[A-Z_]+)"', (SRC / "agpeer.py").read_text())
    )
    declared = {f.key for f in MANIFEST.config}
    assert used == declared, (sorted(used - declared), sorted(declared - used))


def test_the_actions_are_the_manifests_and_valid_for_the_core() -> None:
    names = tuple(MANIFEST.provides.actions)
    specs = ext.specs_from(ag.Agpeer().action_definitions(), names)
    assert set(specs) == set(names) and len(names) == 18
    clean = clean_specs(specs, names)
    assert clean["agpeer_transfer"]["repeatable"] is True  # a poll
    assert clean["agpeer_download"]["fields"]["search_id"]["type"] == "string"
    assert "network" in clean["agpeer_search"]["external_effects"]


def test_a_big_answer_is_cut_to_what_the_core_takes() -> None:
    big = {
        "status": "ok",
        "data": {"results": [{"name": "x" * 900} for _ in range(400)]},
    }
    answer = ext.as_answer(big)
    assert (
        answer["data"]["truncated"] is True
        and len(answer["data"]["data"]["results"]) == 40
    )
    small = ext.as_answer({"status": "ok", "data": {"a": 1}, "search_id": "s1"})
    assert (
        small["data"] == {"data": {"a": 1}, "search_id": "s1"}
        and "truncated" not in small["data"]
    )
    assert ext.as_answer({"status": "error", "message": "no"}) == {
        "status": "error",
        "message": "no",
    }


# ---------------------------------------------------------------------------- the sandbox


def test_a_destination_must_stay_inside_the_download_root(tmp_path: Path) -> None:
    ag.SETTINGS = {"AGPEER_DOWNLOAD_ROOT": str(tmp_path)}
    try:
        assert ag.resolve_agpeer_destination("") == (None, None)  # agpeer's own default
        path, error = ag.resolve_agpeer_destination("music/flac")
        assert error is None and Path(path).is_relative_to(tmp_path.resolve())
        assert ag.resolve_agpeer_destination(str(tmp_path / "ok"))[1] is None
        for bad in ("../outside", str(tmp_path.parent), "/etc"):
            got, error = ag.resolve_agpeer_destination(bad)
            assert got is None and "outside" in error
    finally:
        ag.SETTINGS = {}


# ---------------------------------------------------------------------- a fake agpeer core


class FakeAgpeer:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, Any, str]] = []

    def route(self, kind: str):  # noqa: ANN202
        async def handler(request: web.Request) -> web.Response:
            body = await request.json() if request.can_read_body else None
            self.requests.append(
                (
                    request.method,
                    request.path_qs,
                    body,
                    request.headers.get("Authorization", ""),
                )
            )
            if request.headers.get("Authorization") != "Bearer secret":
                return web.json_response({"error": "unauthorized"}, status=401)
            if kind == "status":
                return web.json_response({"running": True, "version": "1"})
            if kind == "search":
                return web.json_response({"search_id": "s1"})
            if kind == "results":
                return web.json_response(
                    {"results": [{"id": i, "name": f"song {i}"} for i in range(300)]}
                )
            if kind == "download":
                return web.json_response({"transfer_id": "t1"})
            return web.json_response({"ok": True})

        return handler


@pytest.fixture
async def core():
    fake = FakeAgpeer()
    app = web.Application()
    app.router.add_get("/api/v1/status", fake.route("status"))
    app.router.add_post("/api/v1/searches", fake.route("search"))
    app.router.add_get("/api/v1/searches/{sid}/results", fake.route("results"))
    app.router.add_post(
        "/api/v1/searches/{sid}/results/{rid}/download", fake.route("download")
    )
    app.router.add_post("/api/v1/transfers/{tid}/cancel", fake.route("other"))
    app.router.add_delete("/api/v1/transfers/{tid}", fake.route("other"))
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    fake.url = f"http://127.0.0.1:{port}"  # type: ignore[attr-defined]
    yield fake
    await runner.cleanup()


class FakeCtx:
    def __init__(self, settings: dict[str, Any]) -> None:
        self.settings = settings
        self.stopping = asyncio.Event()
        self.logged: list[str] = []
        self.provided: dict[str, Any] = {}
        self.handler: Any = None
        ctx = self

        class Config:
            async def all(self) -> dict[str, Any]:
                return dict(ctx.settings)

        class Actions:
            def on_execute(self, handler: Any) -> None:
                ctx.handler = handler

            async def provide(
                self, specs: dict[str, Any], *, display_name: str = ""
            ) -> list[str]:
                ctx.provided = specs
                return sorted(specs)

        class Log:
            def __getattr__(self, level: str) -> Any:
                return lambda message: ctx.logged.append(f"{level}: {message}")

        self.config, self.actions, self.log = Config(), Actions(), Log()


async def start(
    core: FakeAgpeer, tmp: Path, **settings: Any
) -> tuple[FakeCtx, asyncio.Task[None]]:
    config = {
        **defaults(),
        "AGPEER_API_BASE": core.url,  # type: ignore[attr-defined]
        "AGPEER_TOKEN": "secret",
        "AGPEER_DOWNLOAD_ROOT": str(tmp),
        **settings,
    }
    ctx = FakeCtx(config)
    task = asyncio.create_task(ext.main(ctx))  # type: ignore[arg-type]
    for _ in range(200):
        if ctx.handler is not None and ctx.provided:
            break
        await asyncio.sleep(0.02)
    assert ctx.handler is not None
    return ctx, task


async def stop(ctx: FakeCtx, task: asyncio.Task[None]) -> None:
    ctx.stopping.set()
    await asyncio.wait_for(task, 10)


@pytest.mark.asyncio
async def test_search_download_and_the_bearer_token(
    core: FakeAgpeer, tmp_path: Path
) -> None:
    ctx, task = await start(core, tmp_path)
    try:
        assert set(ctx.provided) == set(MANIFEST.provides.actions)
        assert (await ctx.handler("agpeer_status", {}, {}))["status"] == "ok"
        searched = await ctx.handler("agpeer_search", {"query": "aphex twin"}, {})
        assert searched["status"] == "ok" and searched["data"]["search_id"] == "s1"
        got = await ctx.handler(
            "agpeer_download",
            {"search_id": "s1", "result_id": "r1", "destination": "music"},
            {},
        )
        assert got["data"]["transfer_id"] == "t1"
        method, path, body, auth = core.requests[-1]
        assert (method, auth) == ("POST", "Bearer secret")
        assert Path(body["destination"]).is_relative_to(tmp_path.resolve())
        # a destination outside the root never reaches agpeer
        before = len(core.requests)
        refused = await ctx.handler(
            "agpeer_download",
            {"search_id": "s1", "result_id": "r1", "destination": "../x"},
            {},
        )
        assert refused["status"] == "error" and len(core.requests) == before
        assert "secret" not in "\n".join(ctx.logged) and all(
            "secret" not in str(r) for r in [refused]
        )
    finally:
        await stop(ctx, task)


@pytest.mark.asyncio
async def test_destructive_verbs_need_their_own_switch(
    core: FakeAgpeer, tmp_path: Path
) -> None:
    ctx, task = await start(core, tmp_path)
    try:
        off = await ctx.handler("agpeer_cancel_transfer", {"id": "t1"}, {})
        assert off["status"] == "error" and "AGPEER_ALLOW_DESTRUCTIVE" in off["message"]
        assert not [r for r in core.requests if r[1].endswith("/cancel")]
    finally:
        await stop(ctx, task)
    ctx, task = await start(core, tmp_path, AGPEER_ALLOW_DESTRUCTIVE=True)
    try:
        on = await ctx.handler("agpeer_cancel_transfer", {"id": "t1"}, {})
        assert on["status"] == "ok"
        deleted = await ctx.handler(
            "agpeer_delete_transfer", {"id": "t1", "delete_data": True}, {}
        )
        assert deleted["status"] == "ok" and core.requests[-1][1].endswith(
            "delete_data=true"
        )
    finally:
        await stop(ctx, task)


@pytest.mark.asyncio
async def test_a_wrong_token_or_a_missing_core_is_a_clean_error(
    core: FakeAgpeer, tmp_path: Path
) -> None:
    ctx, task = await start(core, tmp_path, AGPEER_TOKEN="wrong")
    try:
        got = await ctx.handler("agpeer_status", {}, {})
        assert got["status"] == "error" and "401" in got["message"]
    finally:
        await stop(ctx, task)
    ctx, task = await start(core, tmp_path, AGPEER_API_BASE="http://127.0.0.1:1")
    try:
        got = await ctx.handler("agpeer_status", {}, {})
        assert got["status"] == "error" and "unreachable" in got["message"]
        assert (await ctx.handler("agpeer_nothing", {}, {}))["status"] == "error"
    finally:
        await stop(ctx, task)


@pytest.mark.asyncio
async def test_a_long_result_list_comes_through_whole_when_it_fits(
    core: FakeAgpeer, tmp_path: Path
) -> None:
    ctx, task = await start(core, tmp_path)
    try:
        got = await ctx.handler("agpeer_search_results", {"search_id": "s1"}, {})
        assert got["status"] == "ok"
        assert got["data"]["count"] == 300 and len(got["data"]["results"]) == 300
    finally:
        await stop(ctx, task)


@pytest.mark.asyncio
async def test_a_setting_changed_in_the_webui_lands_without_a_restart(
    core: FakeAgpeer, tmp_path: Path
) -> None:
    ext.REFRESH_SECONDS = 0.05
    ctx, task = await start(core, tmp_path)
    try:
        assert (await ctx.handler("agpeer_status", {}, {}))["status"] == "ok"
        ctx.settings["AGPEER_TOKEN"] = "rotated"
        await asyncio.sleep(0.3)
        assert (await ctx.handler("agpeer_status", {}, {}))["status"] == "error"
    finally:
        ext.REFRESH_SECONDS = 15.0
        await stop(ctx, task)
