"""The mod.io publishing: which category each extension gets, what is decided for a mod, and
that what the script writes is what the Core reads back.

mod.io itself is a fake (an ``httpx.MockTransport``): nothing here reaches the network.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import sys
import tomllib
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest

from core.extensions.archive import archive_source_sha256
from ext_tests import ROOT

_spec = importlib.util.spec_from_file_location("publish_modio", ROOT / "scripts" / "publish_modio.py")
assert _spec and _spec.loader
pm = importlib.util.module_from_spec(_spec)
sys.modules["publish_modio"] = pm
_spec.loader.exec_module(pm)

GAME_TAGS = {"interface", "engine", "generic", "grillo", "riftvessel", "skin", "karada"}


def manifest_of(name: str) -> dict[str, Any]:
    return tomllib.loads((ROOT / "extensions" / name / "synth-extension.toml").read_text(encoding="utf-8"))


#: Every extension of the repository, whatever it is: the repository does not know which ones it holds.
NAMES = sorted(p.name for p in (ROOT / "extensions").glob("*/") if (p / "synth-extension.toml").is_file())


class TestCategories:
    @pytest.mark.parametrize("name", NAMES)
    def test_the_category_comes_from_what_it_provides(self, name: str) -> None:
        tags = pm.categories(manifest_of(name))
        assert tags and set(tags) <= GAME_TAGS, f"{name}: {tags} are not tags of the game"

    def test_a_vessel_a_karada_carrier_and_an_extension_that_is_several_things(self) -> None:
        assert pm.categories({"provides": {"vessels": [{"name": "mc"}]}}) == ["riftvessel"]
        assert pm.categories({"permissions": {"capabilities": ["log", "karada.subscribe"]}}) == ["karada"]
        both = {"provides": {"interfaces": [{"id": "x"}], "engines": ["live"]}}
        assert pm.categories(both) == ["interface", "engine"]
        assert pm.categories({}) == ["generic"]

    def test_the_address_of_a_mod(self) -> None:
        assert pm.mod_name_id("official/protocol_fish") == "official-protocol-fish"
        assert pm.mod_name_id("Some One/My_Ext.v2") == "some-one-my-ext-v2"


def build_zip(
    tmp: Path,
    ext_id: str = "acme/hello",
    version: str = "1.0.0",
    *,
    extra: dict[str, bytes] | None = None,
    body: str = "",
    notes: tuple[str, ...] = ("Says hello.",),
) -> pm.Package:
    publisher, name = ext_id.split("/")
    toml = (
        f'schema = 1\n[extension]\nid = "{ext_id}"\nname = "{name.title()}"\n'
        'description = "Says hello."\nauthor = "Acme"\n'
        f'[[changelog]]\nversion = "{version}"\ndate = "2026-12-01"\nnotes = {list(notes)!r}\n'
        '[compat]\ncore_api = ">=0.1,<1"\n'
        '[entry]\nmodule = "ext_main"\n[[provides.interfaces]]\nid = "hello"\npaths = ["hello/{chat}"]\n'
        '[permissions]\ncapabilities = ["log", "config"]\n' + body
    )
    path = tmp / f"{publisher}-{name}.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("synth-extension.toml", toml)
        z.writestr("guide.md", "# Hello\n\nSet it up.\n")
        for n, data in (extra or {}).items():
            z.writestr(n, data)
    entry = {
        "id": ext_id, "version": version, "file": path.name,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "core_api": ">=0.1,<1", "platform": "any", "capabilities": ["log", "config"],
        "experimental": False, "authors": ["Acme"],
        "source_sha256": archive_source_sha256(path),
    }
    return pm.read_package(path, entry)


class TestThePackage:
    def test_what_is_published_is_read_from_the_zip(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        assert package.id == "acme/hello" and package.version == "1.0.0"
        description = pm.description_of(package)
        assert "Says hello." in description and "Set it up." in description
        assert "log</code>, <code>config" in description  # the capabilities are shown
        assert "mod.io/terms" in description  # the terms are linked wherever content is submitted
        assert len(pm.summary_of(package)) <= pm.SUMMARY_MAX

    def test_the_version_is_the_newest_changelog_entry_and_its_notes_are_published(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path, version="1.2.0", notes=("Fixed the greeting.", "Faster start."))
        assert package.version == "1.2.0" and package.notes == ["Fixed the greeting.", "Faster start."]
        assert pm.changelog_text(package) == "- Fixed the greeting.\n- Faster start."
        assert "What is new in 1.2.0" in pm.description_of(package)
        assert "<li>Faster start.</li>" in pm.description_of(package)

    def test_the_file_carries_the_source_hash_and_the_changelog(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path, version="1.2.0")
        blob = json.loads(pm.modfile_blob(package))
        assert blob["source_sha256"] == package.source_sha256 != ""
        assert blob["changelog"][0]["version"] == "1.2.0"

    def test_a_long_summary_is_cut(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        package.manifest["extension"]["description"] = "word " * 200
        assert len(pm.summary_of(package)) == pm.SUMMARY_MAX

    def test_the_logo_is_a_16_9_png_whatever_the_picture(self, tmp_path: Path) -> None:
        from PIL import Image

        portrait = io.BytesIO()
        Image.new("RGBA", (600, 800), (200, 30, 30, 255)).save(portrait, "PNG")
        for package in (
            build_zip(tmp_path),  # no picture: a placeholder
            build_zip(tmp_path, "acme/skin", extra={"skin/preview.png": portrait.getvalue()}),
        ):
            logo = Image.open(io.BytesIO(pm.logo_of(package)))
            assert logo.size == (1280, 720) and logo.format == "PNG"

    def test_the_catalog_must_match_the_zip(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        (tmp_path / "synth-repo.json").write_text(json.dumps({"packages": [{**package.entry, "sha256": "0" * 64}]}))
        with pytest.raises(SystemExit, match="does not match"):
            pm.read_dist(tmp_path)


class TestTheContractWithTheCore:
    """What the script writes in the file's metadata is what the Core's mod.io repository
    reads: the two repositories agree, or an extension published here is invisible there."""

    def test_the_core_lists_what_the_script_publishes(self, tmp_path: Path) -> None:
        modio = pytest.importorskip("core.extensions.repo.modio")
        package = build_zip(tmp_path, "acme/hello", "2.1.0")
        mod = {
            "id": 7, "status": 1, "visible": 1, "name": "Hello", "summary": pm.summary_of(package),
            "modfile": {"id": 70, "filesize": package.path.stat().st_size, "metadata_blob": pm.modfile_blob(package)},
        }
        entry = modio.entry_for(mod)
        assert entry is not None
        assert (entry["id"], entry["version"], entry["sha256"]) == ("acme/hello", "2.1.0", package.sha256)
        assert entry["capabilities"] == ["log", "config"] and entry["core_api"] == ">=0.1,<1"

    def test_the_official_namespace_is_published_but_never_listed_by_the_core(self, tmp_path: Path) -> None:
        modio = pytest.importorskip("core.extensions.repo.modio")
        package = build_zip(tmp_path, "official/zen", "9.9.9")
        mod = {
            "id": 1, "status": 1, "visible": 1,
            "modfile": {"id": 10, "filesize": 5, "metadata_blob": pm.modfile_blob(package)},
        }
        assert modio.entry_for(mod) is None


class TestThePlan:
    def live(self, package: pm.Package, **over: Any) -> dict[str, Any]:
        mod = {
            "id": 7, "name": package.manifest["extension"]["name"],
            "tags": [{"name": "interface"}],
            "modfile": {"id": 70, "version": package.version, "metadata_blob": pm.modfile_blob(package)},
        }
        mod.update(over)
        return mod

    def test_a_new_extension_is_created_and_uploaded(self, tmp_path: Path) -> None:
        plan = pm.plan_for(build_zip(tmp_path), None, GAME_TAGS)
        assert plan.actions == ["create the mod", "upload the file"] and plan.tags == ["interface"]

    def test_the_same_version_changes_nothing(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        assert pm.plan_for(package, self.live(package), GAME_TAGS).actions == []

    def test_a_new_version_uploads_and_rewrites_the_profile(self, tmp_path: Path) -> None:
        old, new = build_zip(tmp_path, version="1.0.0"), build_zip(tmp_path, version="1.1.0")
        actions = pm.plan_for(new, self.live(old), GAME_TAGS).actions
        assert actions[0].startswith("upload 1.1.0") and "update the profile" in actions

    def test_other_source_under_the_same_version_is_reported_not_uploaded(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        other = build_zip(tmp_path, extra={"extra.txt": b"changed"})
        actions = pm.plan_for(other, self.live(package), GAME_TAGS).actions
        assert len(actions) == 1 and actions[0].startswith("WARNING") and "bump" in actions[0]

    def test_other_libraries_under_the_same_version_are_a_rebuild_not_a_change(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path, extra={"lib/dep/__init__.py": b"one"})
        rebuilt = build_zip(tmp_path, extra={"lib/dep/__init__.py": b"two"})
        assert rebuilt.sha256 != package.sha256 and rebuilt.source_sha256 == package.source_sha256
        assert pm.plan_for(rebuilt, self.live(package), GAME_TAGS).actions == []

    def test_a_live_file_without_a_source_hash_cannot_be_compared(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        live = self.live(package)
        blob = json.loads(live["modfile"]["metadata_blob"])
        del blob["source_sha256"]
        live["modfile"]["metadata_blob"] = json.dumps(blob)
        other = build_zip(tmp_path, extra={"extra.txt": b"changed"})
        assert pm.plan_for(other, live, GAME_TAGS).actions == []

    def test_tags_follow_the_manifest_and_a_tag_the_game_lacks_is_reported(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        plan = pm.plan_for(package, self.live(package, tags=[{"name": "generic"}]), GAME_TAGS)
        assert any(a.startswith("tags") for a in plan.actions)
        skin = build_zip(tmp_path, "acme/skin", body='[[provides.skins]]\nname = "S"\ntype = "vrm"\npath = "skin"\n')
        planned = pm.plan_for(skin, None, GAME_TAGS - {"skin"})
        assert planned.skipped_tags == ["skin"] and "skin" not in planned.tags


class FakeModio:
    """The mod.io calls the script makes, answered from a dictionary."""

    def __init__(self, mods: dict[str, dict[str, Any]] | None = None, status: int = 200) -> None:
        self.mods = mods or {}
        self.created_name_id = ""
        self.admin = True  # the token's account may filter by status
        self.requests: list[httpx.Request] = []
        self.status = status
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "nope"}})
        if request.method == "GET" and path.endswith("/tags"):
            return httpx.Response(200, json={"data": [{"name": "Interface", "tags": ["interface"]}]})
        if request.method == "GET" and path.endswith("/mods"):
            if "status-in" in request.url.params and not self.admin:
                return httpx.Response(403, json={"error": {"message": "game admins only", "error_ref": 14000}})
            row = self.mods.get(request.url.params["name_id"])
            if row and not row.get("modfile") and "status-in" not in request.url.params:
                row = None  # a mod with no file is not public
            return httpx.Response(200, json={"data": [row] if row else []})
        if request.method == "POST" and path.endswith("/mods"):
            return httpx.Response(201, json={"id": 99, "name_id": self.created_name_id or "acme-hello",
                                             "profile_url": "https://mod.io/g/x/m/y"})
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json={"id": 1})

    def api(self, token: str = "tok") -> pm.Modio:
        return pm.Modio("https://api.test/v1", 14888, token=token, client=self.client, sleep=lambda s: None)


class TestTheCalls:
    def test_a_new_extension_goes_up_with_its_logo_and_a_checked_file(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        fake = FakeModio()
        api = fake.api()
        plan = pm.plan_for(package, api.find_mod("acme-hello"), api.tag_options())
        pm.apply(plan, api)
        created, uploaded = (r for r in fake.requests if r.method == "POST")
        assert created.url.path == "/v1/games/14888/mods"
        body = created.content
        assert b'name="logo"' in body and b"PNG" in body and b'name="tags[]"' in body
        assert b"acme-hello" in body and b'name="metadata_kvp[]"' in body and b"synth:1" in body
        assert uploaded.url.path == "/v1/games/14888/mods/99/files"
        assert hashlib.md5(package.path.read_bytes()).hexdigest().encode() in uploaded.content
        assert b'"sha256":"' + package.sha256.encode() in uploaded.content  # the metadata the Core reads
        assert all(r.headers["authorization"] == "Bearer tok" for r in fake.requests)

    def test_a_refused_key_value_field_is_tried_under_the_other_name_the_docs_give(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        fake = FakeModio()
        handle = fake.handle

        def picky(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path.endswith("/mods") and b'name="metadata_kvp[]"' in request.content:
                fake.requests.append(request)
                return httpx.Response(422, json={"error": {"message": "Validation Failed", "error_ref": 13009,
                                                           "errors": {"metadatakvp.0": "invalid"}}})
            return handle(request)

        fake.client = httpx.Client(transport=httpx.MockTransport(picky))
        api = fake.api()
        pm.apply(pm.plan_for(package, api.find_mod("acme-hello"), api.tag_options()), api)
        creates = [r for r in fake.requests if r.method == "POST" and r.url.path == "/v1/games/14888/mods"]
        assert len(creates) == 2
        assert b'name="metadata[]"' in creates[1].content and b"synth:1" in creates[1].content
        assert any(r.url.path.endswith("/mods/99/files") for r in fake.requests)  # and it went on to the file

    def test_another_refusal_is_not_hidden(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        fake = FakeModio()
        handle = fake.handle
        fake.client = httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(403, json={"error": {"message": "no"}})
                if r.method == "POST" else handle(r)
            )
        )
        api = fake.api()
        with pytest.raises(pm.ModioError, match="403"):
            pm.apply(pm.plan_for(package, api.find_mod("acme-hello"), api.tag_options()), api)

    def test_a_mod_with_no_file_yet_is_found_so_no_second_one_is_made(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        fake = FakeModio({"acme-hello": {"id": 7, "name": "Hello", "name_id": "acme-hello", "tags": [], "modfile": None}})
        api = fake.api()
        mod = api.find_mod("acme-hello")
        assert mod and mod["id"] == 7
        assert fake.requests[0].url.params["status-in"] == "0,1"
        pm.apply(pm.plan_for(package, mod, api.tag_options()), api)
        # the file goes to the mod that is there
        assert [r.url.path for r in fake.requests if r.method == "POST"] == [
            "/v1/games/14888/mods/7/files", "/v1/games/14888/mods/7"
        ]

    def test_an_account_that_is_not_game_admin_falls_back_to_the_public_list(self) -> None:
        fake = FakeModio({"acme-hello": {"id": 7, "name_id": "acme-hello", "modfile": {"id": 1}}})
        fake.admin = False
        found = fake.api().find_mod("acme-hello")
        assert found and found["id"] == 7
        gets = [r for r in fake.requests if r.method == "GET"]
        assert "status-in" in gets[0].url.params and "status-in" not in gets[1].url.params

    def test_without_a_token_only_the_public_list_is_read(self) -> None:
        fake = FakeModio()
        pm.Modio("https://api.test/v1", 14888, api_key="K", client=fake.client).find_mod("x")
        assert all("status-in" not in r.url.params for r in fake.requests)

    def test_a_mod_made_under_another_address_is_closed_not_left_behind(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        fake = FakeModio()
        fake.created_name_id = "acme-hello1"  # what mod.io does when the address is taken
        api = fake.api()
        with pytest.raises(pm.ModioError, match="is taken"):
            pm.apply(pm.plan_for(package, None, api.tag_options()), api)
        assert [r.method for r in fake.requests if r.method in ("DELETE",)] == ["DELETE"]
        assert not any(r.url.path.endswith("/files") for r in fake.requests)  # nothing was uploaded to it

    def test_a_file_the_firewall_refuses_is_sent_again_inside_a_compressed_zip(self, tmp_path: Path) -> None:
        text = b"task = cast(asyncio.Task, current_task())\n" * 50
        package = build_zip(tmp_path, extra={"lib/anyio.py": text})  # stored: the text is in the zip as it is
        page = "<html><head><title>Attention Required! | Cloudflare</title></head><body>Sorry, you have been blocked</body></html>"
        fake = FakeModio()
        handle = fake.handle

        def firewall(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/files") and b"current_task(" in request.content:
                fake.requests.append(request)
                return httpx.Response(403, text=page)
            return handle(request)

        fake.client = httpx.Client(transport=httpx.MockTransport(firewall))
        api = fake.api()
        pm.apply(pm.plan_for(package, api.find_mod("acme-hello"), api.tag_options()), api)
        first, second = [r for r in fake.requests if r.url.path.endswith("/files")]
        assert b"current_task(" in first.content and b"current_task(" not in second.content
        # the metadata the Core reads still describes the package, not the wrapper
        blob = json.loads(pm.modfile_blob(package))
        assert blob["sha256"] == package.sha256 and blob["size"] == package.path.stat().st_size
        assert pm.modfile_blob(package).encode() in second.content
        inner = zipfile.ZipFile(io.BytesIO(pm.wrapped(package))).read(package.path.name)
        assert inner == package.path.read_bytes()  # the package is in it, byte for byte

    def test_a_refusal_that_is_mod_ios_own_is_not_sent_again(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        fake = FakeModio()
        handle = fake.handle
        def restricted(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/files"):
                fake.requests.append(request)
                return httpx.Response(403, json={"error": {"message": "upload restricted", "error_ref": 15024}})
            return handle(request)

        fake.client = httpx.Client(transport=httpx.MockTransport(restricted))
        api = fake.api()
        with pytest.raises(pm.ModioError, match="upload restricted"):
            pm.apply(pm.plan_for(package, api.find_mod("acme-hello"), api.tag_options()), api)
        assert len([r for r in fake.requests if r.url.path.endswith("/files")]) == 1

    def test_a_wrapper_that_is_refused_too_is_an_error(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        fake = FakeModio()
        handle = fake.handle
        def blocked(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/files"):
                fake.requests.append(request)
                return httpx.Response(403, text="<html><title>blocked</title></html>")
            return handle(request)

        fake.client = httpx.Client(transport=httpx.MockTransport(blocked))
        api = fake.api()
        with pytest.raises(pm.ModioError, match="403"):
            pm.apply(pm.plan_for(package, api.find_mod("acme-hello"), api.tag_options()), api)
        assert len([r for r in fake.requests if r.url.path.endswith("/files")]) == 2  # plain, then wrapped, then it stops

    def test_an_update_uploads_the_file_and_edits_the_profile(self, tmp_path: Path) -> None:
        old, new = build_zip(tmp_path, version="1.0.0"), build_zip(tmp_path, version="1.1.0")
        fake = FakeModio({"acme-hello": TestThePlan().live(old)})
        api = fake.api()
        pm.apply(pm.plan_for(new, api.find_mod("acme-hello"), api.tag_options()), api)
        posts = [r.url.path for r in fake.requests if r.method == "POST"]
        assert posts == ["/v1/games/14888/mods/7/files", "/v1/games/14888/mods/7"]
        edit = [r for r in fake.requests if r.url.path == "/v1/games/14888/mods/7"][0]
        # mod.io answers 415 to an urlencoded form here
        assert edit.headers["content-type"].startswith("multipart/form-data")
        assert b'name="tags[]"' in edit.content and b'name="summary"' in edit.content

    def test_an_unchanged_extension_makes_no_write(self, tmp_path: Path) -> None:
        package = build_zip(tmp_path)
        fake = FakeModio({"acme-hello": TestThePlan().live(package)})
        api = fake.api()
        pm.apply(pm.plan_for(package, api.find_mod("acme-hello"), api.tag_options()), api)
        assert [r.method for r in fake.requests] == ["GET", "GET"]

    def test_a_refused_token_says_what_to_do_and_never_shows_it(self) -> None:
        fake = FakeModio(status=401)
        with pytest.raises(pm.ModioError) as err:
            fake.api(token="s3cret-token").tag_options()
        assert "make a new one" in str(err.value) and "s3cret-token" not in str(err.value)

    def test_a_page_that_is_not_json_is_shown_as_text(self) -> None:
        page = "<html><head><title>Blocked</title><style>p{}</style></head><body><h1>Sorry</h1><p>Ray ID: abc123</p></body></html>"
        client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, text=page)))
        with pytest.raises(pm.ModioError) as err:
            pm.Modio("https://api.test/v1", 1, token="t", client=client).request("POST", "/x")
        assert "Blocked Sorry Ray ID: abc123" in str(err.value) and "<" not in str(err.value)

    def test_the_rate_limit_is_waited_out(self) -> None:
        waits: list[int] = []
        calls = iter([429, 200])
        client = httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(next(calls), headers={"retry-after": "3"}, json={"data": []})
            )
        )
        api = pm.Modio("https://api.test/v1", 1, token="t", client=client, sleep=waits.append)
        assert api.request("GET", "/x") == {"data": []} and waits == [3]

    def test_a_read_only_key_is_sent_as_the_key_and_a_token_as_a_bearer(self) -> None:
        seen: list[httpx.Request] = []
        client = httpx.Client(transport=httpx.MockTransport(lambda r: (seen.append(r), httpx.Response(200, json={}))[1]))
        pm.Modio("https://api.test/v1", 1, api_key="K", client=client).request("GET", "/x")
        assert seen[0].url.params["api_key"] == "K" and "authorization" not in seen[0].headers
