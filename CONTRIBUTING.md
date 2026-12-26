# Contributing

Thanks for helping. Three places are made for you to add to:

- **What you know about running ads.** No programming needed: [skills/README.md](skills/README.md).
- **A made-up shop** that shows whether a skill or another AI helps. No programming needed either:
  [exam/README.md](exam/README.md).
- **Another AI company.** ChatGPT is open: [src/ads_agent/agents/README.md](src/ads_agent/agents/README.md).

The rest of this page is about code. ads-agent changes real ad accounts, so the bar is: **every
write is narrow, checked by code, dry-run first and read back after.**

## Set up

```bash
git clone https://github.com/Loganpxu/ads-agent.git
cd ads-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## Before you open a pull request

```bash
ruff check . && ruff format --check .   # lint and format
mypy                                    # types (strict on src/)
pytest --cov                            # all offline; coverage must stay above 85%
```

CI runs the same commands on Python 3.11, 3.12 and 3.13.

Changed a dependency in `pyproject.toml`? Run [`uv lock`](https://docs.astral.sh/uv/) and commit
`uv.lock`: `start.command` installs exactly what is in it. To raise the version of uv, change
`UV_VERSION` and `UV_INSTALLER_SHA256` in `start.command` together, after reading the new installer.

`.venv/bin/ads-agent start` shows the page. Set `ADS_AGENT_HOME` to an empty folder to see it like
a new owner, without touching your own setup.

## How the code is organized

Read [docs/architecture.md](docs/architecture.md) first. In short:

- `connectors/` only talk to services; `analysis/` only finds things; `memory/` remembers changes
  and judges them; `changes/` is the only package that writes to Google Ads; `agents/` is the only
  package that calls a model.
- What belongs to one AI company is in that company's folder in `agents/`, and nowhere else. What
  the model knows about ads is in `skills/` at the top, not in the code.
- One module per check (`analysis/checks/`) and per change type (`changes/actions/`).
- Names say what a thing is: `search_terms.py` checks search terms, `pause_keyword.py`
  pauses a keyword.

## Rules for new code

- **Tests run offline.** Use the fakes in `tests/fakes.py`; never call a real API from a test.
- **No real account data** anywhere: no customer ids, tokens, emails or business names
  in code, tests, docs or fixtures. Use `example.com` and the factories in `tests/factories.py`.
- **Skills are general.** What goes into `skills/` must hold for other shops too: no numbers, budgets or
  results of a real one. The shops in `exam/` are made up, down to the name.
- **Changed what the model is told** (`llm/prompts.py`), or its default model? Tests can't say whether the
  suggestions got better. Run `ads-agent exam` before and after, and put both results in the pull request.
- **A new change type** needs tests for each rule that blocks it and for its exact
  operation JSON, plus a section in [docs/change-types.md](docs/change-types.md).
- **No removals and no money from the model.** A change type that deletes something, or
  lets the model set budgets or bids, won't be merged.
- Errors the user can act on are `AdsAgentError` subclasses with a message that says
  what to do next. No automatic retries of writes.
- **Write for a shop owner.** Short sentences, everyday words, one next step. No stack traces, no
  error codes alone, and no word of Google's without an explanation.
- Keep `cli.py` thin: logic goes in `pipeline.py` or below.

## Commits and pull requests

- What you add is shared under the project's [MIT license](LICENSE).
- Your name and email in a commit are public for good. GitHub can
  [hide your email](https://docs.github.com/en/account-and-profile/how-tos/email-preferences/setting-your-commit-email-address).
- Small, focused pull requests with a clear title (`Add check for low-quality-score keywords`).
- Add a line to `CHANGELOG.md` under *Unreleased*.
- Fill in the pull request checklist.
