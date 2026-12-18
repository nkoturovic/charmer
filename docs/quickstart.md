# Your first session

After [installing charmer](install.md), open a terminal in the project
you want to work on. Start outside Claude Code. Run `charmer`.

The first screen is the **launch card**. It shows what Enter will do.
On a fresh installation, Enter takes you through the missing steps
before it can launch a session. If you've used 2.6.1, read the
[import notice](update.md#what-gets-imported) first.

## Get Claude Code

Press **Enter**. charmer offers to copy a matching Claude Code executable
it found on your computer or download one from `downloads.claude.ai`.
Choose **Use copy** or **Download**. Use Tab to move between buttons,
Enter to choose, or Esc to cancel.

charmer 3.0.0 needs Claude Code 2.1.352. It checks the size and checksum,
then saves the copy in its own folder. Your `claude` command stays where
it is. If you already have the file elsewhere, you can also use
[the local installation steps](install.md#install-from-local-files).

## Connect one provider

Press **c**, or press **Enter** when the card offers to connect.
In **Providers and models**, move with the arrow keys and press Enter
on a provider. Pick one of these paths:

- **API key.** For example, select Mistral AI and enter your key in the
  hidden field. For Anthropic or OpenAI, choose **Use an API key
  instead**, then open the row again to connect. API usage can be billed
  separately from a subscription.
- **Personal account.** Select Anthropic for Claude or OpenAI for
  ChatGPT. Choose **Connect**. Read the [personal-use terms](providers.md#accounts)
  before agreeing. Follow the sign-in instructions and return to charmer.
- **Your own server.** On a provider row, press **n**. Pick a preset or
  **Own endpoint**, then [add a model](providers.md#your-own-server).

Model rows appear under a connected provider. Connection means charmer
has a sign-in or key, or the server needs no key. It doesn't guarantee
that your plan includes every model.

Press **Esc** to go back to the card. By default charmer checks for new
models once a day. To turn that off, press **o**, change **Check for
models daily** to **off** with Space and save with **Ctrl-S**.

## Choose who does the work

The profile at the top names a set of model choices. **Tab** and
**Shift-Tab** change profiles. Start with `balanced` if it works with
your provider. Check the lead, each agent's provider and effort, and the
project folder before launching. A role marked **not bound** has no
agent in this session. You don't need to fill every role.

If you only want one model, press **d** for **Direct**. This also works
when none of the built-in profiles uses your server. Pick a lead and
use Left or Right to change effort. Direct leaves Claude Code's own
agents available.

Press **Enter** to launch from the card or Direct. The gateway starts
on your computer if needed. There is no service to install.

## Trust the session folder

On the first interactive launch, charmer may ask to open Claude Code
in `~/.local/state/charmer/scopes`. This folder holds the agent files
and the `/cm` command for your sessions. It is not your project.

1. Check that this is the folder you expect and that you trust its
   contents. Answer **y** to open Claude Code there.
2. In Claude Code, choose **Yes, I trust this folder** if you agree.
   Then type `/exit`. Don't start work in this temporary visit.
3. charmer checks the choice and continues in your **project**. Claude
   Code may ask about that project separately.

Claude Code records trust, not charmer. If you already trust the session
folder or one of its parents, you may not see the question. If you start
without the added folder, the agents and `/cm` won't load. Exit and
launch again to include it.

## Work and come back

In the project session, type `/cm` to see your lineup. Ask the lead to
do some work. If you switch models with `/model`, press **s** to keep
the choice in this session. Enter saves it for plain `claude` too.

When you're done, type `/exit`. From the same folder, `charmer -c`
continues your most recently used session. From anywhere, `charmer -r`
opens **Sessions**. Select a row and press Enter. charmer returns to the
project folder for you.

## Check your choice without starting a session

After setup, `charmer --profile balanced --print-launch` shows the
project folder and what charmer would run. For example, with Anthropic
and OpenAI connected, this part of the command shows which model leads:

```text
--model 'claude-opus-5-5[1m]' --effort ultracode
```

The card shows the agents as well. Check it again after connecting a
provider: a profile may now pick a different model for the same role.

## Find your way around

| On the card | Opens |
|---|---|
| `p` / `e` | [Profiles](models-and-profiles.md#profiles) / edit the current profile |
| `s` | [Sessions](sessions.md) |
| `c` | [Providers and models](providers.md) |
| `d` | Direct model choice |
| `h` | [Doctor](troubleshooting.md); press `g` there for the gateway |
| `o` | Settings |
| `u` when shown | [Update or go back](update.md) |
| `?` / Esc | Show all keys / leave the card |

Use `/` to filter a list. If you can't use the full screen, try
`charmer --line` after setup or use the [command line](cli.md).
For a launch that stops, run `charmer doctor` and follow the first
blocking finding's `fix:` line.
