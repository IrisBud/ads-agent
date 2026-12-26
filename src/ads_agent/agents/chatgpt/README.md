# ChatGPT (OpenAI): open

The place is ready, the agent isn't written yet. Would you like to?
[Tell us first](https://github.com/Loganpxu/ads-agent/issues/new?template=feature_request.yml), so that
nobody does it twice. The steps are [one folder up](../README.md#add-a-company).

`__init__.py` already describes OpenAI. Missing are `agent.py`, `build` and `key_help` in the
`PROVIDER`, the extra `chatgpt` in `pyproject.toml`, and `tests/agents/test_chatgpt.py`.

## What is known about OpenAI's side

Read on December 24, 2026. Nothing of it has been tried, so look again before you build on it.

| What we need | What OpenAI has |
|---|---|
| A loop in our own process | The library [`openai-agents`](https://openai.github.io/openai-agents-python/) (0.30, MIT). In an import it is called `agents` |
| Tools from plain Python functions | [`function_tool`](https://openai.github.io/openai-agents-python/tools/), from the types and the docstring, like the other two libraries |
| An answer in a fixed form | `Agent(output_type=ReviewAnswer)` takes our pydantic class |
| An end after so many turns | `max_turns`, then `MaxTurnsExceeded` |
| What a review took | `result.context_wrapper.usage` with `input_tokens`, `output_tokens` and `requests` |
| A check of the key that costs nothing | `GET /v1/models/{model}` |
| Models and prices | [Models](https://developers.openai.com/api/docs/models), [prices](https://developers.openai.com/api/docs/pricing) |

**Switch tracing off.** Unless told otherwise, the library
[records prompts, answers and tool results on OpenAI's side](https://openai.github.io/openai-agents-python/tracing/).
`RunConfig(tracing_disabled=True)` stops that. A test has to make sure of it.

**A ChatGPT subscription isn't enough.** The owner needs an API key, which is paid for separately. The
setup has to say so before it asks for one.
