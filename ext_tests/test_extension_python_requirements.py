"""Every library an extension imports is declared in its ``[python] requirements``.

An extension runs alone, with the libraries it brings (``lib/``) and the standard library.
One that imports a package it never declared starts, fails to import and exits with code 1
(Minecraft imported ``aiohttp`` once without asking for it). The check is static: the top
level imports of the extension's own modules, minus the standard library, the SDK and the
extension's own files.
"""

from __future__ import annotations

import ast
import re
import sys

import pytest

from core.extensions.manifest import load_manifest
from ext_tests import ROOT

MANIFESTS = sorted((ROOT / "extensions").glob("*/synth-extension.toml"))

#: The name a package is imported by, when it is not the name it is installed by.
INSTALLED_AS = {
    "telegram": "python-telegram-bot",
    "discord": "discord.py",
    "nacl": "pynacl",
    "yaml": "pyyaml",
    "PIL": "pillow",
    "cv2": "opencv-python",
    "google": "google-genai",
    "dotenv": "python-dotenv",
    "docx": "python-docx",
    "nio": "matrix-nio",
    "pytgcalls": "py-tgcalls",
    "phonemizer": "phonemizer-fork",
}
#: A library another declared one always installs, so importing it is safe.
BROUGHT_BY = {"aiohttp": {"discord.py"}}
PROVIDED = {"synth_sdk"}  # the SDK is the Core's


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _imports(path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module.split(".")[0])
    return found


@pytest.mark.parametrize("manifest", MANIFESTS, ids=lambda p: p.parent.name)
def test_every_import_is_declared(manifest) -> None:
    folder = manifest.parent
    declared = {
        _normal(re.split(r"[<>=!~\[; ]", requirement, maxsplit=1)[0])
        for requirement in load_manifest(manifest).python_requirements
    }
    own = {p.stem for p in folder.glob("*.py")} | {
        p.name for p in folder.iterdir() if p.is_dir()
    }
    missing = []
    for source in sorted(folder.glob("*.py")):
        for name in sorted(_imports(source)):
            if name in sys.stdlib_module_names or name in own or name in PROVIDED:
                continue
            wanted = _normal(INSTALLED_AS.get(name, name))
            brought = {_normal(d) for d in BROUGHT_BY.get(name, ())}
            if wanted not in declared and not (brought & declared):
                missing.append(f"{source.name}: {name}")
    assert not missing, f"imported but not in [python] requirements: {missing}"
