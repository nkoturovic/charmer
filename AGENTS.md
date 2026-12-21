# charmer — notes for agents working on this repository

charmer launches Claude Code with a lead model and `cm-*` agents, each on the model and effort the user chose, through
a local gateway (CLIProxyAPI). Version 3 is a deliberately small program, about 5,000 to 6,000 lines of standard-library
Python, one module per concern, plain code. Keep it that way: no code for a case nobody needs, no frameworks, no test
seams in product code, no compressed lines to save space.

## Layout

| Path | What |
|---|---|
| `src/charmer/util.py` | folders, atomic private writes, JSON, locks, process list, terminal-safe text, `CharmerError` |
| `catalog.py` | shipped, updated and user data: providers, models, presets, profiles; validation; selectors |
| `creds.py` | key file, account records, sign-in and sign-out, consent, the human guard |
| `discover.py` | model listings, the daily refresh, new models, one-step add, signed catalog updates |
| `profiles.py` | profile store and seeds, evaluation to a lineup, review routing, default profile |
| `scope.py` | a session's files: `settings.json`, agent files, `lineup.md`, the `/cm` skill, the lead prompt |
| `launch.py` | resolve the target, argv and environment, the folder-trust step, perform |
| `sessions.py` | session records (v5), find, fork, forget; the three hooks |
| `lineup.py` | `/cm`: show, profile, set, unset |
| `gateway.py` | render the gateway configuration; find, start, stop, restart, status, logs; the token |
| `update.py`, `net.py`, `claude.py` | releases (check, apply, rollback, uninstall); bounded HTTPS; the pinned Claude Code copy |
| `importer.py` | one-time import from 2.6.1 and the take-over of its gateway |
| `doctor.py` | the checks, text and JSON |
| `cli.py`, `tui.py`, `screens.py` | command line; terminal toolkit; the card and the management screens |
| `src/charmer/data/` | `catalog.json`, `roles.json`, `prompts/`, `texts.json`, `catalog/native-contract.json` (the Claude Code pin), `release-trust/allowed_signers` |
| `gateway/` | the gateway recipe (`recipe.json`), its seven patches and the modules patch |
| `docs/` | four guides and the README's card image (a capture of the real screen) |
| `packaging/` | `install.sh`, launcher templates, `targets.json`, licence texts |
| `tools/` | `test.py`, `build.py`, `build_gateway.py`, `release.py`, `live.py`, `pin_claude.py`, `leakscan.py` |
| `tests/unit/` | fast tests, one file per module, fixtures (`home-2.6.1`, listings, a golden settings file) |
| `tests/e2e/` | fixture providers, PTY driver, gateway checks, the Claude Code contract test, the user journeys |

## Commands

- `python3 tools/test.py` runs the unit suite (seconds); `python3 tools/test.py tests/unit/test_<module>.py` one file.
  The runner gives every test a private `HOME` and `TMPDIR`, a scrubbed environment, and refuses ports 8316 and 8317.
- `bin/charmer …` runs from the checkout; use a throwaway `HOME` (`HOME=$(mktemp -d) bin/charmer doctor`).
- `python3 tools/build_gateway.py --work DIR --out DIR` builds the gateway; `python3 tools/build.py release --out
  DIR` builds the unsigned release folder (four bundles; `SHA256SUMS` is signed separately).
- `bash tests/e2e/run.sh --dist DIR --claude FILE --previous DIR` runs the journeys, the contract test and the gateway
  checks against a release folder, network-less (bubblewrap locally, a container or a disposable CI runner).
- `python3 tools/release.py <step>` is the release procedure (check, build, ci, local, sign, verify, rehearse, tag,
  draft, publish, public-check, finish; `catalog` for a signed catalog update).
- `python3 tools/pin_claude.py VERSION` re-pins Claude Code from Anthropic's signed manifest.
- `python3 tools/leakscan.py --tree` checks for credential shapes before a push.

## Rules that are not negotiable

1. Never start a Claude Code binary without `DISABLE_AUTOUPDATER=1 DISABLE_UPDATES=1` (the product, tests, tools).
2. Provider credentials never enter a session's environment; sessions get the gateway token only through the key
   helper (`charmer token`), and only for charmer's own gateway address.
3. The token goes only to a process proven to be charmer's gateway (found, old enough, answering `/healthz`).
4. A key name belongs to one provider origin; listings and downloads never follow a redirect to another host.
5. Launch happens after the full-screen interface is torn down; after curses has started there is no second
   interface. Keys are read with a finite `getch` loop and an incremental decoder.
6. Resume runs in the recorded folder; a fork passes `--system-prompt-snapshot off` at the fork and every later
   resume.
7. Only `/reload-plugins` or a new process makes a running client read changed agent files.
8. `/model` + Enter saves the model into the user's global settings; the texts say "press s".
9. Never render a gateway key group with an empty model list or a `cloak` key; always start the gateway with
   `--local-model`.
10. A sign-in's success is read from the account records, never from the exit status.
11. Every string from outside passes `util.clean` before it reaches the terminal.
12. A hook never blocks the user: no exit 2, no output on error; `premodel` fails closed.
13. 3.0 never writes 2.6.1's files; the manifest's `state_format` stays 4.
14. Every question is yes/no (a dialog, or `[y/N]` in line mode); nothing asks the user to type a word. `--yes` never
    deletes keys or sign-ins.
15. A test that starts Claude Code runs outside the user's home with `~/.claude` hidden (the client reads `.claude`
    folders above its working folder). Tests never touch the network, ports 8316/8317, the user's charmer folders
    or a real provider.

## Style

- Standard library only; plain functions and a few small classes; one error type, `CharmerError(message, fix)`,
  raised where the user can act on it: a lowercase message without a full stop, and a fix that is a command or a
  short instruction.
- Comments say why. No docstrings that repeat the name.
- User-facing text: plain words, the cause and the next step, no internal vocabulary.
- Commits: Conventional Commits, what not how, no attribution trailers.
