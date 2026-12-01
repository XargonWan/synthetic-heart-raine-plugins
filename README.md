# Scarlet-Raine's SyntH extensions

The extension repository of **Scarlet-Raine** for [Synthetic Heart](https://github.com/xargonwan/synthetic_heart)
(SyntH). It is built and published exactly like the
[official repository](https://github.com/XargonWan/synthetic-heart-official-plugins): a
**catalog** of extensions, each its own `.zip` asset of a **rolling GitHub release**, signed with
this repository's own key.

It is **not** the official repository. SyntH adds it by itself at the first start, and it is
removable like any repository you added (Plugins > Repositories); what it installed stays
installed.

| Extension | What it does | Installed by default |
| --- | --- | --- |
| `scarlet-raine/synth_stage` | The SyntH Stage client (3D avatar, chat, voice) at `/stage/` | yes |
| `scarlet-raine/synth_dashboard` | The Dashboard: a card per installed extension with the statistics it publishes, and the Core's own, in the More menu | yes |

## Releases

One **rolling release** per branch: `develop` is published as `latest-develop` (a pre-release),
`main` as `latest`. The tag moves to the newest commit and its assets are replaced:

```
scarlet-raine-<name>.zip   one extension (code and libraries; its version is in its manifest)
synth-repo.json            the catalog: every extension with version, SHA-256, size, platform, capabilities
synth-repo.json.sig        the Ed25519 signature over the exact bytes of the catalog
```

## Use it

SyntH adds this repository itself. By hand:

```bash
python -m core.extensions.cli repo add scarlet-raine github:XargonWan/synthetic-heart-raine-plugins \
    --kind github --branch latest-develop --trusted \
    --key "$(curl -sL https://raw.githubusercontent.com/XargonWan/synthetic-heart-raine-plugins/develop/public.key)"
python -m core.extensions.cli install scarlet-raine/synth_stage --grant
```

(`--branch` is the release tag: `latest` for the `main` channel. The address follows the
repository when it is transferred.) Check the key against the fingerprint before trusting it:

```
public key   D8ZvN64cgtEy8jR0wjyiTJG5nMjxjA92b9LqScPvYWc=
fingerprint  43531a238091e6ccb709112f7050bdcb
```

A package is verified against the signed catalog before it is unpacked, and installing it
**grants nothing**: the operator grants what the manifest declares.

## The pipeline

`.github/workflows/publish.yml` builds and publishes on every push to `develop` or `main` (and on
`workflow_dispatch` or a `core-updated` repository dispatch). A pull request only builds, unsigned.

1. It checks out the SyntH repository: the packer (`core/extensions`) and the gateway the tests run
   against are there. The extensions are `extensions/` here, and the Stage client's sources are
   inside its own extension (`extensions/synth_stage/client/`, a Vue 3 app, with its history).
2. It runs the extensions' tests in SyntH's environment (each extension's own are in its `tests/`
   folder; `ext_tests/` holds what spans several).
3. `scripts/build_release.sh` builds the Stage client (`extensions/synth_stage/build.sh`, Node 22 and pnpm), packs every extension and writes the signed catalog.
4. `scripts/verify_release.py` refuses to go on unless the catalog verifies with `public.key`.
5. It moves the rolling tag, creates or updates the release and uploads the assets.
6. On mod.io, see `scripts/publish_modio.py`: one mod per extension (skipped without the token).

**Set up once** (repository settings):

| What | Value |
| --- | --- |
| Secret `SYNTH_PUBLISHER_KEY` | this repository's publisher key, base64 (`base64 -w0 <key file>`) |
| Variable `SYNTH_CORE_REF` (optional) | the SyntH ref to build from; default `develop` / `main` |
| Secret `MODIO_ACCESS_TOKEN` (optional) | a mod.io token with the *write* scope |

The publisher key is the one secret here: keep it out of every repository and back it up. A lost
or leaked key means every installation must be told about a new one. Locally:
`SYNTH_CORE=~/gits/Synthetic_Heart SYNTH_PUBLISHER_KEY_FILE=<key> scripts/build_release.sh` writes `dist/`.

## Writing an extension

The rules an extension (and an agent writing one) must keep are in [AGENTS.md](AGENTS.md). Add a
folder to `extensions/`, and its name to `EXTENSIONS` (and its id to `DEFAULTS`, if it is to be
installed on a first start) in `scripts/build_release.sh`; a new extension also needs its mod.io
category in `ext_tests/test_modio_publish.py`.
