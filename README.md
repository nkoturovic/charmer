# charmer

charmer launches Claude Code with a team of agents, each on the model and
effort you choose: Opus can lead, Sol can write code and Gemini can review it.
Requests reach every provider through a local
[CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) gateway that
charmer installs and runs with your own accounts and keys.

![charmer ready to launch a customized balanced profile: Opus leads, Sol implements and Gemini Neon reviews](docs/card.svg)

## Install

Linux, macOS or WSL 2. No `sudo` or system Python needed.
**On 2.6.1?** [Upgrade with your existing setup](docs/update.md#coming-from-261).

For a [verified install](docs/security.md#verify-a-release), check the signature
before running the script. If you trust the download, run this in an empty
directory outside Claude Code:

```sh
curl -fsSLO https://github.com/nkoturovic/charmer/releases/latest/download/install.sh && sh install.sh
```

## First run

Open a new terminal in your project and run `charmer`.

1. Press **Enter** to copy or download Claude Code. charmer verifies its own
   copy and leaves your `claude` command in place.
2. Press **c** to [connect a provider](docs/providers.md). **Esc** returns to the card.
3. Press **Tab** to compare profiles or **d** to pick one model. Check which
   providers will see your work, then press **Enter** to launch.
4. If Claude Code opens in `~/.local/state/charmer/scopes`, check the folder.
   If you trust it, accept and type `/exit`. Your project opens next.

In Claude Code, `/cm` shows the lineup. To switch leads, use `/model` and
**press `s`**. Enter also changes the default for plain `claude`.

After `/exit`, run `charmer -c` to continue in this folder or `charmer -r`
to pick a session. If launch fails, run `charmer doctor`.

## Providers

| Provider | Connect with | New models |
|---|---|---|
| Anthropic | Personal Claude Pro or Max account, or API key | Public model list |
| OpenAI | Personal ChatGPT account or API key | Public model list |
| DeepSeek, Kimi for Coding, Meta, Mistral AI, OpenRouter | API key | Provider lists |
| Qwen Token Plan | API key | Add by ID or get a signed catalog update |
| Your own Messages or Chat Completions endpoint | API key, or keyless Chat Completions | Server list or exact ID |

charmer checks for new models daily by default. Press **c** to review and add
them. Some names, including OpenRouter's `-latest` models, follow the provider
automatically, even during a session.

charmer is independent of the providers. Check [account terms and billing](docs/providers.md#accounts)
before signing in. The local gateway sends project content to each provider
you use. [See what leaves your computer](docs/security.md#network-requests).

## Guides

- [Install, update, go back or uninstall](docs/update.md)
- [Connect providers, add models and edit profiles](docs/providers.md)
- [Sessions and `/cm`](docs/cli.md#sessions) · [Commands and JSON](docs/cli.md) · [Troubleshooting](docs/cli.md#troubleshooting)
- [Security and privacy](docs/security.md) · [Report a vulnerability](https://github.com/nkoturovic/charmer/security/advisories/new)

[Releases](https://github.com/nkoturovic/charmer/releases) ·
[Contributing](https://github.com/nkoturovic/charmer/blob/main/CONTRIBUTING.md) ·
[MIT license](https://github.com/nkoturovic/charmer/blob/main/LICENSE)
