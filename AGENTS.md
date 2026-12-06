# AGENTS.md: writing a SyntH extension

For anyone, human or agent, who writes or changes an extension. The platform's own
documentation is in the SyntH repository: `docs/plugin_platform/` (start with
`extension_developer_guide.rst`, `extension_runtime.rst` and `manifest_proposal.rst`).
When this file and the platform's documentation disagree, the documentation wins.

## What an extension is

A separate process (`python -S -I`, a clean environment, a data directory of its own) that
talks to SyntH only through a JSON-RPC gateway, using the `synth_sdk` it is started with.
Its package is one `.synthx` file: a manifest (`synth-extension.toml`), code, assets and the
libraries it needs, built into `lib/`.

## Rules (not negotiable)

1. **Never import SyntH.** No `core.*`, `plugins.*`, `interface.*`, `engines.*`: only the
   standard library, `synth_sdk` and the libraries you bundle. `rg "from core|import core"`
   in your extension must find nothing.
2. **No shortcut.** If the API lacks what you need, **ask the maintainers for a new API**;
   do not read the database, the `.env`, another extension's files or the SyntH process.
   An official extension uses the same API as a third-party one.
3. **Do not bypass the message chain.** Deliver what you receive with `ctx.interfaces.inbound`;
   send what the Core hands you from `on_send_message`. History, aliases, commands and the
   queue are the Core's.
4. **Ask for the least.** Declare only the capabilities you use. They are declared in the
   manifest and granted by the operator; a call without both is refused. `web.origin`
   (running pages as the person) is the dangerous one: do not ask for it unless the page
   truly needs the WebUI session.
5. **No dependency on another extension's code.** If you need one, declare it in
   `[[requires.extensions]]` with a version range, and talk to it through the gateway.
6. **Bring your libraries.** Anything SyntH does not provide goes in `[python] requirements`
   and is bundled into `lib/` when the package is built. Do not assume the host has it.
8. **No secrets in logs or storage you do not need.** Mark secret settings `sensitive = true`.
   Never write a token or a login code to the log.
9. **No word lists.** Do not detect intent or language with keyword lists; return structured
   values and let the model decide.
10. **Never block.** Every handler is `async`; a slow call must not stall the event loop.
11. **Say how safe each setting is.** Every `[config.*]` has `safety = "safe"` or `"unsafe"`, for
    the day the synth can edit its own settings. `safe`: harmless to change (a place, a language,
    a time, a bounded interval). `unsafe`: it can reach the system or the outside (a credential,
    an address, a path, a destination, an allow or deny list, a switch that makes the synth act
    or lifts a limit, anything sent to a model). When unsure, `unsafe`. A secret is always
    `unsafe`. `ext_tests/` refuses a setting with no `safety`.

## Layout

```
synth-extension.toml   id, [[changelog]] (the version), [compat] core_api, [entry], [provides], [permissions], [config.*]
ext_main.py            async def main(ctx: Context): runs until ctx.stopping is set
convert.py             pure functions (parse, shape): the part worth unit tests
guide.md               setup guide shown in the WebUI
icon.svg
```

Look at `scarlet-raine/synth_stage` (a static page) and `scarlet-raine/synth_dashboard` (a page
with a route that reads the Core through the gateway) in `extensions/` here, and at the official
repository's extensions for the other kinds (an interface, an endpoint, an engine).

## Self-contained

Everything an extension needs is **inside its own folder** `extensions/<name>/`: code, assets,
tests, and the sources and the build script of any file it ships (a client built into `web/`, say).
Nothing of it lives at the repository's root or in another extension's folder. What only builds
the shipped files goes in the extension's `.packignore` (one path per line) so it is not packed:
`extensions/synth_stage/` keeps its Vue client in `client/` and builds it with `build.sh`.

## The repository does not know its extensions

The repository is a structure: **nothing at its level names an extension.** Someone clones it to
make their own, with their own extensions and none of ours, and everything must still build and
pass. So:

- `ext_tests/`, `scripts/`, `conftest.py` and the workflow **discover** the extensions
  (`extensions/*/synth-extension.toml`); they never list them, count them or expect one to exist.
  No `EXPECTED = {...}` of names, no `SKINS = {...}`, no `extensions/<name>` path in them.
- What is true of **one** extension (its categories, its manifest, its protocol, its pages, its
  models) is tested in **that extension's** `tests/`, which goes away with it. A test that needs
  another extension skips when that one is absent.
- `ext_tests/` checks only what holds for *any* extension (an author is named, a category is a tag
  of the game, a protocol extension asks for its capability) and what the repository itself does
  (the release build, the pruning, the mod.io publishing), against fixtures it builds itself.
- The catalog's name is `NAME` at the top of `scripts/build_release.sh`: a clone changes that and nothing else.
- **No extension of this repository is installed by default**: only the official repository can have
  default installs (SyntH refuses them from any other), so there is no `defaults.txt` and the build
  passes no `--default-install`.
- An extension that has something to build brings an executable `build.sh` in its folder (listed in
  its `.packignore`); the release build runs it. The build script knows no extension's tooling.

Check before you push: delete an extension, or add an empty one that follows the manifest, and run
the tests. If anything but that extension's own tests changes, the repository was not agnostic.

## Tests

Test against a real process and a **fake of the outside service** (a fake chat server, a
fake client library), driving the extension through the gateway. The tests live **inside the
extension**, in `extensions/<name>/tests/` (with the fakes only it uses), so the extension is
self-contained; they are not shipped in the package. `ext_tests/` holds only checks that hold for any extension and helpers they share (see above). `extensions/synth_dashboard/tests/` shows how.
They run against a SyntH checkout (`SYNTH_CORE`), whose gateway and helpers they use. Check a test can fail: break the code and watch it go
red.

## Publishing

The pipeline (`.github/workflows/publish.yml`) builds every extension and publishes each as
`scarlet-raine-<name>.zip` in the rolling release of its branch (`latest-develop` for `develop`,
`latest` for `main`), with the signed catalog. The `main` pipeline
also publishes each extension on mod.io (`scripts/publish_modio.py`, see the README): same
rule, a version that is already there is left alone. The category tags come from what the
manifest `provides`; there is nothing to register: a new extension is found by itself.
Do not commit built packages or catalogs here, and never the publisher key or a mod.io token.

Bump the version for any change that ships: an installed version is never replaced by the same
number. The version is **not** a key of `[extension]`: it is the newest entry of the manifest's
`[[changelog]]` (newest first, like a flatpak manifest's releases):

```toml
[[changelog]]
version = "0.1.2"
date = "2026-12-01"
notes = [
    "What changed, in a sentence a person can read.",
]

[[changelog]]
version = "0.1.1"
...
```

A change to an extension's files (its code, manifest or assets; not its `tests/`) adds an entry
at the TOP with a higher version, today's date and one to a few notes. The notes are shown in the
catalog and on mod.io. The pipeline compares the catalog it builds with the live one and refuses
to publish (red run, the reason in the summary) an extension whose files changed under the same
version, or whose version went down; `ext_tests/` checks the changelog's shape.
