"""Home Assistant extension: the house as something the synth can see and act on.

All the work is in ``ha.py`` (the Home Assistant WebSocket client, the rendering of the house, the
actions). This module is the only part that talks to SyntH, through ``ctx``:

* the actions (``hass_*``) are described once with ``ctx.actions.provide`` and answered by
  ``ctx.actions.on_execute``; a picture HA made travels as a file of the answer;
* the house state, the weather and the house location are pushed with ``ctx.actions.inject``
  whenever they change (the prompt never waits for Home Assistant); the weather and location
  blocks replace the built-in ones;
* the house's own time zone is handed to the Core's clock with ``ctx.timezone.set``.

It never imports SyntH. Settings are read again every few seconds, so a change in the WebUI lands
without a restart.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import ha
from synth_sdk.runtime import Context

#: How often the settings are read and the blocks compared with what the Core holds.
PUSH_SECONDS = 15.0
#: What the Core takes in an answer's ``data`` is 64,000 bytes; stay under it.
MAX_DATA_CHARS = 60_000

#: What a payload field is, where the model benefits from knowing; every other field is "any"
#: (Home Assistant's own answers are the validation, and the old plugin accepted anything).
FIELD_TYPES = {
    "entity_id": "string",
    "domain": "string",
    "service": "string",
    "script": "string",
    "mode": "string",
    "template": "string",
    "message": "string",
    "title": "string",
    "target": "string",
    "prompt": "string",
    "style": "string",
    "search": "string",
    "data": "object",
    "variables": "object",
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
    model, the rest as ``data``, and a picture the extension saved as a file to hand over."""
    data = {k: v for k, v in result.items() if k not in ("status", "message")}
    answer: dict[str, Any] = {
        "status": str(result.get("status", "ok")),
        "message": str(result.get("message", "")),
    }
    path = data.get("path")
    if isinstance(path, str) and path:
        answer["files"] = [
            {"path": path, "mime_type": str(data.get("mime_type") or "")}
        ]
        # The Core hands the model its own copy: the extension's path means nothing to it.
        data.pop("path")
    if data:
        if len(json.dumps(data, default=str)) > MAX_DATA_CHARS:
            data = shrink(data)
            data["truncated"] = True
        answer["data"] = data
    return answer


async def main(ctx: Context) -> None:
    ha.LOG = ctx.log
    ha.DATA_DIR = ctx.data_dir
    ha.SETTINGS = dict(await ctx.config.all())
    plugin = ha.HomeAssistant()
    loop = asyncio.get_running_loop()
    pending: set[asyncio.Task[Any]] = set()

    def timezone_changed(zone: str) -> None:
        async def tell() -> None:
            try:
                await ctx.timezone.set(zone)
            except Exception as exc:  # noqa: BLE001 - an unknown zone must not stop the rest
                ctx.log.debug(f"house time zone not taken: {exc}")

        task = loop.create_task(tell())
        pending.add(task)
        task.add_done_callback(pending.discard)

    plugin.on_timezone = timezone_changed

    async def execute(
        name: str, payload: dict[str, Any], turn: dict[str, Any]
    ) -> dict[str, Any]:
        return as_answer(await plugin.execute(name, payload, turn))

    ctx.actions.on_execute(execute)
    await ctx.actions.provide(
        specs_from(plugin.action_definitions(), tuple(ha_actions())),
        display_name="Home Assistant",
    )
    plugin.start()
    pushed: dict[str, Any] | None = None
    try:
        while not ctx.stopping.is_set():
            before = dict(ha.SETTINGS)
            ha.SETTINGS = dict(await ctx.config.all())
            if ha.SETTINGS != before:
                plugin.settings_changed()
            blocks = plugin.snapshot_blocks()
            if blocks != pushed:
                await ctx.actions.inject(blocks)
                pushed = blocks
            try:
                await asyncio.wait_for(ctx.stopping.wait(), timeout=PUSH_SECONDS)
            except asyncio.TimeoutError:
                pass
    finally:
        await plugin.stop()
        try:
            await ctx.actions.inject({})
        except Exception:  # noqa: BLE001 - the session may already be gone
            pass


def ha_actions() -> list[str]:
    """The action names, from the manifest the package carries (``synth-extension.toml``)."""
    import tomllib
    from pathlib import Path

    manifest = tomllib.loads(
        (Path(__file__).resolve().parent / "synth-extension.toml").read_text(
            encoding="utf-8"
        )
    )
    return list(manifest["provides"]["actions"])
