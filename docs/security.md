# Security and privacy

charmer is a local launcher, not a sandbox. It runs Claude Code and a
gateway as **your operating system user**. Decide which providers you
trust with your project and what tools you allow Claude Code to run.
A local gateway doesn't make requests to a remote model private from
that provider.

## Verify a release

The short installation command trusts the downloaded `install.sh`. The
script checks the bundle, not itself. To verify the script before running
it, start with an independently trusted copy of the release public key.

1. Get `allowed_signers` from a trusted checkout at
   `src/charmer/data/release-trust/allowed_signers` or a trusted existing
   installation under `install/current/lib/python3.15/site-packages/charmer/data/release-trust/`.
   The `release@charmer` Ed25519 key fingerprint is:

   ```text
   SHA256:LN8n9Tr21eijMbM7Sk7AdQs1FBaQg//dfCc0zeZHD1E
   ```

2. In a fresh folder, put that file and the release's `SHA256SUMS`,
   `SHA256SUMS.sshsig`, `install.sh`, `MANIFEST.json` and bundle for
   your platform. Don't run anything you've downloaded yet.
3. With `ssh-keygen` from OpenSSH 8.1 or newer, verify the exact bytes
   of the checksum list:

   ```sh
   ssh-keygen -Y verify -f allowed_signers -I release@charmer \
     -n charmer-release -s SHA256SUMS.sshsig < SHA256SUMS
   ```

4. Only if that succeeds, compare each file's SHA-256 with its entry in
   the signed list. On Linux, for example, for a folder with one bundle:

   ```sh
   sha256sum install.sh MANIFEST.json charmer-*.tar.gz
   ```

   On macOS use `shasum -a 256` in place of `sha256sum`. Check file names
   **and** hashes. Stop if an entry is missing or different. Read the
   installer before using [the local files](install.md#install-from-local-files).

The installer requires a valid signature when `ssh-keygen` supports the
check. Only when that support is missing can it use the bundle checksums
embedded in the installer, and only for its own version. A bad signature
never triggers this fallback. `charmer update` always requires signature
verification before installing. `--check` reads release information;
it isn't a signature check.

Claude Code isn't in the bundle. charmer checks its size and SHA-256
against the version recorded in the release before saving a copy. A
normal launch checks the executable and size; `charmer doctor` checks
the full hash again. Automatic and in-session client updates are off for
charmer's copy.

## Catalog updates

A model catalog can change provider addresses as well as models, effort
choices, profiles and the client version presented to OpenAI. It is data,
not a program, but changing an address changes where requests go.

The refresh checks the catalog with the release key, using the separate
`charmer-catalog` signature namespace. It accepts only a higher serial
number that lists your charmer major and minor version, such as `3.0`.
It stores `catalog.json` and `catalog.json.sshsig` in
`~/.local/state/charmer/`. Normal use checks the version and serial;
Doctor rechecks the saved signature. A local file changed by another
program running as you isn't protected by a signature check on every use.

## Private files

Keep these files out of source control, chat, screenshots and support
requests. They can contain usable credentials in plain text.

| Location | Contents |
|---|---|
| `~/.config/charmer/secrets/provider-keys.env` or the configured **Key file** | Provider API keys |
| `~/.config/charmer/api-key` | Token for the local gateway, not a provider API key |
| `~/.config/charmer/gateway.json` | Gateway configuration, including the token and keys in use |
| `~/.local/share/charmer/auth/` | Account sign-ins, including refresh credentials |
| `~/.local/share/charmer/auth.signed-out.*` | Backups moved aside on sign-out |
| `~/.config/charmer/config.yaml` and previous key files after a 2.x upgrade | Old gateway configuration and credentials |

charmer creates private directories and files for these data. Use mode
`0700` for private folders and `0600` for key files. Keep backups just as
private. If a key has leaked, revoke it at the provider; deleting a local
copy isn't enough.

`charmer.json` holds settings, addresses and key **names**, not API key
values. Session records and generated files under `~/.local/state/charmer`
can identify your projects, titles, models and providers. Claude Code
stores its own history. A [gateway log](gateway.md#logs) can include
account file names and provider messages, even when keys are masked.

## Network requests

| When | Destination and contents |
|---|---|
| Install or check for updates | GitHub release files for `nkoturovic/charmer`. Release checks use the latest manifest. Downloads may go to GitHub's asset hosts. No provider credentials. |
| Get the Claude Code copy | `downloads.claude.ai` for the chosen version and platform if a matching local copy isn't available. |
| Sign in or refresh an account | The gateway contacts the account provider. Claude sign-in uses a loopback callback. ChatGPT uses device sign-in. |
| Start the gateway | CLIProxyAPI also tries a Grok version lookup at `registry.npmjs.org/@xai-official/grok` and an Antigravity updater manifest. Neither carries provider credentials. These can happen even with only local models. |
| Work in a session | Claude Code sends model requests to the gateway. It forwards prompts, conversation context, tool descriptions and results to the selected provider using your account or key. An aggregator may forward them to another provider. |
| Refresh model lists | The requests below. No chat prompt is sent. |

A [daily check](models-and-profiles.md#daily-check) can start in the
background during interactive use. It checks for a release and for
`catalog.json` and its signature on the project's `catalog` branch at
`raw.githubusercontent.com`. It also checks connected providers:

| Provider | Model list | Credential for this check |
|---|---|---|
| Anthropic or OpenAI, including key mode | Public `router-for-me/models` registry on `raw.githubusercontent.com` | None; not an account access check |
| DeepSeek | `https://api.deepseek.com/models` | DeepSeek key |
| Kimi | `https://api.kimi.com/coding/v1/models` | Kimi key |
| Meta | `https://api.meta.ai/v1/models` | Meta key |
| Mistral AI | `https://api.mistral.ai/v1/models` | Mistral key |
| OpenRouter | `https://openrouter.ai/api/v1/models` | None |
| Qwen Token Plan | No list | None |
| Your own provider | Configured list URL or the base URL plus `/models` | Its key when the list requires one |

Turn off **Check for models daily** in Settings to stop the background
check. A manual refresh still makes these requests. Disabling the check
does not disable gateway startup requests, sign-in refreshes, Claude
Code's own connections, tools or provider-side changes to moving names.

## What the local protections cover

- The gateway listens over plain HTTP on `127.0.0.1`. The token controls
  access. charmer checks for its own gateway process before sending the
  token. Don't forward the port or expose it on a network.
- Sessions use a local key helper. charmer removes provider credentials
  and inherited `*_API_KEY` variables from the launch environment. The
  **Keep variables** setting can retain unrelated API key variables;
  don't keep secrets you don't want a tool to inherit.
- Claude Code's Read tool is denied access to charmer's configuration,
  data and configured key file. The session can read its own lineup.
  These tool rules are **not** operating system isolation. A shell or
  another program running as you can still read your files and token.
- Set keys and sign in yourself, outside Claude Code. Keep control of
  your terminal, project settings, hooks and any programs you run.

## Limits to keep in mind

The gateway can follow provider redirects using its HTTP client's rules.
It connects to your own endpoint as configured; address checks when you
add it don't guarantee where a host name will resolve later. A keyless
HTTP server on a private network still gets unencrypted project content.
charmer's own model-list requests don't follow redirects.

Provider error text can pass through as sent. Review it before sharing.
An interrupted credential refresh or a machine failure during a save
can require signing in again. Version 3 doesn't hold a stop or update
because of an earlier failed save.

## Report a problem

For a security issue, use [GitHub's private reporting form](https://github.com/nkoturovic/charmer/security/advisories/new).
Include your version, platform and steps to reproduce with dummy data.
Never include real credentials, conversations or raw gateway logs.
