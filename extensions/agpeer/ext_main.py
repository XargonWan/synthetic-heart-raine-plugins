"""agpeer extension: P2P search and downloads through the local agpeer core.

All the work is in ``agpeer.py`` (the REST client, the download sandbox, the actions). This module
is the only part that talks to SyntH, through ``ctx``: the ``agpeer_*`` actions are described once
with ``ctx.actions.provide`` and answered by ``ctx.actions.on_execute``. It never imports SyntH.
Settings are read again every few seconds, so a change in the WebUI lands without a restart.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import agpeer
from synth_sdk.runtime import Context

#: How often the settings are read again.
REFRESH_SECONDS = 15.0
#: What the Core takes in an answer's ``data`` is 64,000 bytes; stay under it.
MAX_DATA_CHARS = 60_000

#: Payload fields the model benefits from knowing the type of; every other one is "any" (agpeer's
#: own answers are the validation, and the old plugin accepted anything).
FIELD_TYPES = {
    "query": "string",
    "search_id": "string",
    "transfer_id": "string",
    "backend": "string",
    "magnet": "string",
    "destination": "string",
    "folder": "string",
    "key": "string",
}


def specs_from(definitions: dict[str, Any], names: tuple[str, ...]) -> dict[str, Any]:
    """The ``actions.provide`` specs for the actions the manifest declares."""
    specs: dict[str, Any] = {}
    for name in names:
        d = definitions.get(name)
        if d is None:
            continue
        fields: dict[str, Any] = {}
        for field in d.get("required_fields", []):
            fields[field] = {"type": FIELD_TYPES.get(field, "any")}
        for field in d.get("optional_fields", []):
            fields[field] = {"type": FIELD_TYPES.get(field, "any"), "optional": True}
        specs[name] = {
            "description": d.get("description", ""),
            "fields": fields,
            "security_level": d.get("security_level", "medium"),
            "external_effects": list(d.get("external_effects", [])),
            "repeatable": bool(d.get("repeatable")),
        }
    return specs


def shrink(value: Any, items: int = 40, chars: int = 600) -> Any:
    """``value`` cut down: lists to ``items`` entries, text to ``chars`` characters."""
    if isinstance(value, list):
        return [shrink(v, items, chars) for v in value[:items]]
    if isinstance(value, dict):
        return {k: shrink(v, items, chars) for k, v in value.items()}
    if isinstance(value, str) and len(value) > chars:
        return value[:chars] + "..."
    return value


def as_answer(result: dict[str, Any]) -> dict[str, Any]:
    """An action's result as ``actions.provide`` wants it: ``status`` and ``message`` for the
    model and the rest as ``data`` (cut down when it would be too big for the Core)."""
    data = {k: v for k, v in result.items() if k not in ("status", "message")}
    answer: dict[str, Any] = {
        "status": str(result.get("status", "ok")),
        "message": str(result.get("message", "")),
    }
    if data:
        text = json.dumps(data, default=str)
        if len(text) > MAX_DATA_CHARS:
            data = shrink(data)
            data["truncated"] = True
        answer["data"] = data
    return answer


def agpeer_actions() -> list[str]:
    """The action names, from the manifest the package carries (``synth-extension.toml``)."""
    import tomllib
    from pathlib import Path

    manifest = tomllib.loads(
        (Path(__file__).resolve().parent / "synth-extension.toml").read_text(
            encoding="utf-8"
        )
    )
    return list(manifest["provides"]["actions"])


async def main(ctx: Context) -> None:
    agpeer.LOG = ctx.log
    agpeer.SETTINGS = dict(await ctx.config.all())
    peer = agpeer.Agpeer()

    async def execute(
        name: str, payload: dict[str, Any], turn: dict[str, Any]
    ) -> dict[str, Any]:
        return as_answer(await peer.execute(name, payload, turn))

    ctx.actions.on_execute(execute)
    await ctx.actions.provide(
        specs_from(peer.action_definitions(), tuple(agpeer_actions())),
        display_name="agpeer",
    )
    ctx.log.info("agpeer actions are available")
    while not ctx.stopping.is_set():
        try:
            await asyncio.wait_for(ctx.stopping.wait(), timeout=REFRESH_SECONDS)
        except asyncio.TimeoutError:
            agpeer.SETTINGS = dict(await ctx.config.all())
