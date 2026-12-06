"""Every setting says whether it is safe or unsafe for the synth to change by itself.

One day the synth will be able to edit its own settings. A setting that is a place, a language
or a bounded interval is ``safe``; one that holds a credential, an address, a path, a
destination, an allow or deny list, or that switches on something that acts or lifts a limit is
``unsafe``. A setting with no ``safety`` is unclassified and is treated like an unsafe one, so
the repository does not ship one: that is what this test keeps.
"""

from __future__ import annotations

import pytest

from core.extensions.manifest import load_manifest
from ext_tests import ROOT

MANIFESTS = sorted((ROOT / "extensions").glob("*/synth-extension.toml"))


@pytest.mark.parametrize("manifest", MANIFESTS, ids=lambda p: p.parent.name)
def test_every_setting_declares_its_safety(manifest) -> None:
    parsed = load_manifest(manifest)
    missing = [field.key for field in parsed.config if field.safety not in ("safe", "unsafe")]
    assert not missing, f"settings without safety = 'safe' or 'unsafe': {missing}"


@pytest.mark.parametrize("manifest", MANIFESTS, ids=lambda p: p.parent.name)
def test_a_secret_is_never_safe(manifest) -> None:
    parsed = load_manifest(manifest)
    wrong = [f.key for f in parsed.config if f.sensitive and f.safety != "unsafe"]
    assert not wrong, f"a sensitive setting must be unsafe: {wrong}"
