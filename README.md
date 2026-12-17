# Seconder

Seconder is a Linux terminal app for getting a second opinion on one task. One agent writes an answer. Each reviewer sees the same draft and gives a verdict with a check you can run. Reviewers do not see one another's feedback.

**The default pair is Codex and Claude.** Codex answers automatically. You take the review request to Claude and bring the reply back. For a fully automatic review, choose Codex and a local Ollama model, or two different local Ollama models.

## Install and start

This guide covers [0.1.0a5](https://github.com/tethrio/seconder-cli/tree/732e221e817e89955adcd6a4f7a8faf84369eb5e). Use Linux with Git and Python 3.11 or later. You'll need the Python `venv` module and pip.

```sh
git clone https://github.com/tethrio/seconder-cli.git
cd seconder-cli
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
seconder --version
seconder
```

The first launch opens `New session`. Press `Esc` at the provider list to return to the shell. Once you've saved a session, `seconder` opens `Sessions`. Press `N` to start another one.

In a new shell, run `. .venv/bin/activate` from the checkout again. You can then change to the Git project whose diff you want to inspect.

To try the CLI without signing in or sending anything, run this preview. It prints the agents and the minimum prompt size.

```sh
question="A Modbus function accepts counts 1 through 125 inclusive. Which four boundary inputs should its unit test cover, and what should happen for each?"
seconder ask "$question" --agent codex --agent manual:claude --plan
```

## Choose how to get replies

Run `seconder signin` to open the provider picker without starting a task. You can also press `S` in `Sessions`. Sign in through the provider's own client or website. Never put passwords or API keys in a model label.

| Selection | How it works | What you need |
|---|---|---|
| Codex | Automatic through the [Codex CLI](https://developers.openai.com/codex/cli/). The default uses the client's model and low effort. | Install the CLI and sign in with a ChatGPT plan. The bundled model list can include models outside your plan. |
| Ollama | Automatic on this computer. Seconder turns thinking off. | Run [Ollama](https://ollama.com/) on `127.0.0.1:11434` with local GGUF models installed. Choose distinct models by tag. No sign-in is needed. |
| Browser providers such as Claude or Gemini | Manual. Seconder can open the site. You send the request and import the JSON reply. | Sign in and select the actual model and effort in the provider's app. Seconder saves your labels as reminders and cannot verify that login. |
| Other provider | Manual. Use your own client. | Enter a provider and model label, then follow the same [reply steps](#bring-back-a-manual-reply). |

The **ChatGPT** website entry uses manual replies. Choose **Codex** for automatic requests through your ChatGPT plan.

<details>
<summary>All 17 browser options</summary>

ChatGPT, Claude, Gemini, Grok, Microsoft Copilot, GitHub Copilot, Perplexity, DeepSeek, Mistral Vibe, Qwen, Kimi, Meta AI, Z.ai, Poe, OpenRouter, HuggingChat and `You.com`.

</details>

## Run your first review

```mermaid
flowchart TD
    A[Select author and reviewers] --> B[Sign in and choose models]
    B --> C[Review the question and recipients]
    C --> D{Next agent}
    D -->|Codex or local Ollama| E[Seconder requests the reply]
    D -->|Manual| F[Copy the request and import the JSON reply]
    E --> G{More agents?}
    F --> G
    G -->|Yes| D
    G -->|No| H[Read the verdicts and run the suggested checks]
```

1. Run `seconder`. If you see saved sessions, press `N`. The provider list starts with Codex as author and Claude as reviewer.
2. Keep that pair or press `Backspace` to clear the list. Choose two to six agents. Move with `↑` and `↓`. Press `Space` or click a row to toggle it. The first selection writes the answer. Press `A` to make the current row the author. Press `Enter` to continue.
3. Follow each provider's setup screen. For a browser provider, open the website or choose `Use my signed-in client`. Choose a model for each participant and an effort level where available.
4. Type a question in the box at the bottom. Press `Enter` to check the recipients and attachments. Press `Esc` to edit, or type `Y` and press `Enter` to save and begin. Automatic calls can use your plan allowance.
5. Follow the steps below whenever Seconder pauses for a manual reply. Read each objection and test the proposed answer. For the example above, the function should reject 0 and 126 and accept 1 and 125.

You can select each online provider once per session. For an all-local review, clear the default pair and select Ollama. Select the second Ollama row that appears, then choose two different installed models during setup.

### Bring back a manual reply

When the conversation says `Waiting for` a provider, the action keys are already active.

1. Press `C` to copy the request. If the clipboard is unavailable, open the request file shown in the conversation.
2. Check what you're sharing. Paste the entire request into the selected app and attach any listed images separately. Ask for the requested JSON with the exact `request_id`.
3. Return to Seconder and press `R`. Use your terminal's text paste shortcut to paste the JSON without Markdown fences, or enter a path to the reply file. Press `Enter`, then `Y` and `Enter` to continue.
4. Repeat for each manual participant. Each request has its own ID. If a reply doesn't match, check that it belongs to the current request. A matching ID cannot prove who wrote the reply.

### Continue a session

| Command | What opens |
|---|---|
| `seconder sessions` | A list of saved sessions and IDs, printed in the terminal |
| `seconder sessions --search timer` | Sessions with `timer` in the title. You can also search by ID. |
| `seconder resume` | The interactive session picker |
| `seconder -c` or `seconder resume --last` | The most recently updated session |
| `seconder resume ID` | The session with that ID or unique prefix |
| `seconder resume --last --show` | The latest transcript, printed without opening the interface |

Opening a session makes no model requests. If a run stopped, press `R` to retry and confirm when prompted. Seconder keeps completed replies. After a review, type a follow-up in the bottom box. By default it includes the previous question and replies. Press `Shift+Tab` to send the new question alone. Reattach any images you need.

### Terminal controls

While typing a follow-up, press `Esc` to open `Actions`. Press `F` to return to the draft. If Seconder is waiting for a reply or retry, use the action keys directly.

| Where | Keys | Action |
|---|---|---|
| Sessions | `↑` `↓`, `Enter`, `/` | Move, open a session or search by title or ID |
| Sessions or conversation | `Ctrl+O` | Open the full transcript |
| Conversation | `PgUp`, `PgDn` | Scroll above the input box without losing the draft |
| Question | `Ctrl+J`, `Ctrl+U` | Insert a line break or clear the text |
| Question | `Ctrl+V`, `Ctrl+R` | Paste a PNG or JPEG image or remove the last attachment |
| Actions | `S`, `U` | Open sign-in for a participant or view plan usage |
| Actions | `E`, `B`, `Q` | Rename, return to Sessions or quit |
| Sessions or Actions | `D` | Inspect the current project's staged and unstaged Git changes |
| Transcript or diff | `PgUp`, `PgDn`, `g`, `G` | Scroll a page or jump to the start or end |
| Transcript or diff | `/`, `N`, `Q` | Search, find the next match or return |
| Conversation, transcript or diff | Drag over text | Copy the selection. The footer shows the character count. |

The diff viewer keeps changes local. Seconder cannot apply edits or run suggested checks.

For clipboard access, install `wl-clipboard` on Wayland or `xclip` on X11. Mouse selection and shortcuts depend on terminal support. You can attach up to four images of 5 MiB each. Choose models that support images. The prompt byte budget excludes image data. Check screenshots for private information before sending.

### Usage and privacy

`seconder usage` checks the Codex plan through its official client. In `Actions`, `U` refreshes Codex usage when available. Browser quotas stay unknown unless you enter a percentage and optional local reset time for that session. The app warns at 80% and pauses when a pending participant reaches 100%. Check the provider before retrying. Seconder never switches accounts automatically or buys credits.

Interactive sessions save transcripts and attachments in `$XDG_STATE_HOME/seconder/sessions`, normally `~/.local/state/seconder/sessions`. The files are private to your OS account and unencrypted. Close the app before deleting a session directory by ID.

## One-off commands

The examples below use the `question` variable from the [preview](#install-and-start). Run them in the same shell. Unlike an interactive session, `seconder ask` accepts at most one manual participant. It keeps no entry in the session list. Use `--save` for a separate report.

For the boundary example, add `--require 126` to stop before review if the draft omits 126. A matching number alone cannot prove the answer is correct.

### Ask Codex and get a manual second opinion

Skip the login command if you already signed in through Codex. `seconder status` checks only Codex. The last command sends the task to Codex and pauses for your manual review with exit code 6.

```sh
seconder login codex
seconder status
seconder ask "$question" --agent codex --agent manual:claude --handoff review
```

Open `review/request.txt` and check what it contains. Share only that file with a reviewer you trust. If you choose Claude, open your own client and sign in there. Ask for the requested JSON, including the exact `request_id`, and save the reply as `reply.json` without Markdown fences. Keep `review/state.json` private.

```sh
seconder ask "$question" --agent codex --agent manual:claude --handoff review \
  --reply reply.json --save first.json
```

This restores the first answer without calling Codex again. Keep the same task and agent order. Use a new handoff directory for each new task. A matching request ID helps catch a reply from a different task. It cannot prove who wrote it.

You can put the manual participant first. In that case, resuming sends the imported answer to the automatic reviewers you selected. Review their billing and data policies before sharing a reply.

If you used 0.1.0a1, replace `--agent claude` with `--agent manual:claude --handoff DIR`. Seconder does not start Claude Code or check Claude sign-in. The label after `manual:` is for your records.

### Use local models

With [Ollama](https://ollama.com/) running locally, use exact tags from `ollama list`. This example needs both models installed.

```sh
seconder ask "$question" --agent ollama:qwen2.5-coder:3b --agent ollama:qwen2.5-coder:1.5b
```

### Reuse an answer

If you saved a Codex answer in `first.json`, ask two local models to check it. This skips the Codex request. Use only your own trusted reports. Seconder checks that the task, first agent and file contents match. It cannot authenticate a saved answer.

```sh
seconder ask "$question" --reuse first.json --agent codex \
  --agent ollama:qwen2.5-coder:1.5b --agent ollama:qwen2.5-coder:3b
```

### Finish an interrupted review

Save the first run. If the last reviewer hits a limit, repeat the command with `--resume` once that reviewer is available again.

```sh
seconder ask "$question" --agent codex --agent ollama:qwen2.5-coder:1.5b \
  --agent ollama:qwen2.5-coder:3b --save run.json

seconder ask "$question" --agent codex --agent ollama:qwen2.5-coder:1.5b \
  --agent ollama:qwen2.5-coder:3b --resume run.json --save continued.json
```

If the first two replies passed validation, only the third agent gets a request. If all three finished, Seconder shows the saved result offline. Add `--plan` to preview the remaining work. Each saved objection still counts.

Use your own reports from version 0.1.0a3 or later. Keep the question, files, agent order, required terms and prompt mode the same. You can append reviewers. A checksum catches accidental changes. Anyone who can edit the report can also replace the checksum.

Use `--resume` with automatic agents and no `--if-disputed` option. For a manual handoff, use `--reply`. To ask for fresh reviews of a saved draft, use `--reuse`.

### Send less text

Try `--compact` with automatic agents. It shortens the instructions and lists identical file contents once when that saves space. Each copy keeps its filename and points to the original in `same_content_as`. The input size limit still applies to the files you select.

Shorter prompts can change the answers. Run the proposed checks even if every reviewer agrees.

## Control the work

- Repeat `--agent` for two to six agents. Each reviewer receives the same draft without the other critiques. Different labels can still refer to related models.
- Add `--if-disputed ollama:qwen2.5-coder:3b` to a two-agent run to request a third opinion only after a reviewer disagrees or is unsure. An extra vote never erases an objection.
- Use `--task-file` instead of a positional question to keep it out of shell history. Each `--file` adds a whole text file to every request. Include only material each provider may receive.
- Repeat `--require TERM` for known requirements such as a function name. Seconder checks each whole term locally, with exact capitalization. Missing terms stop the run before review. Terms appear in saved reports.
- Set `--budget-bytes` to cap the combined task prompts, including the draft sent to reviewers. The default is 48,000 bytes. Each Ollama prompt has a 6,000-byte limit. The preview shows a minimum because the length of a new draft is unknown. Seconder checks the required reviews again once it has the draft. Use `--timeout` to set the time limit in seconds.
- Use `--json` for standard output or `--save FILE` for a new private report. Reports include model replies, which may repeat your input. Existing files stay untouched.

The prompt budget counts the request text Seconder prepares, including its instructions. It excludes the separate output schema and provider overhead. The CLI prints token counts when available. Manual usage is unknown. Reuse and conditional reviews can avoid entire requests. Seconder can use more tokens than calling the same clients directly.

## Read the result of `seconder ask`

| Outcome | Exit | Meaning |
|---|---:|---|
| `agreement` | 0 | All reviewers agreed. Run the proposed checks yourself. |
| `waiting_for_reply` | 6 | Inspect the private request and resume with the matching JSON reply. |
| `needs_review` | 5 | A term was missing or a reviewer objected or was unsure. |
| `incomplete` | 4 | A request, validation or budget check stopped the run. Inspect any saved replies. |
| Invalid input | 2 | Check the arguments and file paths. |

Seconder launches trusted clients in temporary directories. It requests read-only Codex execution with the shell tool and web search disabled. Client software and managed settings can affect behavior. These settings do not provide operating system isolation. Use trusted inputs. Provider retention policies apply.

## Develop

From the checkout with the virtual environment active, run the offline suite.

```sh
python -m unittest discover -s tests -v
```

The tests use simulated provider responses and run without subscription access.

[MIT license](LICENSE) · Tethrio Technologies
