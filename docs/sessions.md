# Sessions

Start in your project folder. A charmer session remembers that folder,
the conversation to resume and your model choices. Claude Code keeps
the conversation itself.

## Start a session

| Command | What starts |
|---|---|
| `charmer` | The launch card. Check the lineup and press Enter. |
| `charmer --profile balanced` | A new session that follows the `balanced` profile |
| `charmer direct` | A picker for one lead, without `cm-*` agents |
| `charmer direct opus:high` | Opus as lead, with Claude Code's own agents available |
| `charmer direct astra:high --no-subagents` | Astra, with all agents and workflows off |

Use `--print-launch` to check your choice without starting the client or
saving a session. For example, `charmer --profile balanced --print-launch`
shows the folder and command, including the chosen lead. It doesn't
check that the provider will accept a request.

Pass Claude Code arguments after `--`. For example, this sends a prompt
and prints the answer instead of opening a conversation in the terminal:

```sh
charmer --profile balanced -- -p "What does this project do?"
```

Print mode skips the folder trust prompt. Set up your providers first.
Don't pass another `--model` or `--resume` after `--`; [charmer controls
those options](cli.md#launch).

## Resume or fork

Press **s** on the card or run `charmer -r`. Use `/` to filter the list,
Space to show only this folder and **v** to see both IDs and the lineup
for the next resume. Use **r** to give a session a memorable title.

| To… | On Sessions | From the terminal |
|---|---|---|
| Resume a session titled Example | Enter | `charmer -r Example` |
| Resume the most recent one in this folder | Space, select it, Enter | `charmer -c` |
| Use a different profile | `e` for next resume | `charmer -r Example --profile work` |
| Start a new conversation from that point | `n` | `charmer -r Example --fork` |

You can use a full charmer ID, a unique prefix of at least six characters,
an exact title or the current ID printed by Claude Code. If a name is
ambiguous, use the full charmer ID. Resume returns to the original
project folder. If it moved, restore it before resuming.

Exit a running session before resuming it. You can **fork** it while it
runs, from a separate terminal outside Claude Code. The copy gets its own
ID, model choices and future conversation. The parent doesn't change.
Both still use the same project files; a fork isn't a copy of the code.

A session following a profile picks from that profile again on resume.
`--profile` changes which profile it follows. If an old model is gone,
use the Sessions screen to choose a ready profile or another lead.

## Change the lineup with /cm

Type these in Claude Code, not in your shell:

| Request | Effect |
|---|---|
| `/cm` or `/cm show` | See the lineup, review choices and any next-resume notes |
| `/cm set implementer=sol:xhigh` | Give the implementer Sol at extra-high effort |
| `/cm unset implementer` | Remove that role from this session |
| `/cm set lead=opus:high` | Save Opus as lead for the next resume |
| `/cm profile balanced` | Follow the named profile again |

`set` and `unset` give this session its own lineup. They don't edit the
profile. Role names work with or without `cm-`.

For an agent change, **run `/reload-plugins` when prompted**, then start
fresh agents. Running agents keep their old model. Don't continue one
from the previous lineup expecting it to change. A model added or
connected since launch may not be available until you exit and resume.
Lead changes made with `/cm`, the window, workflows and Claude Code's own
agent options also wait for resume.

## Switch the lead now with /model

Open `/model`, choose a model and **press `s`**. This keeps the change
local to this session. charmer remembers the choice on resume while
it's available. **Enter also changes the default for plain `claude`.**
If that happened, follow the undo message or [restore your global model
setting](troubleshooting.md).

The picker offers connected leads that fit the current window. For some
models it also shows separate effort choices for the current lead. If a
smaller model isn't offered, resume with a profile that uses it instead.

## Context and compaction

The session window is the smaller of the lead's input limit and **Window
ceiling** in Settings (200,000–800,000, default 800,000). **Compact at**
defaults to 90%. Claude Code reserves room for output and compaction, so
an 800,000 window at 90% gives a trigger of 702,000, not 720,000.
The card shows both numbers. An agent with less context than the window
uses the shorter 200,000-token setting; a model below that may still run
out of room. A `[1m]` label doesn't override the actual limit.

## Forget a session

On Sessions press **x** and confirm. To clean up in bulk, use
`charmer sessions forget --ended --older-than 30d`. This removes charmer's
records and generated session files for stopped sessions last used more
than 30 days ago. It does **not** delete Claude Code conversations.
Running sessions cannot be forgotten. Nothing expires on its own.
