# charmer — notes for agents working on this repository

charmer launches Claude Code with a lead model and `cm-*` agents, each on the model and effort the user chose, through
a local gateway (CLIProxyAPI). Version 3 is a deliberately small program: standard-library Python only, one module per
concern, plain code. Keep it that way: no code for a case nobody needs, no frameworks, no test seams in product code.

## Layout
- `src/charmer/` — the package (`util`, `catalog`, `creds`, `discover`, `profiles`, `scope`, `launch`, `sessions`,
  `lineup`, `gateway`, `update`, `net`, `claude`, `importer`, `doctor`, `cli`, `tui`, `screens`).
- `src/charmer/data/` — `catalog.json`, `roles.json`, `prompts/`, `texts.json`, `catalog/native-contract.json`
  (the Claude Code pin), `release-trust/allowed_signers`.
- `gateway/` — the gateway recipe and its few patches. `packaging/` — installer and launcher templates.
- `tools/` — `test.py`, `build.py`, `build_gateway.py`, `release.py`, `pin_claude.py`, `live.py`.
- `tests/unit/` — fast tests, one file per module. `tests/e2e/` — journeys run at the release candidate.

## Commands
- `python3 tools/test.py` — all unit tests (seconds); `python3 tools/test.py tests/unit/test_<module>.py` — one file.
- `bin/charmer …` — run from the checkout.

## Rules that are not negotiable
- Never start a Claude Code binary without `DISABLE_AUTOUPDATER=1 DISABLE_UPDATES=1`.
- Provider credentials never enter a session's environment; sessions get the gateway token only through the key helper.
- The token goes only to a process proven to be charmer's gateway.
- Never render a gateway key group with an empty model list or a `cloak` key; always start the gateway with `--local-model`.
- Every string from outside passes `util.clean` before it reaches the terminal.
- Tests never touch the network, ports 8316/8317, the user's charmer folders or a real provider.
- Commits: Conventional Commits, what not how, no attribution trailers.
