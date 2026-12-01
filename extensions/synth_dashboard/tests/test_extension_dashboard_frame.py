"""The Dashboard fills the main area like the avatar's 3D page: it is a frame, not a resizable window."""

from __future__ import annotations

from pathlib import Path

from core.extensions.manifest import load_manifest

SRC = Path(__file__).resolve().parent.parent


def test_the_dashboard_is_a_frame_not_a_window() -> None:
    manifest = load_manifest(SRC / "synth-extension.toml")
    (entry,) = manifest.provides.ui
    assert (entry.slot, entry.presentation) == ("more", "frame")
