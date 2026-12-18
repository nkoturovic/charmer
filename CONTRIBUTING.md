# Contributing to charmer

For a security problem, use [private reporting](SECURITY.md). For a bug,
include the version, platform, steps to reproduce with dummy data and
what you expected. Don't attach personal configuration, transcripts,
credentials or raw logs.

## Work from a checkout

Use Python 3.12 or newer on Linux or macOS. The package uses the Python
standard library. You don't need to install it into your active Python
environment. From the repository root:

```console
$ bin/charmer --version
charmer 3.0.0
```

The checkout launcher uses your Python. It isn't a separate installation:
ordinary commands can read and change your real setup. Use a private,
throwaway home and no personal credentials for development. Don't point
tests at a running gateway or use your usual Claude Code installation.

- `src/charmer/` contains the launcher. Provider and model choices live
  in `src/charmer/data/catalog.json`. See [the module map](AGENTS.md).
- `gateway/recipe.json` identifies the gateway source, toolchain and
  patches. Include a test of the behavior for any new patch.
- `packaging/` holds target data, licenses and shell templates. The
  published installer is built from the template, not the template itself.

## Test a change

```sh
python3 tools/test.py tests/unit/test_catalog.py
python3 tools/test.py
python3 tools/leakscan.py --tree
```

The first command runs one test file. The second runs the unit suite in
an isolated home. The last scans tracked files for possible secrets.
Use fixtures for providers and sign-ins. Never use real accounts in the
unit suite. Run ShellCheck on changed installer or launcher scripts.

Keep a change focused. Include a regression test, and update the relevant
[guide](README.md#guides) for changes to commands, screens or JSON fields.
Describe the user-visible result and tests in your pull request. Use
Conventional Commits and describe what changes, not the editing process.

## Build a bundle

`python3 tools/build.py release --out dist` builds all targets in an
empty directory. Use `--targets linux-x86_64` for just that target. The
build downloads and checks the pinned gateway and runtime inputs. It
produces unsigned archives, the installer, manifest and checksums. It
doesn't redistribute Claude Code. `--trust FILE` is for local test
signers only; those builds cannot be released.

## Maintainer release steps

Run `python3 tools/release.py --help` and the relevant subcommand's
`--help` for arguments. These are separate steps, **not** a local test
sequence. Several write to the public repository.

1. On the clean release commit, `check` verifies the release version,
   changelog date, documentation links and leak scans. `build` creates
   the release files. `ci` pushes the candidate and compares checksums
   with the build for that exact commit.
2. `local` runs the suite, gateway checks and end-to-end tests with test
   signing keys. Allow at least 20 GiB of free space. Keep the verified
   Claude Code executable private and run client tests in isolation with
   `DISABLE_AUTOUPDATER=1` and `DISABLE_UPDATES=1`.
3. `sign` signs the checksum list outside CI. `verify` checks the files
   and signature. `rehearse` exercises the genuine 2.6.1 upgrade and
   rollback. Only run live provider checks with explicit permission for
   each request.
4. `tag` signs and pushes the release. `draft` uploads and compares
   assets. `publish` asks before making the release public and compares
   the downloads again. Run `public-check` before `finish`.

For a catalog-only change, `catalog --key FILE` validates the catalog,
raises its serial, sets the compatible version, signs and verifies it
with the `charmer-catalog` namespace, then asks before pushing the two
files to the `catalog` branch. Include the updated source catalog and
serial on `main` for the next release. Never commit a private key.
