"""Remove from a rolling release the assets this build no longer produces.

    python prune_release.py TAG DIST [--dry-run]

A rolling release keeps its tag and has its assets replaced on every build, but uploading
only adds and overwrites: an extension that was removed from the repository (or moved to
another one) would stay in the release for ever, and its old package could still be fetched.
This lists the release's assets with the ``gh`` CLI (``GH`` names another program) and deletes
every one that is not a file of DIST (the directory the build wrote). Standard library only.

It refuses to run when DIST has no catalog (``synth-repo.json``): a failed or empty build
must never empty a release. mod.io is not touched.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

CATALOG = "synth-repo.json"


def normalised(name: str) -> str:
    """GitHub stores an asset under a name where anything but letters, digits, ``.``, ``_``
    and ``-`` is replaced by a dot; a build file is kept under either spelling."""
    return re.sub(r"[^A-Za-z0-9._-]", ".", name)


def stale_assets(assets: list[str], dist: Path) -> list[str]:
    """The release's assets that no file of ``dist`` explains, in the order given."""
    built = {p.name for p in dist.iterdir() if p.is_file()}
    keep = built | {normalised(n) for n in built}
    return [name for name in assets if name not in keep]


def main(argv: list[str], run=subprocess.run) -> int:  # noqa: ANN001 - injectable for tests
    args = [a for a in argv if a != "--dry-run"]
    dry = "--dry-run" in argv
    if len(args) != 2:
        print(__doc__)
        return 2
    tag, dist = args[0], Path(args[1])
    if not (dist / CATALOG).is_file():
        print(f"{dist} has no {CATALOG}: the build did not finish, so nothing is removed")
        return 1
    gh = os.environ.get("GH", "gh")
    listing = run(
        [gh, "release", "view", tag, "--json", "assets", "--jq", ".assets[].name"],
        capture_output=True,
        text=True,
    )
    if listing.returncode != 0:
        print(f"could not list the assets of {tag}: {listing.stderr.strip()}")
        return 1
    stale = stale_assets([n for n in listing.stdout.splitlines() if n.strip()], dist)
    failed = 0
    for name in stale:
        if dry:
            print(f"would remove {name}")
            continue
        done = run(
            [gh, "release", "delete-asset", tag, name, "--yes"],
            capture_output=True,
            text=True,
        )
        if done.returncode == 0:
            print(f"removed {name}")
        else:
            failed += 1
            print(f"could not remove {name}: {done.stderr.strip()}")
    if not stale:
        print(f"{tag}: nothing to remove")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
