# Seconder

Give one task to two or more AI agents. The first writes an answer. Each reviewer sees that answer and the same evidence, then gives a verdict and a concrete check. You see where they disagree.

This Linux CLI is an early release. It works with Codex, Claude Code and installed Ollama models. It prints advice and leaves decisions to you. It has no command to apply patches or run model suggestions.

```mermaid
flowchart LR
    Q[Task and selected files] --> A[First answer]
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
```

## Try a question

Run this preview before signing in. It makes no provider requests.

```sh
question="A Modbus function accepts counts 1 through 125 inclusive. Which four boundary inputs should its unit test cover, and what should happen for each?"
seconder ask "$question" --agent codex --agent claude --plan
```

The function should reject 0 and 126, and accept 1 and 125. In one test, two small models agreed on an answer that included 124 and missed 126. Add `--require 126` to catch that omission before calling a reviewer. A matching number alone cannot prove the answer is correct.

### Use two accounts

Install the official [Codex CLI](https://developers.openai.com/codex/cli/) and [Claude Code](https://code.claude.com/docs/en/quickstart). Each person signs in through the provider's own client. Skip the login commands for clients you already use.

```sh
seconder login codex
seconder login claude
seconder status
seconder ask "$question" --agent codex --agent claude --save first.json
```

Seconder checks for plan sign-ins. It does not ask for your password or copy login tokens. Check your plan limits and billing settings before use. During release testing, Codex answered and Claude Code reached its weekly limit. A complete two-provider run still needs confirmation.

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

## Control the work

- Repeat `--agent` for two to six agents. Each reviewer receives the same draft without the other critiques. Different labels can still refer to related models.
- Add `--if-disputed ollama:qwen2.5-coder:3b` to a two-account run to request a third opinion only after a reviewer disagrees or is unsure. An extra vote never erases an objection.
- Use `--task-file` instead of a positional question to keep it out of shell history. Each `--file` adds a whole text file to every request. Include only material each provider may receive.
- Repeat `--require TERM` for known requirements such as a function name. Seconder checks each whole term locally, with exact capitalization. Missing terms stop the run before review. Terms appear in saved reports.
- Set `--budget-bytes` to cap the combined task prompts, including the draft sent to reviewers. The default is 48,000 bytes. Each Ollama prompt has a 6,000-byte limit. Seconder stops before exceeding a cap. Use `--timeout` to set the time limit in seconds.
- Use `--json` for standard output or `--save FILE` for a new private report. Reports include model replies, which may repeat your input. Existing files stay untouched.

Prompt bytes exclude provider instructions and schemas. The CLI prints each provider's token counts when available. Cache accounting differs between providers. Reuse and conditional reviews can avoid entire requests. A team can still use more tokens than a single model.

## Read the result

| Outcome | Exit | Meaning |
|---|---:|---|
| `agreement` | 0 | All reviewers agreed. Run the proposed checks yourself. |
| `needs_review` | 5 | A term was missing or a reviewer objected or was unsure. |
| `incomplete` | 4 | A request, validation or budget check stopped the run. Inspect any saved replies. |
| Invalid input | 2 | Check the arguments and file paths. |

Seconder launches trusted clients in temporary directories. It requests read-only Codex execution with the shell tool and web search disabled. Claude Code runs in safe mode with an empty tool list. Client software and managed settings can affect behavior. These settings do not provide operating system isolation. Use trusted inputs. Provider retention policies apply.

## Develop

```sh
python -m unittest discover -s tests -v
```

The tests use simulated provider responses and run without subscription access.

[MIT license](LICENSE) · Tethrio Technologies
