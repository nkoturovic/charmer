# Providers, models and profiles

Press **c** on the card, select a provider and press **Enter** to connect or
view its address and key name (select a model to view its family). **a** adds
a model to the selected provider and **n** adds a provider.
A saved sign-in or key doesn't guarantee model access. **t** or
`charmer providers test ID` checks the model list, never a chat request:

- **Connected** with a count: the provider accepted the key for listing.
- **Reachable**: a keyless server returned a list.
- **Not checked**: the list is public or unavailable, so the test can't
  verify the saved key or sign-in.

## Accounts

Use only your own account, for personal use. charmer saves tokens locally,
separately from Claude Code and Codex logins. Check current provider terms:
Anthropic restricts third-party use of Claude.ai credentials. An Anthropic
API key is the supported alternative. Don't assume a subscription covers
third-party use or API charges.

- **Claude Pro or Max:** choose Anthropic or run `charmer providers sign-in claude`.
  Follow the browser instructions. Over SSH, try `--no-browser`.
- **ChatGPT:** choose OpenAI or run `charmer providers sign-in chatgpt`.
  Enter the device code only on the provider's page for a sign-in you started.

Use a terminal outside Claude Code. Read the consent prompt on first sign-in
and whenever the terms change. Wait for charmer to confirm it saved the account.
**x** signs out all accounts of that type and moves their records to a
[private backup](security.md#private-files). It doesn't revoke access.

## API keys

Use the hidden prompt or `charmer providers set-key mistral`, for example.
`--from-file FILE` reads **one value**, not a list. Never paste a key into a
command, chat or profile. Setting or removing keys requires a terminal
outside Claude Code.

Anthropic and OpenAI start in account mode. To use API billing, switch in
provider details, then connect the key. For example:

```sh
charmer providers use openai key
charmer providers set-key openai
```

`charmer providers use openai account` switches back. Neither credential
is deleted. This choice affects **all sessions** using that provider.

| Provider ID | API base URL | Default key name |
|---|---|---|
| `anthropic` | `https://api.anthropic.com` | `PLATFORM_ANTHROPIC_API_KEY` |
| `openai` | `https://api.openai.com/v1` | `PLATFORM_OPENAI_API_KEY` |
| `deepseek` | `https://api.deepseek.com/anthropic` | `DEEPSEEK_CLAUDE_API_KEY` |
| `kimi` | `https://api.kimi.com/coding` | `KIMI_CLAUDE_API_KEY` |
| `meta` | `https://api.meta.ai` | `META_CLAUDE_API_KEY` |
| `qwen` | `https://token-plan.ap-southeast-1.maas.aliyuncs.com/apps/anthropic` | `QWEN_CLAUDE_API_KEY` |
| `openrouter` | `https://openrouter.ai/api` | `OPENROUTER_CLAUDE_API_KEY` |
| `mistral` | `https://api.mistral.ai/v1` | `MISTRAL_API_KEY` |

To use an existing key file, press **o** and set **Key file** to an absolute
path or `~/…` and save with **Ctrl-S**. charmer reads it first and asks if a
connected provider has no key in it. The running gateway uses it at once.
This selects the file, not a copy. **x** or `providers rm-key` edits it too,
affecting every provider using that entry.

Use a private UTF-8 file, one `NAME=value` per line, no duplicates. Blank
lines and `#` comments are fine. Values allow letters, digits and `._~+/=@:-`
with optional matching quotes. There's no shell expansion.

## Your own server

Press **n** in Providers. Pick a preset (including Ollama, LM Studio,
llama.cpp and vLLM) or **Own endpoint** and save with **Ctrl-S**. charmer then
lists the server's models to pick from. If it needs a key you didn't enter,
connect it first, then press **a**. A preset doesn't start a server or
install models. For a server already offering `example-chat`:

```sh
charmer providers add lab --kind openai --url http://localhost:8000/v1 --family local
charmer models add lab example-chat --as lab-chat --context 131072
charmer direct lab-chat
```

- Use `anthropic` for Messages or `openai` for Chat Completions. Include the
  API prefix, not the final request path, credentials, query or fragment.
  Don't use the gateway port. **Family** helps choose independent reviewers.
- Use HTTPS. Only keyless Chat Completions servers can use HTTP, and only
  locally: loopback, private addresses, single names or names ending in
  `.lan`, `.local`, `.home.arpa` or `.internal`. [HTTP exposes project data](security.md#network-requests).
- New provider IDs and model keys start with a lowercase letter and use up
  to 41 lowercase letters, digits or hyphens. API key **names** start with a
  letter and use 3–64 uppercase letters, digits or underscores. Don't start
  them with `CLAUDE_`, `ANTHROPIC_` or `CHARMER_`.
- Each API key name belongs to one address. Providers sharing it and model
  lists using it must have the same scheme, host and port.

**e** edits your provider. **x** can remove it and its models, not its key.
On the command line remove its models first. Replace any profile references.

## Models

`charmer models list` shows keys, input limits, efforts and readiness. Look
for **yes** under **Lead**. Add `--json` for provider model IDs and defaults.
Lineups and model pickers label each provider by billing: `sub` (account),
`plan` (coding plan), `api` (API key) or `local` (keyless server).
Use the short key in a profile, `direct` or `/cm`, for example `sol:xhigh`.
Omit the effort for the default. In a picker use Left or Right to change it.
Higher effort can take longer and cost more. `ultracode` is for the lead
only; with workflows off Claude Code gets `xhigh` instead. A GPT lead on
`ultracode` reasons at its default effort.

- `haiku` is agent-only. If your plan lacks GPT-6.3 Astra, try `astra-6.2`.
- Use a Kimi for Coding key, not a Moonshot platform key. Qwen uses Token Plan.
- A forced tool in DeepSeek thinking mode can fail. Meta tools need every
  property marked required. Qwen and OpenRouter may map effort to another level.

### New models

Interactive use can start a [background check](security.md#network-requests)
once per UTC day. To disable it, press **o**, turn **Check for models daily**
off and save with **Ctrl-S**. To check now, press **u** in Providers and
models or run `charmer models refresh`. It reports each provider that failed
and counts new models, even when only some lists were available.

The first successful list establishes a baseline. A model that appears later
is new until you add it, for 30 days at most. The card counts the new models
you haven't seen, and the provider's row names them.

Press **a** on the provider to pick from everything it lists now, new models
first. **/** filters by name or ID and **n** takes an ID that isn't listed. So a
model that is no longer new, or was there from the start, is never out of reach.
`charmer models new` prints the new ones, and `charmer models add PROVIDER ID`
adds a model by its exact ID. On the command line, refresh first for Anthropic
and OpenAI: the gateway needs a matching entry.

Check suggested limits and efforts against the provider's documentation. charmer
says which values are a guess: they come from a similar model, or the input
limit defaults to 200,000 tokens. A lead needs at least 100,000. Press **e** or
**x** to edit or remove models you added. Resume to refresh a session's picker.

A refresh can install a [signed catalog](security.md#catalog-updates), not a
new charmer release. If a built-in now covers a provider ID you added, your
key points to it. A catalog change reaches running sessions when the gateway
reloads. A **floating** name can change on the next request even with checks
off. The card or `charmer models list` shows a detected change once. Add an
exact version ID if you need a fixed model.

## Profiles

Start with `balanced`, `max` or `economy`. To stay with one provider, try
`claude`, `openai` or `openrouter`. `direct` leaves Claude Code's own agents
available without assigning `cm-*` roles.

Press **p** to select a profile, **n** to copy it and **e** to edit. Choose
models with **Enter**. **Ctrl-G** opens the JSON in `$EDITOR`; **Ctrl-S**
saves. In Profiles, **Space** sets the default. If its lead isn't connected,
the card tries other built-ins. For a custom server, set its lead in a copy.

```sh
charmer profile copy direct work
charmer profile set work lead=opus:high,astra:high implementer=sol:xhigh reviewer=sonnet:high
charmer profile default work
```

Each list picks the **first connected** model at launch and resume. With
only OpenAI connected, Astra leads, Sol writes and there's no reviewer.
All entries must be valid. A failed turn doesn't retry on the next model.
`profile show` shows saved choices; the card shows who would run now.

Roles are `explorer`, `analyst`, `analyst-strong`, `designer`,
`implementer-light`, `implementer`, `implementer-strong`, `reviewer` and
`reviewer-strong`. The `cm-` prefix is optional in assignments. Implementers
work in separate worktrees. Review suggestions prefer a different model
family, not just a different provider. Strong reviews take priority for
high-stakes work. The lead decides when to request one; **Review rounds**
suggests a limit (1–4, default 2).
