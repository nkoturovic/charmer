# Models and profiles

A **model key** is the name you use in charmer, such as `sol`. The
provider may know the model by a different ID, such as `gpt-6.2-sol`.
Use the key in profiles, in `charmer direct` and in `/cm`. Use the
provider's ID when **adding** a model.

On the card press **c** to see connected providers and their models.
Enter on a model shows its key, provider ID, input limit and default
effort. To include disconnected models, run `charmer models list`.
`ready` means the provider is connected, not that it has accepted a
request. See [providers and live checks](providers.md#live-checks-for-300).

## Model table

These are the models supplied with 3.0.0. For the current list on your
computer, including models you've added, use `charmer models list --json`.
**Input** is the limit in tokens used to plan a session. The [session
window](sessions.md#context-and-compaction) can be smaller. All except
`haiku` can lead. **Moves** means the provider can change which model
answers to that ID.

| Key | Provider | Provider ID | Input | Efforts (default in bold) | Moves |
|---|---|---|---:|---|---|
| `fable` | Anthropic | `claude-fable-5-2` | 1,000,000 | low medium **high** xhigh max | No |
| `opus` | Anthropic | `claude-opus-5-5` | 1,000,000 | low medium **high** xhigh max | No |
| `sonnet` | Anthropic | `claude-sonnet-5-5` | 1,000,000 | low medium **high** xhigh max | No |
| `haiku` | Anthropic | `claude-haiku-5-5` | 1,000,000 | low **medium** high xhigh max | No |
| `astra` | OpenAI | `gpt-6.3-astra` | 922,000 | low medium **high** xhigh max | No |
| `astra-6.2` | OpenAI | `gpt-6.2-astra` | 872,000 | low medium **high** xhigh max | No |
| `sol` | OpenAI | `gpt-6.2-sol` | 872,000 | low medium **high** xhigh max | No |
| `luna` | OpenAI | `gpt-6-luna` | 872,000 | low medium high xhigh **max** | No |
| `deepseek-flash` | DeepSeek | `deepseek-flash` | 1,000,000 | low **high** max | Yes |
| `kimi-code` | Kimi | `kimi-for-coding` | 1,000,000 | low high **max** | Yes |
| `muse` | Meta | `muse-wonder-1.0` | 1,000,000 | low medium high **xhigh** | No |
| `muse-spark` | Meta | `muse-spark-1.3` | 1,000,000 | low medium **high** xhigh | No |
| `muse-ember` | Meta | `muse-ember-1.1` | 1,000,000 | low medium **high** xhigh | No |
| `qwen-max` | Qwen | `qwen4-max` | 983,616 | low **high** xhigh | No |
| `qwen-flash` | Qwen | `qwen3.8-flash` | 983,616 | low medium **xhigh** | No |
| `mistral-flash` | Mistral AI | `mistral-5-flash` | 1,000,000 | low **high** max | Yes |
| `mistral-nano` | Mistral AI | `mistral-5-nano` | 1,000,000 | low **high** max | Yes |
| `mistral-large` | Mistral AI | `mistral-large-latest` | 1,000,000 | low medium **high** | Yes |
| `or-opus` | OpenRouter | `~anthropic/claude-opus-latest` | 1,000,000 | high **xhigh** | Yes |
| `or-astra` | OpenRouter | `~openai/gpt-astra-latest` | 1,000,000 | low medium **high** xhigh max | Yes |
| `or-gpt` | OpenRouter | `~openai/gpt-sol-latest` | 1,000,000 | low medium **high** xhigh max | Yes |
| `or-gemini` | OpenRouter | `~google/gemini-hydrogen-latest` | 1,000,000 | low medium **high** xhigh | Yes |
| `or-gemini-carbon` | OpenRouter | `~google/gemini-carbon-latest` | 1,000,000 | low medium **high** | Yes |
| `or-gemini-neon` | OpenRouter | `~google/gemini-neon-latest` | 1,000,000 | low medium **high** xhigh | Yes |
| `or-grok` | OpenRouter | `~x-ai/grok-latest` | 500,000 | **high** xhigh | Yes |
| `or-kimi` | OpenRouter | `~moonshotai/kimi-pro-latest` | 770,000 | low **high** xhigh max | Yes |
| `or-deepseek` | OpenRouter | `~deepseek/deepseek-flash-latest` | 1,000,000 | **high** xhigh | Yes |

GPT-6.3 Astra's total window is 1,050,000 tokens. The table uses its
922,000-token input allowance, not the total or a client default.
The old key `muse-contributor` now means `muse-ember`.

## Effort

In the model picker, highlight a model and use Left or Right to change
effort. In a command, add `:EFFORT` to the key, as in `sol:xhigh`. Omitting it uses the
bold choice above. Higher effort can cost more and take longer.

- The lead can also use `ultracode`, a Claude Code option, not a
  provider effort. It isn't available to agents. With workflows off,
  charmer passes `xhigh` to Claude Code instead.
- For OpenAI account models and providers using the Messages API other
  than Anthropic itself, the gateway sends the selected effort. For
  `ultracode` on those models it sends the model's default effort.
- Anthropic uses Claude Code's effort setting. For OpenAI-compatible
  chat servers, the gateway maps the client's request to a level the
  model offers. A model can also have no effort choices.

## Following a moving model

A model marked **floating** uses a name the provider moves. For example,
`or-gpt` follows OpenRouter's latest Sol. You do not need to edit a
profile. Even a running session can get the newer model on its **next
request**. Turning off daily checks does not freeze a provider's alias.

Where a listing gives the current target, the Providers screen shows it.
Otherwise it shows the moving name. When a check detects a change, look
for the old and new names on the card. To use a specific version, add
its exact ID if the provider still serves it.

## Daily check

By default, using charmer interactively can start a background check
once per UTC day. It looks for a release, a signed model catalog and
changes in connected providers' model lists. It doesn't send a prompt
or install a new charmer release. See [the requests and credentials
used](security.md#network-requests).

- To disable it, press **o** on the card, turn **Check for models
  daily** off and press **Ctrl-S**. The setting is `auto_refresh`.
- To check now, press **u** in Providers and models or run
  `charmer models refresh`. This works even with daily checks off.
- The **first** successful list for a provider establishes what's already
  there. It doesn't mark every model as new. On later checks charmer
  flags previously unseen IDs you haven't added. `charmer models new`
  shows additions from the latest check. An empty result is normal.
- A missing or failed list doesn't stop you using known models. Look in
  the provider's details for errors. You can add a model by ID even if
  it didn't appear under **new**.

## Add a model

On the card press **c**. Select a **new** model and press Enter. Check
its proposed key, context and effort levels. Choose **Add** to accept,
**Edit** to correct them first or **Cancel** to leave it out.

To add by ID instead, open the connected provider and choose **Add
model**, or press **n** on one of its model rows. Copy the exact ID from
the provider, including any vendor prefix. On the command line use
`charmer models add PROVIDER ID`. For a full example see [your own
server](providers.md#your-own-server).

Check values against the provider's documentation. When a list lacks an
input limit, charmer tries a similar built-in model or uses 200,000.
It can also borrow a provider's effort levels. These are suggestions,
not measurements. The default is `high` if offered, otherwise the middle
choice. A lead needs at least 100,000 input tokens.

For Claude and OpenAI models, the gateway also needs an entry in its
model list. Refresh before adding a newly announced ID. An account may
still need access or a newer client version from a catalog update.

After adding a model, choose it in Direct or in a profile. A running
session may need to be resumed before it can use the new model.
On your own model row **e** edits and **x** removes. Built-in models
can't be removed. Replace references in your profiles before removing a
model, including references in preference lists.

## Signed catalog updates

A refresh can install a newer catalog for your version of charmer
without changing the program. The catalog can change models, endpoints,
profile defaults and the client version reported to OpenAI. It uses the
[same signing key as a release](security.md#catalog-updates).

A change to the model behind a key takes effect when the gateway next
loads the new configuration. Check Doctor if a running gateway still
offers the older list. If a built-in model now covers the same provider
and ID as a model you added, your key points to the built-in one.

## Profiles

A profile chooses one lead, up to nine agent roles and options for
Claude Code's own agents. The supplied profiles are marked **seed** on
the Profiles screen. Their actual choices depend on your connections.

| Profile | First choices |
|---|---|
| `balanced` | Opus leads, Sol explores and writes, Luna handles small edits |
| `max` | Fable leads, Astra handles harder changes, Opus handles strong reviews |
| `economy` | Sonnet or Sol leads; lower-cost models on frequent tasks |
| `claude` | Anthropic only, with Opus leading |
| `openai` | OpenAI only, with Astra leading |
| `openrouter` | OpenRouter only, with Opus leading and Gemini and Grok reviewing |
| `direct` | One lead and Claude Code's own agents, no `cm-*` roles |

The card tries your preferred profile first. If its lead isn't available,
it tries `balanced`, `claude`, `openai`, `openrouter` and `economy` in
that order. If you only have a custom model, try **d** or make a profile
with that lead and set it as the default.

### Edit a profile

1. Press **p** on the card. Select a starting profile. Press **n** to
   copy it. **e** opens the editor and asks for a copy name first if
   the profile is built in.
2. Press Enter on the lead or a role. Choose a connected model, adjust
   effort and press Enter. Press **x** in an agent picker to leave the
   role empty. Enter on an option cycles its values.
3. Press **Ctrl-S** to save. In Profiles, Space sets the default; Enter
   returns your choice to the card. Use **r** to rename your profile or
   **x** to remove it.

Use **Ctrl-G** in the editor to edit JSON in `$EDITOR` (default `vi`),
then save the profile with Ctrl-S. In particular, a role can have a list
of choices instead of a single model.

When a profile leaves the native agent options unset, `cm-explorer`
replaces Explore if a model is available for it. Plan stays on. The
native general-purpose agent is off when any `cm-*` agent is available,
otherwise on. Workflows default to native; an unnamed workflow agent
uses the lead's model. You can change these choices in the editor.
**Compact at** overrides the global percentage for this profile.

### Preference lists

For example, start with `direct`, choose Opus or Astra for the lead and
add an implementer and a reviewer:

```console
$ charmer profile copy direct work
$ charmer profile set work lead=opus:high,astra:high implementer=sol:xhigh reviewer=sonnet:high
Saved work
$ charmer profile default work
work
```

Each role uses the **first connected** entry in its own list. With only
OpenAI connected, Astra leads and Sol writes; the Sonnet reviewer stays
unbound. If Opus is connected but rejects a turn, charmer does **not**
retry it on Astra. All names and efforts in the list must be valid.

`charmer profile show work` shows saved choices, not the result of
picking from the lists. Use the card for that. A profile change affects
new sessions and sessions following that name on their next resume.
Renaming or removing a profile can leave a session without its profile;
choose another one on [resume](sessions.md#resume-or-fork).

### Agent roles

| Role | Job |
|---|---|
| `cm-explorer` | Find and summarize facts without editing |
| `cm-analyst`, `cm-analyst-strong` | Compare options and investigate causes |
| `cm-designer` | Review an interface or documentation structure |
| `cm-implementer-light`, `cm-implementer`, `cm-implementer-strong` | Make changes in separate worktrees |
| `cm-reviewer`, `cm-reviewer-strong` | Review and report without editing |

### Reviewers

The lineup suggests a reviewer for each author. It prefers a different
known model family, not just a different provider. For instance, Opus
through OpenRouter and Opus through Anthropic are the same family.

Among eligible reviewers, normal changes by the regular implementer use
the regular reviewer first. The lead, strong implementer and high-stakes
changes prefer the strong reviewer. Routine light edits use their own
check. The card notes same-family or unknown-family reviews. These are
instructions for the lead, not automatic review jobs. **Review rounds**
in Settings sets the suggested limit from 1 to 4 (default 2).
