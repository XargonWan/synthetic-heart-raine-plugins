#!/usr/bin/env python3
"""Publish the extensions of a built release on mod.io (https://mod.io/g/synthetic-heart).

    scripts/publish_modio.py DIST [--only official/zen ...] [--dry-run] [--refresh-profile]

DIST is what ``scripts/build_release.sh`` writes: ``synth-repo.json`` and one zip per
extension. Each package becomes **one mod** of the game, named after the extension id
(``official/zen`` -> ``official-zen``), created the first time and updated when its
**version** changes: a new file is uploaded as the active release, with the manifest's
description and capabilities as the profile, and the notes of that version as the file's
changelog. The version is the newest entry of the manifest's ``[[changelog]]``. A version
already there is left alone; the same version with other source files is only a warning.

Everything is read from the package itself (manifest, ``guide.md``, ``icon.*``,
``screenshots/``, a skin's ``preview.png``), so the script works for any extension, not only
this repository's: it is meant to be used by anybody who publishes their own on the game.

Environment
    MODIO_ACCESS_TOKEN  an OAuth 2 token of the publisher with the *write* scope (a personal
                        access token from the API access page of the mod.io account).
                        Not needed with --dry-run.
    MODIO_API_KEY       the game's read-only key, for --dry-run only (reading needs a key or a
                        token)
    MODIO_API_URL       default: the game's address, https://g-14888.modapi.io/v1
    MODIO_GAME_ID       default: 14888

The token never goes to the log. A mod.io user token is valid for a year at most: when a run
answers 401, make a new one and replace the secret.

What the Core reads back (``core/extensions/repo/modio.py``): the active file's
``metadata_blob`` is a JSON object that describes the package (id, version, SHA-256, the hash of
its source files, the newest changelog entries, Core API range, capabilities, ...). Without it
a mod is not an extension to SyntH.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import os
import re
import sys
import time
import tomllib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

DEFAULT_GAME_ID = 14888
DEFAULT_API_URL = "https://g-14888.modapi.io/v1"
TERMS_URL = "https://mod.io/terms"
#: The mod.io limits that matter here.
SUMMARY_MAX = 250
NAME_MAX = 80
DESCRIPTION_MAX = 50_000
CHANGELOG_MAX = 5_000  # the notes of one version, as the file's changelog
BLOB_RELEASES = 5  # releases kept in the file's metadata blob
BLOB_MAX = 40_000  # mod.io allows 50 000 characters
#: One upload this big needs the multipart session API (not implemented: the largest
#: package of the game is below it).
UPLOAD_MAX = 500 * 1024 * 1024
#: The required key-value pair of a new mod. The docs name its field both ``metadata_kvp[]``
#: (the parameter table and the curl example) and ``metadata[]`` (its description and the
#: endpoint that adds pairs); the first is tried, the second when mod.io refuses it.
KVP_FIELD, KVP_FIELD_ALTERNATIVE, KVP_PAIR = "metadata_kvp[]", "metadata[]", "synth:1"
LOGO_SIZE = (1280, 720)
LOGO_BACKGROUND = (20, 22, 31)


# ------------------------------------------------------------------ the package


@dataclass(frozen=True)
class Package:
    """One built extension: what is published, read from its zip."""

    path: Path
    manifest: dict[str, Any]
    entry: dict[str, Any]  # its row of synth-repo.json
    sha256: str
    guide: str = ""
    icon: tuple[str, bytes] | None = None  # (file name, bytes)
    pictures: tuple[bytes, ...] = ()  # screenshots/, in file-name order
    preview: bytes | None = None  # a skin's own picture

    @property
    def id(self) -> str:
        return str(self.manifest["extension"]["id"])

    @property
    def changelog(self) -> list[dict[str, Any]]:
        """The manifest's ``[[changelog]]``, newest first."""
        return [e for e in self.manifest.get("changelog") or [] if isinstance(e, dict)]

    @property
    def version(self) -> str:
        """The version is the newest changelog entry (there is no version in ``[extension]``)."""
        return str(self.changelog[0]["version"])

    @property
    def notes(self) -> list[str]:
        """What changed in this version."""
        return [str(n) for n in self.changelog[0].get("notes") or []]

    @property
    def source_sha256(self) -> str:
        """The hash of the package's files without ``lib/``: the same bytes of source, whatever
        the bundled libraries did between two builds (the zip's own hash changes with them)."""
        return str(self.entry.get("source_sha256") or "")


def mod_name_id(extension_id: str) -> str:
    """The mod's address on mod.io: ``official/protocol_fish`` -> ``official-protocol-fish``."""
    return re.sub(r"[^a-z0-9]+", "-", extension_id.lower()).strip("-")


def categories(manifest: dict[str, Any]) -> list[str]:
    """The game's tags an extension belongs to, from what its manifest *provides* (so a
    third party's extension is classified the same way, with nothing to declare).

    interface   a way to talk to the synth that people use (a chat platform, an API). An
                interface that is not user-facing (the radio DJ) is not one.
    engine      a model or a voice: an engine kind, an endpoint it registers, or a wire
                protocol for external endpoints.
    riftvessel  a Rift Vessel connector (a body in a game world).
    skin        a skin (files only).
    karada      a renderer or carrier of the avatar (it subscribes to Karada's frames).
    generic     everything else: a page, a window, actions.
    (grillo has no manifest counterpart yet.)
    """
    provides = manifest.get("provides") or {}
    capabilities = (manifest.get("permissions") or {}).get("capabilities") or []
    found: list[str] = []
    if any(
        isinstance(i, dict) and i.get("user_facing", True) is not False
        for i in provides.get("interfaces") or []
    ):
        found.append("interface")
    if provides.get("engines") or provides.get("protocols") or provides.get("endpoints"):
        found.append("engine")
    if provides.get("vessels"):
        found.append("riftvessel")
    if provides.get("skins"):
        found.append("skin")
    if "karada.subscribe" in capabilities:
        found.append("karada")
    return found or ["generic"]


def modfile_blob(package: Package) -> str:
    """What the Core reads back from the active file (see ``core/extensions/repo/modio.py``)."""
    entry = package.entry
    blob: dict[str, Any] = {
        "synth": 1,
        "id": package.id,
        "version": package.version,
        "sha256": package.sha256,
        "source_sha256": package.source_sha256,
        # The newest releases only: the blob is small, and the catalog shows what is new.
        "changelog": package.changelog[:BLOB_RELEASES],
        # The size of the zip the Core installs: the file mod.io holds may be that zip inside
        # another (see wrapped()), and then its own size is not this one.
        "size": package.path.stat().st_size,
        "core_api": entry.get("core_api", ""),
        "platform": entry.get("platform", "any"),
        "capabilities": entry.get("capabilities", []),
        "experimental": bool(entry.get("experimental", False)),
        "authors": entry.get("authors", []),
    }
    if entry.get("kind") == "skins":
        blob["kind"] = "skins"
    text = json.dumps(blob, separators=(",", ":"))
    if len(text) > BLOB_MAX:  # a very long changelog: only the newest release travels
        blob["changelog"] = package.changelog[:1]
        text = json.dumps(blob, separators=(",", ":"))
    return text


def wrapped(package: Package) -> bytes:
    """The package's zip inside a compressed zip: what is sent when the plain file is refused.

    The extension archive is stored uncompressed (the Core insists on it: it is hashed and
    signed as it is), so its Python sources travel as plain text, and mod.io's firewall
    (Cloudflare) answers some uploads with a 403 HTML page when a stretch of that text looks
    like an attack (``current_task(`` in a bundled anyio was enough: a false positive on
    ordinary library code). Compressed, no source text is in the request. The Core takes the
    package out of the wrapper again and checks its SHA-256 (the release's own), so what is
    installed is the same package. This is only a fallback: the plain file is tried first."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        z.write(package.path, arcname=package.path.name)
    return out.getvalue()


def changelog_text(package: Package) -> str:
    """The notes of the version, as the changelog of the file mod.io shows."""
    text = "\n".join(f"- {n}" for n in package.notes) or package.version
    return text[:CHANGELOG_MAX]


def summary_of(package: Package) -> str:
    text = " ".join(str(package.manifest["extension"].get("description", "")).split())
    return text if len(text) <= SUMMARY_MAX else text[: SUMMARY_MAX - 1].rstrip() + "…"


def description_of(package: Package) -> str:
    """The mod page: what it is, how to install it, what it may do, then its setup guide."""
    ext = package.manifest["extension"]
    capabilities = (package.manifest.get("permissions") or {}).get("capabilities") or []
    network = (package.manifest.get("permissions") or {}).get("network") or []
    esc = html.escape
    parts = [
        f"<p>{esc(str(ext.get('description', '')))}</p>",
        "<p><b>A SyntH extension</b> (<code>" + esc(package.id) + "</code> "
        + esc(package.version) + "). Install it from SyntH: <i>Plugins &gt; Repositories &gt; "
        "Add mod.io</i>, then find it in the Catalog. Or download the file here and install it "
        "from <i>Plugins &gt; Installed</i>.</p>",
    ]
    if package.notes:
        parts.append(
            f"<p><b>What is new in {esc(package.version)}:</b></p><ul>"
            + "".join(f"<li>{esc(n)}</li>" for n in package.notes)
            + "</ul>"
        )
    if ext.get("experimental"):
        parts.append("<p><b>Experimental:</b> it may change or break.</p>")
    if capabilities:
        parts.append(
            "<p>It asks for these capabilities (you grant them, nothing is given by "
            "installing): " + ", ".join(f"<code>{esc(c)}</code>" for c in capabilities) + ".</p>"
        )
    if network:
        parts.append(
            "<p>It may reach: " + ", ".join(f"<code>{esc(n)}</code>" for n in network) + ".</p>"
        )
    if package.guide.strip():
        parts.append("<hr>" + guide_html(package.guide))
    parts.append(f'<p><small>By publishing here you agree to the <a href="{TERMS_URL}">mod.io terms</a>.</small></p>')
    return "".join(parts)[:DESCRIPTION_MAX]


def guide_html(markdown_text: str) -> str:
    try:
        import markdown  # type: ignore[import-untyped]

        return markdown.markdown(markdown_text, extensions=["fenced_code", "tables"])
    except ImportError:
        return "<pre>" + html.escape(markdown_text) + "</pre>"


def read_package(path: Path, entry: dict[str, Any]) -> Package:
    data = path.read_bytes()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        manifest = tomllib.loads(z.read("synth-extension.toml").decode("utf-8"))
        guide = z.read("guide.md").decode("utf-8", "replace") if "guide.md" in names else ""
        icon_name = next((n for n in ("icon.png", "icon.svg") if n in names), "")
        pictures = tuple(
            z.read(n)
            for n in sorted(names)
            if n.startswith("screenshots/") and n.lower().endswith((".png", ".jpg", ".jpeg"))
        )[:8]
        preview = next(
            (z.read(n) for n in sorted(names) if n.lower().endswith("/preview.png") and n.count("/") == 1),
            None,
        )
        icon = (icon_name, z.read(icon_name)) if icon_name else None
    return Package(
        path=path,
        manifest=manifest,
        entry=entry,
        sha256=hashlib.sha256(data).hexdigest(),
        guide=guide,
        icon=icon,
        pictures=pictures,
        preview=preview,
    )


def read_dist(dist: Path, only: set[str] | None = None) -> list[Package]:
    catalog = json.loads((dist / "synth-repo.json").read_text(encoding="utf-8"))
    packages: list[Package] = []
    for entry in catalog["packages"]:
        if only and entry["id"] not in only:
            continue
        package = read_package(dist / entry["file"], entry)
        if package.sha256 != entry["sha256"]:
            raise SystemExit(f"{entry['file']} does not match the catalog (SHA-256)")
        packages.append(package)
    missing = (only or set()) - {p.id for p in packages}
    if missing:
        raise SystemExit(f"not in the catalog: {', '.join(sorted(missing))}")
    return packages


# ------------------------------------------------------------------- the logo


def logo_of(package: Package) -> bytes:
    """A 16:9 PNG for the mod page: the skin's picture, else the first screenshot, else the
    icon, centred on the SyntH dark background."""
    from PIL import Image  # pillow

    source: bytes | None = package.preview or (package.pictures[0] if package.pictures else None)
    picture = None
    if source is None and package.icon is not None:
        name, raw = package.icon
        source = svg_to_png(raw) if name.endswith(".svg") else raw
    if source is not None:
        try:
            picture = Image.open(io.BytesIO(source)).convert("RGBA")
        except Exception as exc:  # noqa: BLE001 - a bad picture must not stop the publish
            print(f"::warning::{package.id}: its picture cannot be read ({exc}); using a placeholder")
    canvas = Image.new("RGBA", LOGO_SIZE, (*LOGO_BACKGROUND, 255))
    if picture is None:
        picture = placeholder(package.id)
    # Contain, never crop: a skin's portrait picture keeps its whole figure.
    box = (int(LOGO_SIZE[0] * 0.8), int(LOGO_SIZE[1] * 0.8))
    ratio = min(box[0] / picture.width, box[1] / picture.height)
    size = (max(1, int(picture.width * ratio)), max(1, int(picture.height * ratio)))
    picture = picture.resize(size, Image.LANCZOS)
    canvas.alpha_composite(picture, ((LOGO_SIZE[0] - size[0]) // 2, (LOGO_SIZE[1] - size[1]) // 2))
    out = io.BytesIO()
    canvas.convert("RGB").save(out, "PNG", optimize=True)
    return out.getvalue()


def svg_to_png(svg: bytes) -> bytes | None:
    try:
        import cairosvg  # type: ignore[import-untyped]

        return cairosvg.svg2png(bytestring=svg, output_width=640, output_height=640)
    except Exception:  # noqa: BLE001 - not installed, or an svg it cannot draw
        pass
    import shutil
    import subprocess

    tool = shutil.which("rsvg-convert")
    if tool:
        done = subprocess.run(
            [tool, "-w", "640", "-h", "640", "-f", "png"], input=svg, capture_output=True, check=False
        )
        if done.returncode == 0 and done.stdout:
            return done.stdout
    return None


def placeholder(extension_id: str):  # noqa: ANN201 - a PIL image
    """Initials on a round plate: what a mod gets when no picture can be drawn."""
    from PIL import Image, ImageDraw, ImageFont

    size = 640
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((0, 0, size - 1, size - 1), fill=(43, 48, 70, 255))
    name = extension_id.split("/", 1)[-1]
    initials = "".join(w[0] for w in re.split(r"[_\-\s]+", name) if w)[:2].upper() or "S"
    try:
        font = ImageFont.load_default(size=260)
    except TypeError:  # an old Pillow: the small bitmap font
        font = ImageFont.load_default()
    draw.text((size / 2, size / 2), initials, fill=(240, 240, 255, 255), font=font, anchor="mm")
    return image


# -------------------------------------------------------------------- the API


class ModioError(RuntimeError):
    def __init__(self, message: str, *, status: int = 0, blocked: bool = False) -> None:
        super().__init__(message)
        self.status = status
        #: A 403 that is a firewall's HTML page, not an answer of mod.io's API.
        self.blocked = blocked


def form(fields: list[tuple[str, str]]) -> dict[str, list[str]]:
    """A form with a repeated field (``tags[]``) as httpx wants it: one list per name."""
    grouped: dict[str, list[str]] = {}
    for key, value in fields:
        grouped.setdefault(key, []).append(value)
    return grouped


class Modio:
    """The few calls the publishing needs. ``token`` writes; ``api_key`` only reads."""

    def __init__(
        self,
        api_url: str,
        game_id: int,
        *,
        token: str = "",
        api_key: str = "",
        client: httpx.Client | None = None,
        sleep: Any = time.sleep,
    ) -> None:
        self.base = api_url.rstrip("/")
        self.game = game_id
        self._token = token
        self._key = api_key
        self._sleep = sleep
        self.http = client or httpx.Client(timeout=httpx.Timeout(900.0, connect=30.0))

    def request(self, method: str, path: str, *, retries: int = 4, **kw: Any) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        params = dict(kw.pop("params", None) or {})
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        elif self._key and method == "GET":
            params["api_key"] = self._key
        for attempt in range(retries + 1):
            response = self.http.request(
                method, self.base + path, headers=headers, params=params, **kw
            )
            if response.status_code == 429 and attempt < retries:
                wait = int(response.headers.get("retry-after") or response.headers.get("x-ratelimit-retryafter") or 30)
                print(f"mod.io asks to wait {wait}s")
                self._sleep(min(max(wait, 1), 120))
                continue
            break
        if response.status_code >= 400:
            blocked = False
            try:
                error = response.json().get("error", {})
                extra = json.dumps(error["errors"]) if error.get("errors") else ""
                detail = f"{error.get('message', '')} [error_ref {error.get('error_ref', '?')}] {extra}".strip()
            except ValueError:
                # Not mod.io's own JSON (a CDN or firewall page, say): its visible text.
                blocked = response.status_code == 403
                page = re.sub(r"(?is)<(script|style)\b.*?</\1>|<[^>]+>", " ", response.text)
                detail = " ".join(page.split())[:400]
            hint = (
                " (the token is missing, expired or revoked: make a new one)"
                if response.status_code == 401
                else ""
            )
            raise ModioError(
                f"{method} {path}: HTTP {response.status_code} {detail}{hint}",
                status=response.status_code,
                blocked=blocked,
            )
        try:
            return response.json() if response.content else {}
        except ValueError:
            return {}

    def tag_options(self) -> set[str]:
        data = self.request("GET", f"/games/{self.game}/tags")
        return {tag for group in data.get("data", []) for tag in group.get("tags", [])}

    def find_mod(self, name_id: str) -> dict[str, Any] | None:
        """The mod of that address, including one that has no file yet.

        Such a mod is not public (a new mod is "not accepted" until a file is uploaded), and
        the game's public list does not show it: a first version of this looked only there, did
        not find the mods whose upload had failed and made a second one of each. The status
        filter shows them, but only to a game admin (mod.io answers 403 to anybody else);
        /me/mods would too, but a personal access token is not allowed to read it."""
        base = f"/games/{self.game}/mods"
        if self._token:
            try:
                data = self.request(
                    "GET", base, params={"name_id": name_id, "status-in": "0,1", "_limit": 1}
                )
                rows = data.get("data") or []
                return rows[0] if rows else None
            except ModioError as exc:
                if exc.status != 403:
                    raise
        data = self.request("GET", base, params={"name_id": name_id, "_limit": 1})
        rows = data.get("data") or []
        return rows[0] if rows else None

    def delete_mod(self, mod_id: int) -> None:
        """Close a mod profile (mod.io keeps it; it can be removed for good on the website)."""
        self.request("DELETE", f"/games/{self.game}/mods/{mod_id}")

    def create_mod(self, fields: list[tuple[str, str]], logo: bytes) -> dict[str, Any]:
        return self.request(
            "POST", f"/games/{self.game}/mods", data=form(fields), files={"logo": ("logo.png", logo, "image/png")}
        )

    def edit_mod(self, mod_id: int, fields: list[tuple[str, str]]) -> dict[str, Any]:
        # Edit Mod only takes multipart/form-data (it answers 415 to a urlencoded form), even
        # with no file in it: a (None, value) part is a plain field in a multipart body.
        parts = [(key, (None, value)) for key, value in fields]
        return self.request("POST", f"/games/{self.game}/mods/{mod_id}", files=parts)

    def add_media(self, mod_id: int, pictures: tuple[bytes, ...]) -> None:
        files = {f"image{n}": (f"screenshot{n}.png", raw, "image/png") for n, raw in enumerate(pictures, 1)}
        self.request("POST", f"/games/{self.game}/mods/{mod_id}/media", files=files)

    def add_file(self, mod_id: int, package: Package, changelog: str) -> dict[str, Any]:
        """Upload the package; if the firewall refuses the plain file, upload it wrapped."""
        try:
            return self._upload(mod_id, package, changelog, package.path.read_bytes())
        except ModioError as exc:
            if not exc.blocked:
                raise
            print("  the firewall in front of mod.io refused the file (403, an HTML page); sending it inside a compressed zip")
            return self._upload(mod_id, package, changelog, wrapped(package))

    def _upload(self, mod_id: int, package: Package, changelog: str, content: bytes) -> dict[str, Any]:
        if len(content) > UPLOAD_MAX:
            raise ModioError(f"{package.path.name} is {len(content)} bytes: over what one upload takes")
        md5 = hashlib.md5(content, usedforsecurity=False).hexdigest()
        fields = {
            "version": package.version,
            "changelog": changelog,
            "active": "true",
            "filehash": md5,
            "metadata_blob": modfile_blob(package),
        }
        return self.request(
            "POST",
            f"/games/{self.game}/mods/{mod_id}/files",
            data=fields,
            files={"filedata": (package.path.name, content, "application/zip")},
        )


# ----------------------------------------------------------------- the decision


@dataclass
class Plan:
    """What publishing one package takes, decided from what the mod is now."""

    package: Package
    name_id: str
    tags: list[str]
    skipped_tags: list[str] = field(default_factory=list)
    mod: dict[str, Any] | None = None
    actions: list[str] = field(default_factory=list)


def plan_for(package: Package, existing: dict[str, Any] | None, game_tags: set[str], *, refresh_profile: bool = False) -> Plan:
    wanted = categories(package.manifest)
    plan = Plan(
        package=package,
        name_id=mod_name_id(package.id),
        tags=[t for t in wanted if t in game_tags],
        skipped_tags=[t for t in wanted if t not in game_tags],
        mod=existing,
    )
    if existing is None:
        plan.actions += ["create the mod", "upload the file"]
        return plan
    active = existing.get("modfile") or {}
    live_version = active.get("version")
    if live_version != package.version:
        plan.actions.append(f"upload {package.version} (live: {live_version or 'no file'})")
    else:
        # The same version: compare the SOURCE of the two, not the zip. The zip's own hash
        # changes with every build (the bundled libraries drift), so it made a warning out of
        # a rebuild. A live file without a source hash cannot be compared: it is left alone.
        try:
            live_source = json.loads(active.get("metadata_blob") or "{}").get("source_sha256")
        except ValueError:
            live_source = None
        if live_source and package.source_sha256 and live_source != package.source_sha256:
            plan.actions.append(
                f"WARNING: version {package.version} is live with other source: bump the version "
                "(add a [[changelog]] entry) to publish a change"
            )
    have_tags = sorted(t["name"] for t in existing.get("tags") or [])
    if sorted(plan.tags) != have_tags and plan.tags:
        plan.actions.append(f"tags {have_tags} -> {sorted(plan.tags)}")
    if any(a.startswith("upload") for a in plan.actions) or refresh_profile:
        plan.actions.append("update the profile")
    elif existing.get("name") != package.manifest["extension"]["name"][:NAME_MAX]:
        plan.actions.append("update the profile")
    return plan


def profile_fields(package: Package, tags: list[str], *, creating: bool) -> list[tuple[str, str]]:
    ext = package.manifest["extension"]
    fields = [
        ("name", str(ext["name"])[:NAME_MAX]),
        ("summary", summary_of(package)),
        ("description", description_of(package)),
    ]
    fields += [("tags[]", t) for t in tags]
    if creating:
        fields.append(("name_id", mod_name_id(package.id)))
        # mod.io's docs make one key-value pair required on a new mod (keys: letters, digits,
        # "_" and "-"; split on the first colon). What the package is lives in the file's
        # metadata, so this one only marks the mod as a SyntH extension.
        fields.append((KVP_FIELD, KVP_PAIR))
    return fields


def apply(plan: Plan, api: Modio) -> None:
    package = plan.package
    mod = plan.mod
    if mod is None:
        fields, logo = profile_fields(package, plan.tags, creating=True), logo_of(package)
        try:
            mod = api.create_mod(fields, logo)
        except ModioError as exc:
            if "metadatakvp" not in str(exc):
                raise
            print(f"  mod.io refused {KVP_FIELD}; trying {KVP_FIELD_ALTERNATIVE}, the other name its docs give")
            mod = api.create_mod(
                [(KVP_FIELD_ALTERNATIVE if k == KVP_FIELD else k, v) for k, v in fields], logo
            )
        if mod.get("name_id") != plan.name_id:
            # The address was taken: mod.io made another (official-zen1). Do not leave it.
            api.delete_mod(mod["id"])
            raise ModioError(
                f"{plan.name_id} is taken: mod.io named the new mod {mod.get('name_id')!r}; it was closed. "
                "Find the existing mod on the mod.io website (it may have no file yet) and publish again"
            )
        print(f"  created mod {mod['id']} ({mod.get('profile_url', '')})")
        if package.pictures:
            api.add_media(mod["id"], package.pictures)
    if any(a.startswith(("upload", "create")) for a in plan.actions):
        api.add_file(mod["id"], package, changelog_text(package))
        print(f"  uploaded {package.path.name} as {package.version}")
    if plan.mod is not None and any(a.startswith(("update", "tags")) for a in plan.actions):
        api.edit_mod(mod["id"], profile_fields(package, plan.tags, creating=False))
        print("  profile updated")


# ------------------------------------------------------------------------ main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dist", type=Path, help="the directory build_release.sh wrote")
    parser.add_argument("--only", nargs="*", default=[], metavar="ID", help="only these extension ids")
    parser.add_argument("--dry-run", action="store_true", help="say what would be done, change nothing")
    parser.add_argument("--refresh-profile", action="store_true", help="rewrite every profile, even without a new version")
    args = parser.parse_args(argv)

    token = os.environ.get("MODIO_ACCESS_TOKEN", "").strip()
    key = os.environ.get("MODIO_API_KEY", "").strip()
    if not token and not (args.dry_run and key):
        print("MODIO_ACCESS_TOKEN is not set (a dry run can read with MODIO_API_KEY)", file=sys.stderr)
        return 2
    api = Modio(
        os.environ.get("MODIO_API_URL", "").strip() or DEFAULT_API_URL,
        int(os.environ.get("MODIO_GAME_ID", "") or DEFAULT_GAME_ID),
        # A dry run reads with the key when it has one: it never needs to hold the token.
        token="" if (args.dry_run and key) else token,
        api_key=key,
    )
    packages = read_dist(args.dist, set(args.only) or None)
    game_tags = api.tag_options()
    failures = 0
    for package in packages:
        print(f"{package.id} {package.version}")
        try:
            plan = plan_for(package, api.find_mod(mod_name_id(package.id)), game_tags, refresh_profile=args.refresh_profile)
            for tag in plan.skipped_tags:
                print(f"::warning::{package.id}: the game has no tag {tag!r}; add it in the game's mod.io dashboard")
            print(f"  tags: {', '.join(plan.tags) or 'none'}")
            for action in plan.actions or ["up to date"]:
                print(f"  {'would ' if args.dry_run else ''}{action}")
            if args.dry_run or not plan.actions:
                continue
            apply(plan, api)
        except ModioError as exc:
            failures += 1
            print(f"::error::{package.id}: {exc}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
