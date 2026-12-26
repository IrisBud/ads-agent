# One folder per AI company

The owner chooses whose AI model looks at their ads. What belongs to a company is in its folder here,
and nowhere else: how to reach its model, which key it needs, and how an owner gets one.

| Folder | Company | Works? |
|---|---|---|
| [`claude/`](claude/) | Anthropic | Yes |
| [`gemini/`](gemini/) | Google | Yes |
| [`chatgpt/`](chatgpt/) | OpenAI | **Open.** The place is ready, nobody has written the agent yet: [what is known so far](chatgpt/README.md) |

The files next to the folders are shared: `base.py` (what an agent gets and gives back), `tools.py`
(the read-only tools), `provider.py` (how a folder describes itself), `library.py` (fetches the
chosen company's library). Why these libraries and not others: [docs/agents.md](../../../docs/agents.md).

## Add a company

1. **Describe it** in `<name>/__init__.py`: a `PROVIDER` with its name, its key and its default model
   ([provider.py](provider.py) explains each field). Don't import the company's library in this
   file. It is read before the owner has chosen anyone.
2. **Write the agent** in `<name>/agent.py`, a class with two methods:
   - `check_access()` shows that the key works without spending anything, and returns the model's
     name.
   - `review(task)` gives the model `task.system`, `task.user` and the tools from
     `task.tools.functions()`, lets it look things up, and returns its answer in the form of
     `task.schema`. Without tools it is one plain question. The [exam](../../../exam/README.md) asks
     that way.

   Then let `build` in the `PROVIDER` make one. Without `build` the setup doesn't offer the company.
3. **List it** in `PROVIDERS` in [`__init__.py`](__init__.py). Add its library to `pyproject.toml` as an
   extra with the folder's name, and to `all`. Run `uv lock` and commit `uv.lock`.
4. **Test it** in `tests/agents/test_<name>.py`. Start from
   [contract.py](../../../tests/agents/contract.py): those tests say what every company's agent must do.
   They need no key and no internet.
5. **Ask the real one.** A stand-in accepts what the real company refuses. With a key,
   `ads-agent exam ai <name>` holds your agent against one that works.

The setup, the settings, the status and the page know the company from then on.

## What must hold

- **It runs on the owner's computer.** No service that runs the agent for us.
- **Only the chosen company gets the facts.** If its library reports to anyone else, or keeps a record
  of prompts somewhere, switch that off and test that it is off.
- **The model gets the tools in `tools.py` and nothing else.** No shell, no files, no web search.
- **Every question comes to an end.** Google's library waits forever for an answer unless it is told not
  to. Set a time limit, and test it.
- **A busy moment costs time, not the review.** When too many people ask at the same moment, ask again
  after a pause, and make each pause longer. Repeat the one request that failed, not the whole review. If
  it takes more than a few seconds, `task.say("…")` tells the owner why, and `task.say("")` that it goes on.
  Don't ask again when the questions for today are used up. Many companies have a library that does the
  asking for you: [Claude](claude/agent.py) leaves it to that, [Gemini](gemini/patient.py) couldn't.
- **Every error is one sentence that helps a shop owner.** No stack trace, and no blame on the key when
  the internet is down. Which class says what happened: `AuthError` for the key,
  `ModelUnavailableError` when there was no answer, `ModelOutputError` for an answer that can't be used.
