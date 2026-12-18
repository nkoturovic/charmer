# Connect providers

A provider is where a model request goes. A model **key** such as
`mistral-flash` is just a short name. An **API key** is a secret. Never
put an API key in a profile, a command argument or a chat message.

On the launch card press **c**. In **Providers and models**, press Enter
on a provider to connect it or see its details. Connected providers have
model rows underneath. The command-line view before setup is:

```console
$ charmer providers list
anthropic Anthropic not connected
openai OpenAI not connected
deepseek DeepSeek not connected
kimi Kimi not connected
meta Meta not connected
qwen Qwen not connected
openrouter OpenRouter not connected
mistral Mistral AI not connected
```

The first column is the provider ID used in commands. `account`, `key`
and `keyless` describe how charmer connects. A saved sign-in or key can
expire. A keyless server can be offline. A connected provider is not a
promise that a particular model will answer.

## Accounts

Sign in only with your own account, for your own use. charmer is not a
service for sharing a subscription. Check the provider's current terms.
If you're unsure whether you may use an account this way, use an API
key instead.

Select **Anthropic** or **OpenAI**, then **Connect**. You can also use
`charmer providers sign-in claude` or `charmer providers sign-in chatgpt`
in a regular terminal outside Claude Code. The account name for sign-in
is different from the provider ID.

Before your first sign-in, and again if the text changes, charmer asks
for your agreement. Cancel leaves you signed out. There is no `--yes`
for this step. charmer records which text you accepted and when.

### Claude account: personal use

> Sign in with your Claude account (Pro or Max) for your own, personal use.
>
> charmer is an independent tool, not affiliated with Anthropic. Anthropic's terms say third
> parties may not "offer Claude.ai login into their own applications", "route requests through
> Free, Pro, or Max plan credentials on behalf of their users", or "collect, store, or
> intermediate Claude.ai credentials or session tokens". Signing in here stores your own
> account's tokens on this computer for your own sessions only. An Anthropic API key is the
> supported alternative.
>
> This sign-in is separate from your Claude Code login, which stays untouched.
> Choose "I agree" to confirm this is your own account, for your own use.

Follow the browser instructions. The sign-in listens for the browser
reply on this computer only. Over SSH or without a display, use the
printed instructions. `--no-browser` prevents opening a browser for you.

### ChatGPT account: personal use

> Sign in with your ChatGPT account for your own, personal use.
>
> charmer is an independent tool, not affiliated with OpenAI. This sign-in stores your own
> account's tokens on this computer for your own sessions only; your plan's limits apply. OpenAI
> has not published terms for this use.
>
> This sign-in is separate from any other ChatGPT or Codex login on this computer, which stays
> untouched.
> Choose "I agree" to confirm this is your own account, for your own use.

Follow the device sign-in instructions. Only enter the code on the
provider's page for the sign-in you started. Return to the terminal and
wait for charmer to check that an account record was saved.

### Sign out

Press **x** on the account provider and confirm **Sign out**, or use
`charmer providers sign-out chatgpt` or `charmer providers sign-out claude`.
This disconnects **all** of charmer's sign-ins for that account type.
It doesn't sign you out of other applications or revoke access at the
provider.

charmer moves the local records out of `~/.local/share/charmer/auth/`
into a dated `auth.signed-out.*` folder next to it. These backups still
contain secrets. Keep them private, including after uninstalling.

## API keys

On a provider row, press Enter to connect, or **e** to change a key.
You can instead run `charmer providers set-key mistral`, for example.
Enter the value at the hidden prompt. `--from-file FILE` reads one key
value, **not** a list of assignments. Setting or removing a key and
signing in or out require terminal input and output outside Claude Code.

By default, keys go in `~/.config/charmer/secrets/provider-keys.env`.
To use a different file, open **Settings** with **o** and set **Key
file** to an absolute path or a path starting with `~/`. Save with
**Ctrl-S**. This changes the file charmer uses; it doesn't move keys.
Restart a running gateway between turns after changing files.

- Use a private regular file owned by you, not a link. Use UTF-8 and
  one `NAME=value` per line, with the names listed below. Don't repeat
  a name. Blank lines and lines starting with `#` are fine.
- Values can contain letters, digits and `. _ ~ + / = @ : -`, without
  spaces. A matching pair of single or double quotes is optional. The
  file is not a shell script. charmer doesn't expand variables.
- Press **x** on a provider using a key to remove it, or run
  `charmer providers rm-key mistral`. This edits the selected file,
  including an external one. Any provider using the same key name loses
  that key. To revoke the key, also use the provider's own controls.

### Account or key

Anthropic and OpenAI start in account mode. In the provider details,
choose **Use an API key instead**, then connect with the key. To switch
back choose **Use the account instead**. From the terminal, for example:

```sh
charmer providers use openai key
charmer providers set-key openai
```

`charmer providers use openai account` selects the saved account again.
Use `anthropic` instead of `openai` for Claude. Switching doesn't delete
either credential. The choice applies to the whole provider, including
agents in other sessions, not just your next launch. Check billing and
model access before switching.

## Built-in providers

These are the API key endpoints and default key names for 3.0.0.
Account sign-ins use the provider's account service instead.

| ID | API base URL | Key name |
|---|---|---|
| `anthropic` | `https://api.anthropic.com` | `PLATFORM_ANTHROPIC_API_KEY` |
| `openai` | `https://api.openai.com/v1` | `PLATFORM_OPENAI_API_KEY` |
| `deepseek` | `https://api.deepseek.com/anthropic` | `DEEPSEEK_CLAUDE_API_KEY` |
| `kimi` | `https://api.kimi.com/coding` | `KIMI_CLAUDE_API_KEY` |
| `meta` | `https://api.meta.ai` | `META_CLAUDE_API_KEY` |
| `qwen` | `https://token-plan.ap-southeast-1.maas.aliyuncs.com/apps/anthropic` | `QWEN_CLAUDE_API_KEY` |
| `openrouter` | `https://openrouter.ai/api` | `OPENROUTER_CLAUDE_API_KEY` |
| `mistral` | `https://api.mistral.ai/v1` | `MISTRAL_API_KEY` |

### Differences to watch for

- **Anthropic:** Haiku can run as an agent, not as the lead. A Claude
  subscription and Anthropic API credit are separate.
- **OpenAI:** `astra` requests GPT-6.3 Astra. If it isn't available to
  your account, choose `astra-6.2` explicitly. A model on the public
  list isn't necessarily enabled for your plan.
- **DeepSeek:** forcing a particular tool in thinking mode can return
  HTTP 400. Let the model choose the tool.
- **Kimi:** use a Kimi for Coding key here, not a Moonshot platform key.
  The gateway removes the `thinking` field. Without an effort Kimi uses
  `max`.
- **Meta:** the Messages endpoint doesn't offer `max` as a choice. Ember
  and Wonder can use it when no effort is sent. Tool definitions need
  every property listed as required.
- **Qwen:** this is the Token Plan endpoint. It has no model list. Qwen
  4 Max treats `medium` as `high` and `max` as `xhigh`; choose from the
  [listed efforts](models-and-profiles.md#model-table).
- **OpenRouter:** requests go through OpenRouter to a model provider.
  The model behind a moving name can change. Unsupported efforts can be
  mapped to other levels without notice.
- **Mistral AI:** the gateway uses the OpenAI-compatible chat endpoint.
  Choose from the levels for the particular model; Large and Flash
  don't have the same choices.

### Live checks for 3.0.0

The table tracks checks with a real provider for this release. It is
separate from local connection status, model listings and tests with a
simulated provider. A successful check would not guarantee access on a
different account or with another API key.

| Provider | Model key | Result |
|---|---|---|
| Anthropic | `fable` | not yet checked live |
| Anthropic | `opus` | not yet checked live |
| Anthropic | `sonnet` | not yet checked live |
| Anthropic | `haiku` | not yet checked live |
| OpenAI | `astra` | not yet checked live |
| OpenAI | `astra-6.2` | not yet checked live |
| OpenAI | `sol` | not yet checked live |
| OpenAI | `luna` | not yet checked live |
| DeepSeek | `deepseek-flash` | not yet checked live |
| Kimi | `kimi-code` | not yet checked live |
| Meta | `muse` | not yet checked live |
| Meta | `muse-spark` | not yet checked live |
| Meta | `muse-ember` | not yet checked live |
| Qwen | `qwen-max` | not yet checked live |
| Qwen | `qwen-flash` | not yet checked live |
| Mistral AI | `mistral-flash` | not yet checked live |
| Mistral AI | `mistral-nano` | not yet checked live |
| Mistral AI | `mistral-large` | not yet checked live |
| OpenRouter | `or-opus` | not yet checked live |
| OpenRouter | `or-astra` | not yet checked live |
| OpenRouter | `or-gpt` | not yet checked live |
| OpenRouter | `or-gemini` | not yet checked live |
| OpenRouter | `or-gemini-carbon` | not yet checked live |
| OpenRouter | `or-gemini-neon` | not yet checked live |
| OpenRouter | `or-grok` | not yet checked live |
| OpenRouter | `or-kimi` | not yet checked live |
| OpenRouter | `or-deepseek` | not yet checked live |

## Your own server

On a **provider** row press **n**. A preset fills in the address and API
type, not the list of models. Review the URL, set the key if needed and
save with **Ctrl-S**. If you don't see your provider, choose **Own
endpoint**.

| Presets | API type |
|---|---|
| Cerebras, Google Gemini, Groq, xAI | OpenAI chat completions, with a key |
| Moonshot AI, Alibaba Cloud Model Studio, Novita AI, Vercel AI Gateway, Z.ai | Anthropic Messages, with a key |
| Ollama, LM Studio, llama.cpp, vLLM | OpenAI chat completions, local without a key by default |

For your own endpoint:

- Give it a short ID: lowercase letters, digits and hyphens, starting
  with a letter, up to 41 characters. **Name** is the display label.
- Choose `openai` for Chat Completions or `anthropic` for Messages. Set
  the base URL, including the API prefix, not the final request path.
  Set **Family** for [review choices](models-and-profiles.md#reviewers),
  or leave it `unknown`.
- Use HTTPS with any key. Key names have 3–64 uppercase letters, digits
  or underscores, start with a letter and cannot start with `CLAUDE_`,
  `ANTHROPIC_` or `CHARMER_`. Only `openai` can go without a key.
- HTTP is limited to keyless local servers: loopback, private addresses,
  single-label names or names ending in `.lan`, `.local`, `.home.arpa`
  or `.internal`. Don't include a password, query or fragment. Don't
  use the gateway port. Only connect to a server you trust.

Open the connected provider's details and choose **Add model**. Enter
the exact model ID your server accepts. Check the input limit and
whether it can lead. To do this from the terminal, for a local server
that serves `example-chat` with 131,072 input tokens:

```console
$ charmer providers add lab --kind openai --url http://localhost:8000/v1 --name Lab --family local
$ charmer models add lab example-chat --as lab-chat --name Example --context 131072
Added lab-chat
```

Use **d** on the card to choose `lab-chat`. Adding the server doesn't
install or start it. See [adding models](models-and-profiles.md#add-a-model)
for other options.

Press **e** to edit your provider. Press **x** and choose **Remove
provider** to remove it and its models. Stored keys stay. On the command
line, remove your models first, then use `charmer providers rm lab`.
Update profiles that still refer to those models.
