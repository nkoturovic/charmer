# Troubleshooting

Start in the affected project folder. Press **h** on the launch card or
run `charmer doctor` in a terminal. Read the first blocking finding and
its `fix:` line. After making a change, press **u** in Doctor or run it
again. Fix the cause before changing other settings.

- **Ready:** no blocking or attention findings.
- **Attention:** check the warning. A launch may still work.
- **Blocked:** at least one check needs action. Other profiles or a
  direct launch might still work, depending on the finding.

For example, on a computer without a connected provider you may see this
part of the report:

```text
Providers
  ✗ No provider connected.
    fix: connect one in Providers and models
  ✗ No connected lead model.
    fix: connect a lead model in Providers and models
Profiles
  ✗ No usable default profile.
    fix: charmer profile default NAME
```

Start by connecting one provider, not by changing every profile. If
it's your own server, add a model that can lead. Check Doctor again
before changing the default.

## Find a symptom

Commands in the table run in a terminal outside Claude Code. Commands
starting with `/` run inside the conversation. Wait for requests to finish
before restarting a gateway or changing provider access.

| Symptom | What to check or do next |
|---|---|
| `charmer` not found after installation | Open a new terminal. If `~/.local/bin/charmer` exists, [add its folder to your search path](install.md#install-the-latest-release). |
| An earlier version still opens | Check `charmer --version`. Check the order of directories on your search path; put the installer's `~/.local/bin` first. |
| The installer won't replace a launcher | A different file is already at that path. Check who owns it and move it aside only if it's yours to replace. |
| Unsupported Linux or Windows drive | Use a supported glibc system. In WSL 2, use a Linux home, not a folder under `/mnt/c`. See [requirements](install.md#check-your-system). |
| Not enough disk space | Free at least 600 MB for Doctor's space check. An update also needs room for downloads and the unpacked release. |
| Claude Code is missing or did not verify | Run `charmer claude`. It checks for a matching local file before offering a download. |
| The local Claude Code file fails its checksum | Check the version **and** platform. Use an unmodified executable, not a shell launcher or an archive. [Local install](install.md#install-from-local-files). |
| `The transfer failed` | Check the connection, proxy and trusted certificates. If `SSL_CERT_FILE` or `SSL_CERT_DIR` is set, make sure it points to a usable certificate store. |
| Invalid signature or checksum | Stop. Get a fresh, matching set of [signed files](security.md#verify-a-release). Don't turn off the check. |
| A folder or file isn't private | Use a real folder or file owned by you. Remove access for other users. Check the key file too, including an external one. |
| The card doesn't fit | Make the window at least 80 columns by 24 rows. Press `?` for keys that don't fit on the bottom row. |
| Only a line prompt appears | Check that input and output are terminals, `TERM` names your terminal and `CHARMER_LINE` isn't `1`. Use the [CLI](cli.md) if needed. |
| `a launch needs a target` | For piped input or print mode, specify `--profile NAME`, `direct MODEL` or `-r SESSION`. |
| The card shows the wrong folder | Exit the card and reopen it in the project. A resumed session always uses its recorded folder. |
| The card says Blocked even with a connected provider | The displayed profile may not use that provider. Press `d` to pick one of its leads or `p` to change profiles. |
| No usable default profile | In Profiles, select one with a connected lead and press Space. For a custom server, first copy a profile and set its lead. |
| An agent says `not bound` | That role has no model or no connected choice. Press `e` on the card to choose a model or `c` to connect the provider. |
| Same-family review warning | The author and reviewer use the same model family. Pick a reviewer from a different family if you need an independent check. |
| A profile has an unknown model or effort | Check **every** entry in each preference list against `charmer models list`. Replace stale choices. |
| `haiku cannot lead a session` | Choose another lead. Haiku is an agent model. See the [model table](models-and-profiles.md#model-table). |
| `charmer sets --model` | Put the model in a profile or use `charmer direct`, not a Claude Code flag after `--`. |
| Setting a key or signing in needs a terminal | Run it yourself outside Claude Code, with terminal input and output. Don't pipe the key. Use the hidden field or `--from-file`. |
| Sign-in port busy | Finish or cancel the other sign-in before trying again. Over SSH, try the sign-in command with `--no-browser`. |
| Sign-in finished but no account was saved | Complete the provider's browser or device flow and wait for it to return. Check `charmer providers list`. |
| Saved key but Anthropic or OpenAI still wants an account | Open the provider's details and select **Use an API key instead**. [Account or key](providers.md#account-or-key). |
| Invalid or duplicate key file entry | Check the line number locally. Use one `NAME=value` per line. Keep only one assignment per name. Never paste the file in chat. |
| Provider says unauthorized or `401` | Check whether it uses an account or a key. Reconnect that provider. For a gateway token rejection, see the separate row below. |
| Provider says payment required, `402` or rate limited, `429` | Check the provider's billing and limits. Wait for the limit to reset or choose another provider. |
| Connected, but the provider rejects one model | Check that exact ID against your plan. For GPT-6.3 Astra, try `astra-6.2` if 6.3 isn't enabled. |
| Provider returns `400` on a tool call | Check the [provider notes](providers.md#differences-to-watch-for), particularly forced tool choice on DeepSeek and required properties on Meta. |
| No models under a newly added server | Open its details and choose **Add model**. A preset sets an address; it doesn't install a model or start a server. |
| No new models after the first check | The first list establishes a baseline. Add a known ID yourself or check again when the provider releases another model. |
| Model list unavailable | Check the provider address and key, then run `charmer models refresh`. Not every provider publishes a list. |
| Account model not in the list | Refresh. The public list may lag the provider. Adding a model doesn't grant access to it. |
| Saved catalog signature couldn't be verified | Check `ssh-keygen` and the [catalog files](security.md#catalog-updates). Don't use a suspect catalog; get a trusted copy before continuing. |
| A model changed without an update | Check whether the ID is [floating](models-and-profiles.md#following-a-moving-model). A provider can move the name even while a session runs. |
| A role uses the old model after `/cm` | Type `/reload-plugins`, then start a fresh agent. Already-running agents keep their model. |
| A change says it applies at next resume | Exit and run `charmer -r`. A new lead or a model added after launch can require a fresh client. |
| No `/cm` or no charmer agents | Exit and repeat the [folder trust step](quickstart.md#trust-the-session-folder). Don't choose to start without the added folder. |
| A project agent uses a charmer name | Rename the conflicting agent in the project's `.claude/agents/` directory, then relaunch. |
| Claude settings override the gateway or hooks | Review your own `~/.claude/settings.json` for a base URL, credentials, `apiKeyHelper` or `disableAllHooks`. Remove only settings you no longer need. |
| A managed policy overrides charmer | Ask your administrator whether the policy permits these models and hooks. Don't try to override organizational policy. |
| A lead is missing from `/model` | Its context may be too small for this session. Use `charmer -r SESSION --profile NAME` with that lead. |
| Plain `claude` starts on a charmer model | Restore your previous `model` setting in `~/.claude/settings.json`, or remove the added field. Next time press **s** in `/model`. |
| A prompt is too long | Compact the conversation or use a model with a larger input limit. Check [context and compaction](sessions.md#context-and-compaction). |
| `no session in this folder` | Use `charmer -r` to see sessions across all folders. |
| Several sessions match | Use the full ID from `charmer sessions list`. Titles need not be unique. |
| A session is running | Return to that terminal and exit before resuming. For a separate conversation, [fork instead](sessions.md#resume-or-fork). |
| Session folder not found on resume | Restore the original project directory at the recorded path. Claude Code files conversations by project. |
| A session lost its profile or lead | Press `s`, select it, then `e` to choose a profile for its next resume. |
| Gateway stopped before launch | Normal. It starts when needed. Use `charmer gateway status` to check the address. |
| A different program uses the port | Pick a [free gateway port](gateway.md#port-and-proxy) in Settings. Don't stop an unidentified process. |
| A proxy may receive local requests | Add `127.0.0.1,localhost,::1` to the proxy bypass list (`NO_PROXY` and, if set, `no_proxy`). |
| Gateway rejected its token, `401` | Run `charmer gateway restart` between turns. If Doctor says the token is missing or invalid, use `charmer gateway restart --new-token`. |
| Gateway configuration out of date or models missing | Restart the gateway between turns, then check Doctor again. |
| Gateway exits or starts repeatedly | Check `charmer gateway logs -n 20`. Fix the reported cause, then use `charmer gateway start`. |
| An update left the old gateway running | Expected. Between turns run `charmer gateway restart` and check status. |
| 2.6.1 holds the update | Keep the gateway running. Follow [the 2.6.1 recovery steps](update.md#if-261-holds-the-update). |
| The session was started by charmer 2 | Exit it and use `charmer -r` after [switching gateways](update.md#switching-gateways). |
| No previous version installed | Rollback needs a retained version. See [go back one release](update.md#go-back-one-release). |

## Narrow down a launch problem

To check a profile without opening Claude Code, use `--print-launch`.
For example, on a fresh setup this command stops before any request:

```console
$ charmer direct mistral-flash --print-launch
charmer: Mistral AI (mistral) is not connected
  fix: charmer providers set-key mistral
```

If you expected to use Mistral, connect it. If you meant to use another
provider, go back to the model picker and choose that provider's model.
You don't need a key for every provider in the list.

If a direct preview works but the profile preview fails, check
`charmer profile show` for a missing model or a misspelled effort. If
both previews work but a turn fails, check `charmer gateway status` and
Doctor. A preview doesn't start the gateway, verify the client file or
check your provider's billing or permissions.

## Known limits

- A ready model isn't a live test. A listing can succeed without using
  your account or proving that a prompt, a long input or a particular
  tool call will work. Only try a real request if you're prepared to
  send its contents and pay any applicable cost.
- A profile's preference list selects a model at launch. It doesn't
  switch providers when one refuses a turn. Provider limits and the
  models behind moving names can change independently of charmer.
- When context limits differ, the lead sets the session window. A small
  agent can still overflow before the client compacts. Choose a larger
  model for tasks that need the whole conversation.
- Session status comes from processes visible to your user. A session
  record is not a transcript or a backup of your project. Forgetting a
  record does not erase the conversation from Claude Code.
- A gateway interrupted during an account refresh may require a fresh
  sign-in. A provider error can contain private information.

## If you still need help

Include the version, operating system, what you tried and the shortest
relevant part of `charmer doctor`. Review it first for paths, session
names or other identifying details. Don't send keys, sign-in files,
transcripts, full environment listings or raw logs. For a security
problem use [private reporting](security.md#report-a-problem).
