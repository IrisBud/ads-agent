## What and why

<!-- One or two sentences. Link the issue if there is one. -->

## Checklist

- [ ] `ruff check . && ruff format --check . && mypy && pytest` pass locally
- [ ] New checks or change types have tests (rules and exact operation JSON)
- [ ] A new AI company passes the tests in `tests/agents/contract.py`
- [ ] A new or changed skill passes `ads-agent skills check`, and it says above how you know
- [ ] The result of `ads-agent exam` is above, if a skill, the instructions or the default model changed
- [ ] Anything that writes to Google Ads still goes through the policy check, a dry run and a read-back
- [ ] No tokens, keys, customer ids or real account data in code, tests or docs
- [ ] `CHANGELOG.md` updated under *Unreleased*
