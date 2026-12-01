"""The version of an extension is the newest entry of the changelog in its manifest.

A change that ships needs a new entry at the top of ``[[changelog]]`` (a higher version, the
date, what changed): that is what makes an installed copy offered the update. The pipeline
also compares the catalog it built with the live one and refuses a changed extension whose
version was not raised; this test keeps the shape of the changelog right before that.
"""

from __future__ import annotations

import tomllib

import pytest

from core.extensions.manifest import load_manifest
from ext_tests import ROOT

MANIFESTS = sorted((ROOT / "extensions").glob("*/synth-extension.toml"))


@pytest.mark.parametrize("manifest", MANIFESTS, ids=lambda p: p.parent.name)
def test_the_version_is_not_written_in_the_extension_table(manifest) -> None:
    raw = tomllib.loads(manifest.read_text(encoding="utf-8"))
    assert "version" not in raw["extension"], (
        "the version is the newest [[changelog]] entry, not a key of [extension]"
    )


@pytest.mark.parametrize("manifest", MANIFESTS, ids=lambda p: p.parent.name)
def test_the_newest_changelog_entry_is_the_version(manifest) -> None:
    parsed = load_manifest(manifest)
    assert parsed.changelog, "the manifest has no [[changelog]]"
    assert parsed.version == parsed.changelog[0].version
    assert all(entry.notes for entry in parsed.changelog)
