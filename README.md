# Seconder

Give one task to two or more AI agents. The first writes an answer. Each reviewer sees that answer and the same evidence, then gives a verdict and a concrete check. You see where they disagree.

This Linux terminal app is an early release. It can call Codex and installed Ollama models. For other providers, you bring the replies back by hand. Seconder shows suggestions and local Git changes. It cannot edit your project or run model suggestions.

```mermaid
flowchart LR
    S[New session] --> P[Select providers in order]
    P --> L[Sign in and choose models]
    L --> Q[Confirm question and images]
    Q --> A[First answer]
    A --> B[Reviewer 1]
    A --> C[Reviewer 2]
    B --> D{All agree?}
    C --> D
    D -->|Yes| E[Verify the proposed checks]
    D -->|No or unsure| F[Inspect each objection]
    F --> G[Optional extra reviewer]
```

## Install

Use Linux and Python 3.11 or later. Install the provider clients you want to use.

```sh
git clone https://github.com/tethrio/seconder-cli.git
cd seconder-cli
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
seconder
```

## Start in the terminal

Use the arrow keys to highlight a provider. Click a row or press Space to select it. The first selection writes the answer. The other selections review it. Press `A` to make the highlighted provider the author. Backspace clears the list.

Press Enter to accept the default pair of Codex and Claude or to continue with your own selection. For a local pair, clear the list and select Ollama. A second Ollama row appears so you can choose a different model. Press `N` in the session list to start another session.

Run `seconder signin` to open the provider picker without starting a task. You can also press `S` in the session list. Models from the same provider share its login. During setup, choose the model and effort from the menus that follow. Sign in only through the official client or website.

| Provider | Sign-in and model selection | How the answer gets back |
|---|---|---|
| Codex | Use the official CLI and your ChatGPT account. The default uses the client's model and low effort. The bundled list can include models outside your plan. | Automatic |
| Browser providers | Open the provider's website or use your signed-in client. Select the model and effort there. The labels in Seconder are reminders. | Copy the request with `C`. Paste it into the provider, attach any listed images and get the JSON reply. Press `R` and paste JSON or enter a reply file path in the bottom box. |
| Ollama | Pick an installed model by tag. Thinking is off. | Automatic, on your computer |

Browser options include ChatGPT, Claude, Gemini, Grok, Microsoft Copilot, GitHub Copilot, Perplexity, DeepSeek, Mistral Vibe, Qwen, Kimi, Meta AI, Z.ai, Poe, OpenRouter, HuggingChat and `You.com`. For an unlisted service, select Other provider and use your own client. No passwords or API keys belong in the model label.

Type in the box at the bottom. Press Enter to review who will receive the question. Type `Y` and press Enter to save the session and begin. Esc returns to your draft. Each manual participant gets a separate request ID. Seconder checks the reply against that ID. It cannot verify the user's account or model choice in another app.

### Come back to a session

```sh
seconder sessions
seconder sessions --search timer
seconder resume
seconder resume --last
seconder resume --last --show
```

You can also use `seconder -c` or `seconder resume ID`. Opening a saved session makes no provider requests. Press `R` to continue interrupted work. Seconder keeps completed replies.

After a review, type your follow-up directly below the conversation. Shift+Tab toggles whether to include the last question and its replies. Attach images again if needed. Press Esc to open the actions below. When a session is waiting for a reply or retry, the action keys are already active.

| Where | Keys | Action |
|---|---|---|
| Sessions | ↑ ↓, Enter, / | Select, open or search by title or ID |
| Conversation | Ctrl+O, PgUp, PgDn | Open the transcript or scroll above the input box |
| Actions | S, U | Open sign-in for a selected model or view usage |
| Actions | E, B, Q | Rename the session, return to the list or quit |
| Sessions or actions | D | Inspect staged and unstaged changes in the current Git project. The viewer keeps the diff local. |
| Transcript or diff | PgUp, PgDn, g, G | Scroll a page or jump to the start or end |
| Transcript or diff | /, N, Q | Find text, jump to the next match or return |
| Conversation, transcript or diff | Drag with the mouse | Copy selected text. The footer shows the character count. |
| Question | Ctrl+J, Ctrl+U | Insert a line break or clear the text |
| Question | Ctrl+V, Ctrl+R | Paste a PNG or JPEG from the clipboard or remove the last attachment |

Use a terminal with mouse reporting and install `wl-clipboard` on Wayland or `xclip` on X11. Shortcuts depend on what your terminal passes through. You can attach up to four images, 5 MiB each. Choose models that support images. The prompt byte budget excludes image data. Check screenshots for private information before sending.

### Usage and privacy

`seconder usage` checks the Codex plan through its official client. In the actions menu, `U` refreshes Codex and lets you record a provider's percentage used and optional local reset time. Manual readings apply to that session. Unknown means the app has no current reading. It warns at 80% and pauses at 100%. Check the provider before continuing. The app never switches accounts automatically or buys credits.

Interactive sessions save transcripts and attachments in `$XDG_STATE_HOME/seconder/sessions`, normally `~/.local/state/seconder/sessions`. The files are private to your OS account and unencrypted. Close the app before deleting a session directory by ID. One-off `ask` commands stay outside the session list. Use `--save` for a separate report.

## Try a question

Run this preview before signing in. It makes no provider requests.

```sh
question="A Modbus function accepts counts 1 through 125 inclusive. Which four boundary inputs should its unit test cover, and what should happen for each?"
seconder ask "$question" --agent codex --agent manual:claude --plan
```

The function should reject 0 and 126, and accept 1 and 125. In one test, two small models agreed on an answer that included 124 and missed 126. Add `--require 126` to catch that omission before calling a reviewer. A matching number alone cannot prove the answer is correct.

### Ask Codex and get a manual second opinion

Use the official [Codex CLI](https://developers.openai.com/codex/cli/) with your own ChatGPT account. Skip the login command if you already signed in. This example sends the task to Codex and pauses with exit code 6.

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

**Upgrading from 0.1.0a1**. Replace `--agent claude` with `--agent manual:claude --handoff DIR`. Seconder no longer starts Claude Code or checks Claude sign-in. The label after `manual:` is for your records. It never selects a program.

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

Use `--resume` with a fixed list of automatic agents. For a manual handoff, use `--reply`. To ask for fresh reviews of a saved draft, use `--reuse`.

### Send less text

Try `--compact` with automatic agents. It shortens the instructions and lists identical file contents once when that saves space. Each copy keeps its filename and points to the original in `same_content_as`. The input size limit still applies to the files you select.

Shorter prompts can change the answers. In a small arithmetic test, a local reviewer accepted all four deliberately wrong answers with both standard and compact prompts. Keep independent checks for results that matter.

## Control the work

- Repeat `--agent` for two to six agents. Each reviewer receives the same draft without the other critiques. Different labels can still refer to related models.
- Add `--if-disputed ollama:qwen2.5-coder:3b` to a two-agent run to request a third opinion only after a reviewer disagrees or is unsure. An extra vote never erases an objection.
- Use `--task-file` instead of a positional question to keep it out of shell history. Each `--file` adds a whole text file to every request. Include only material each provider may receive.
- Repeat `--require TERM` for known requirements such as a function name. Seconder checks each whole term locally, with exact capitalization. Missing terms stop the run before review. Terms appear in saved reports.
- Set `--budget-bytes` to cap the combined task prompts, including the draft sent to reviewers. The default is 48,000 bytes. Each Ollama prompt has a 6,000-byte limit. Seconder checks that all required reviews fit before sending the first one. Use `--timeout` to set the time limit in seconds.
- Use `--json` for standard output or `--save FILE` for a new private report. Reports include model replies, which may repeat your input. Existing files stay untouched.

Prompt bytes exclude provider instructions and schemas. The CLI prints each provider's token counts when available. Cache accounting differs between providers. Reuse and conditional reviews can avoid entire requests. Manual usage is unknown. Restored calls show historical counts. Seconder can use more tokens than calling the same clients directly.

## Read the result

| Outcome | Exit | Meaning |
|---|---:|---|
| `agreement` | 0 | All reviewers agreed. Run the proposed checks yourself. |
| `waiting_for_reply` | 6 | Inspect the private request and resume with the matching JSON reply. |
| `needs_review` | 5 | A term was missing or a reviewer objected or was unsure. |
| `incomplete` | 4 | A request, validation or budget check stopped the run. Inspect any saved replies. |
| Invalid input | 2 | Check the arguments and file paths. |

Seconder launches trusted clients in temporary directories. It requests read-only Codex execution with the shell tool and web search disabled. Client software and managed settings can affect behavior. These settings do not provide operating system isolation. Use trusted inputs. Provider retention policies apply.

## Develop

```sh
python -m unittest discover -s tests -v
```

The tests use simulated provider responses and run without subscription access.

[MIT license](LICENSE) · Tethrio Technologies
