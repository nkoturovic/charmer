# Contributing to charmer

Report bugs with the version, platform, expected result and a small example
using dummy data. [Report security problems privately](SECURITY.md).

## Develop

Use Python 3.12+ on Linux or macOS. No package install is needed. The
checkout uses your real setup unless you give it a separate home.

```sh
bin/charmer --version
python3 tools/test.py tests/unit/test_catalog.py
python3 tools/test.py
python3 tools/leakscan.py --tree
```

Keep changes focused. Include a regression test and update the [guides](README.md#guides)
for user-visible changes. Run ShellCheck on changed shell scripts. Use
Conventional Commits and list the checks you ran in the pull request.

Use fixtures, never personal data, a running gateway or real providers.
Keep keys outside the checkout. See the [module map and test rules](AGENTS.md).

## Build and release

`python3 tools/build.py release --out dist` downloads and verifies pinned
inputs and writes unsigned bundles to an empty directory. To build one,
append `--targets linux-x86_64`. `--trust FILE` is for test builds only.
Claude Code is never bundled. Run client tests in isolation with
`DISABLE_AUTOUPDATER=1 DISABLE_UPDATES=1`.

Maintainers: `python3 tools/release.py --help` lists the release steps.
Allow 20 GiB free. `ci` pushes the candidate for a second build; compare
checksums before signing outside CI. Rehearse the upgrade and rollback
before tagging. Get permission for each live request. `public-check`
verifies downloads after publication. For catalog-only updates, `catalog`
signs and publishes the data; keep the same change and serial on `main`.
