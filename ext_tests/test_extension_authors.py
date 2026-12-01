"""Every extension of this repository names its author, and they all name the same one.

The repository does not know which extensions it holds, nor who owns it: it checks that they agree.
"""

from __future__ import annotations

import pytest

from core.extensions.manifest import load_manifest
from ext_tests import ROOT

NAMES = sorted(p.name for p in (ROOT / "extensions").glob("*/") if (p / "synth-extension.toml").is_file())


def authors_of(name: str) -> tuple[str, ...]:
    return tuple(load_manifest(ROOT / "extensions" / name / "synth-extension.toml").authors)


@pytest.mark.parametrize("name", NAMES)
def test_the_author_is_named(name: str) -> None:
    assert authors_of(name) and all(authors_of(name))


def test_the_extensions_of_a_repository_share_one_author() -> None:
    assert len({authors_of(name) for name in NAMES}) <= 1
