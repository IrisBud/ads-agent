# Agents: one folder per AI company

The owner chooses which company's model runs their agent: Claude or Gemini today, and there is an
empty place for ChatGPT. Only the review itself (the tool loop with the model) differs between them.
Everything before it and after it is the same code:

```text
 shared ─────────────────────────────────────────┐   ┌─ the owner's choice ─┐   ┌─ shared ──────────────────────────┐
 pull ─► checks ─► facts + read-only tools + prompt ─►  agents/claude/        ─► policy ─► plan ─► dry run ─► owner OK
                                                    │  agents/gemini/        │          ─► apply ─► read back
                                                    │  agents/chatgpt/ (open)│
                                                    └────────────────────────┘
```

Each folder describes its company in `__init__.py`: name, key, default model, how to get a key. None
of that is anywhere else. How to add a company:
[the README in that folder](../src/ads_agent/agents/README.md).

| | Shared (`agents/base.py`, `agents/tools.py`, `llm/`) | `agents/claude/` | `agents/gemini/` |
|---|---|---|---|
| What | Facts, system prompt with the [skills](../skills/README.md), answer schema, the four read tools, call limit, policy | Anthropic's Python SDK: the Messages API **tool runner** | Google's **Agent Development Kit** (ADK 2.x): `LlmAgent` + `InMemoryRunner` |
| Library | always there | extra `claude` | extra `gemini` |
| Key | — | [Claude Console](https://platform.claude.com/keys/api-keys), or no key after `ant auth login` | [Google AI Studio](https://aistudio.google.com/apikey) |
| Default model | — | `claude-opus-5-5`, effort `high` | `gemini-3.8-flash` |
| Answer format | `RESPONSE_SCHEMA` / `ReviewAnswer` (kept equal by a test) | structured output (`output_config.format`) in the same request as the tools | `output_schema=ReviewAnswer`; on the Gemini API ADK delivers it through its own `set_model_response` tool, on Vertex AI natively |

Choose with `ads-agent setup --only model`, or set `"agent": {"provider": "gemini"}` in
`settings.json`. `ads-agent status` shows the current choice. Started with `start.command`, the
setup fetches the chosen library itself (`agents/library.py`); with pip, add the extra:
`pip install "ads-agent[claude]"`. Keys can also come from `ANTHROPIC_API_KEY`, and from
`GEMINI_API_KEY` or `GOOGLE_API_KEY`.

## The read-only tools (same for both)

The agent gets the run's facts in its first message. When a proposal depends on detail
the facts don't carry, it can call:

| Tool | Returns |
|---|---|
| `get_finding(finding_id)` | One finding with every number and id behind it |
| `get_campaign(campaign_id)` | Settings, both periods' numbers, keywords (highest cost first), negatives, sitelinks |
| `get_search_terms(campaign_id, limit)` | The searches that showed the campaign's ads, highest cost first (at most 50) |
| `check_page(url)` | A live check of one page: loads, status, redirect, problems |

Rules in code, whatever the model asks:

- Nothing writes. Changes only come out as proposals in the answer, and then go through
  the same policy check, dry run and owner approval as before.
- `check_page` loads only https pages on the hosts the business already links to (its
  ads, sitelinks and Business Profile), so a URL inside a search term or a page can't
  send the agent elsewhere. A check it makes is kept, so the policy can use it.
- At most `agent.max_tool_calls` calls a review (default 10); then every tool answers
  "limit reached, answer now". Each SDK's own turn limit is set just above that.
- With `max_tool_calls` 0 the agent gets no tools and hears of none: one request, one answer. The
  [exam](../exam/README.md) asks this way.

Each tool is a plain method with typed arguments and a Google-style docstring. The
SDKs build the tool schema from exactly that (`anthropic.beta_tool` and ADK's
`FunctionTool`), so there is one definition. Claude tool results must be text, so the
Claude folder sends the dict as JSON; ADK takes the dict as is.

## Why these SDKs (research, 2026-12-13)

The owner's rules: runs only on the owner's computer, open source, free services only,
use each company's latest way to build agents.

**Anthropic** offers three ways to build an agent:

| Option | What it is | Fit |
|---|---|---|
| **Messages API + tool runner** (`anthropic`, `client.beta.messages.tool_runner`) | The SDK runs the tool loop in your process over tools you define | ✅ Chosen: local, narrow tools, no extra binary |
| Claude Agent SDK (`claude-agent-sdk`) | Claude Code as a library: built-in file, shell and web tools, hooks, subagents | A coding harness; better for a later website-code agent. Its docs also say third-party apps must use API keys, not claude.ai logins |
| Managed Agents | Anthropic hosts the loop and a sandbox | ❌ Not local |

**Google** offers three as well:

| Option | What it is | Fit |
|---|---|---|
| **Agent Development Kit** (`google-adk` 2.x, GA since May 2026, Apache-2.0) | Framework for your own agent: Python functions as tools, `output_schema`, local runners | ✅ Chosen |
| Antigravity SDK (`google-antigravity` 0.1.x, alpha) | Antigravity's agent harness as a local library (bundled binary; file and shell tools; approval policies) | Alpha, and built for coding; better for a later website-code agent |
| Gemini API managed agents | Google hosts the agent | ❌ Not local |

The two chosen SDKs are the same kind of thing: each company's general way to build
your own agent with your own tools, running in your process. The two coding harnesses
(Claude Agent SDK, Antigravity SDK) are the same kind of thing too, which is why they
are the natural pair for a later agent that edits the website's code.

### Things to know

- **Gemini and structured answers.** With a Gemini API key (Google AI Studio), ADK can't
  send a response schema together with tools, so it adds a `set_model_response` tool
  and turns its call into the final answer. ADK's docs say this "may not work
  reliably". On Vertex AI the schema is sent natively. Either way the answer is JSON
  text, and every proposal goes through the same policy check.
- **Cost.** One review measured on 2026-12-13 read 79,883 tokens and wrote 13,928, in 5 turns:
  about $0.60 at the price of `claude-opus-5-5`, and $0.22 at the price of `gemini-3.8-flash`
  from January 2027. Claude has no free level. Gemini has one for this model, but on it Google
  uses the content to improve its products. The app works with no model at all (`--no-llm`:
  every check and finding, no summary or proposals).
- **The free level of Gemini is small.** In December 2026 it was 20 requests a day for
  `gemini-3.8-flash` and 20 for `gemini-3.6-flash`, and a busy signal counted as one. One review is
  about 5 requests. The small `gemini-3.5-flash-lite` took more than 160 in one morning. The newer
  `gemini-4-hydrogen` is free as well, `gemini-4-neon` and `gemini-4-carbon` are not. A Google AI Pro
  membership raises the limits on the AI Studio website, not those of a key.
- **A busy Gemini is asked again** (`agents/gemini/patient.py`): after 30 seconds, then after 1, 2 and 4
  minutes, or when Google says. A whole review waits ten minutes at most. When the questions for today
  are used up, it isn't asked again. Anthropic's library does the same for Claude by itself, within
  seconds.
- **Google's library waits forever by default.** So every request has a time limit of five minutes here.
- **A Claude key for a whole organization doesn't work here.** Such a key needs a workspace named
  in every request. The setup says so and asks for one whose Scope is a workspace.
- **A new Gemini key can need a minute** before Google accepts it.
- **Gemini model names change often.** Set `gemini.model` in `settings.json`; the
  default is a model Google marks stable.
- **Tested without network.** `tests/agents/contract.py` holds what every company's agent must do, and
  each company passes the same tests. On top of that, `test_gemini.py` runs the real ADK
  `InMemoryRunner` with a stand-in model for both answer paths, and `test_claude.py` runs the real
  `beta_tool` objects through a fake runner.

### Sources

- [ADK Python 2.0 release](https://github.com/google/adk-python/releases/tag/v2.0.0) and [ADK docs: LLM agents](https://adk.dev/agents/llm-agents/), [Python get started](https://adk.dev/get-started/python/)
- [Antigravity SDK overview](https://antigravity.google/docs/sdk/overview/), [Choosing a surface](https://antigravity.google/docs/learn/choosing-a-surface/), [Antigravity at I/O 2026](https://antigravity.google/blog/google-io-2026/)
- [Gemini models](https://aistudio.google.com/docs/models)
- [Claude Agent SDK overview](https://code.claude.com/docs/en/agent-sdk/overview), [Python SDK repo](https://github.com/anthropics/claude-agent-sdk-python)
- [Tool runner](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-runner)
