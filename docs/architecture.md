# Architecture

ads-agent is a **Google Ads tool that an agent runs**, not a chat bot with tools. The
workflow is fixed in code; the model runs once per review, for the two things code
can't do well: explain the numbers in plain words, and judge which findings deserve a
change. The owner picks the model's company; only that one step differs between them
([agents.md](agents.md)). What the model knows about running ads is text that anyone can add to
([skills](../skills/README.md)).

## Principles

1. **Code is exact, the model gives judgment.** Every number, id and rule is computed
   by code. The model reads a compact table of facts, may look closer with four
   read-only tools, and answers in a fixed JSON schema.
2. **JSON through the official APIs, not the UI.** Reads are GAQL queries
   (`googleAds:search`), writes are `MutateOperation` JSON (`googleAds:mutate`). No
   screen-clicking: faster, cheaper, testable, and unaffected by UI redesigns.
3. **Nothing changes without the owner.** Every change is dry-run with Google first
   (`validateOnly: true`), shown to the owner, applied only on a yes, then read back.
4. **Narrow change types.** Each change type is one small module with its own rules.
   There is no "remove" type at all, and the model can't propose money changes.
5. **Every step leaves a file.** A run is a folder you can open, diff and re-run.
6. **One change at a time, and look again.** Every change is remembered and compared with the days
   before it. Until that is done, the agent leaves the campaign alone ([Looking back](#looking-back)).
7. **Plain words for the owner.** The owner reads the page (`ads-agent start`), which says what
   happened, why it matters and what to do, without Google's terms. The terminal and
   `report.md` keep the exact ones.

## Data flow

```text
                ┌─────────────────────────────── one run folder ───────────────────────────────┐
 Google Ads ─┐  │                                                                              │
 Search      ├─►│ snapshot.json ─► checks ─► findings.json ─► agent ─► policy ─► plan.json     │
 Console ────┤  │      │                                       (facts)   (rules)     │         │
 Business    │  │      ├─► page checks ─► page_checks.json        ▲         ▲        ▼         │
 Profile ────┤  │      └─► look back ─► changes.json ─────────────┴─────────┘    report.md,    │
 Website ────┘  │             ▲ ▼         (folder or GitHub)                     trace.json    │
                └─────────────┼─┼──────────────────────────────────────────────────────────────┘
                 memory/<account>.json   (every change since the first run)
 apply:  a change from the plan ─┐
 edit:   the owner's answers ────┴► read again ─► policy ─► already done? ─► validateOnly ─► owner OK ─┐
                                           audit.jsonl ◄─ read back ◄─ mutate ◄─ look again ◄──────────┘
```

| Step | Module | Output | Calls a model? |
|---|---|---|---|
| pull | `snapshot/collector.py` | `snapshot.json` | No |
| page checks | `site/page_check.py` | `page_checks.json` | No |
| look back | `memory/store.py`, `memory/history.py` | `changes.json`, `memory/` | No |
| checks | `analysis/checks/*` | `findings.json` | No |
| summary | `analysis/summary.py` | (in the facts) | No |
| plan | `llm/planner.py` → `agents/<provider>/` | `plan.json` | **Yes: one review, a few turns** |
| policy | `changes/policy.py` | statuses in `plan.json` | No |
| report | `report/markdown.py`, `report/plain.py` | `report.md`; the page builds its own from the run | No |
| apply | `changes/executor.py` | `plan.json`, `audit.jsonl`, `memory/` | No |
| edit | `edit.py`, then the same as apply | `plan.json`, `audit.jsonl`, `memory/` | No |

## Packages

| Package | Responsibility | Rule |
|---|---|---|
| `connectors/` | Talk to one outside service each | No business decisions |
| `snapshot/` | Turn API rows into typed models | Each GAQL query sits next to its parser |
| `analysis/` | Find what's worth a look | Checks are pure functions of the snapshot |
| `analysis/keyword_list.py` | `ads-agent keywords`: what people search, by service, and what has no keyword | Reads numbers, never guesses one; an idea without a number is listed apart |
| `memory/` | Remember changes, compare before and after, say when to wait; remember lines of text with a last day (`endings.py`) | The rule (`verdict.py`) is a pure function, tested on made-up shops |
| `llm/` | Prompt, answer schema, planner | Shared by every company |
| `skills/` | Reads the [skills](../skills/README.md), knows which ones are switched on, checks one before it is shared | Reads text only, never runs anything. The skills themselves are in the folder `skills/` at the top |
| `exam/` | The [exam](../exam/README.md): `shop.py` turns a made-up shop into a snapshot, `ask.py` asks and keeps every answer, `marks.py` holds it against the right answers, `compare.py` says whether a difference is more than luck | Uses the real checks, facts, prompt and policy. The right answers never reach the model. The shops are in the folder `exam/` at the top |
| `agents/` | Read-only tools, the agent interface, one folder per AI company (`claude/`, `gemini/`, `chatgpt/`) | The only place that calls a model. What belongs to a company is in its folder and nowhere else; its library is an optional extra |
| `changes/` | Change types, policy, executor; `put_back.py` brings an old line back after the last day | The only place that writes to Google Ads |
| `site/` | Live checks of final URLs | |
| `storage/` | Run folders, audit log, file writes | Secrets written `0600` |
| `report/` | `markdown.py` for `report.md`, `plain.py` for the page, `looking_back.py` for earlier changes, `in_words.py` for a change before it is made | `plain.py` has one method per check; a test fails when one is missing. `in_words.py` has one per change that the agent or `ads-agent edit` makes; the others use `Action.describe` |
| `edit.py` | `ads-agent edit`: the owner's own change, one question at a time | Every answer goes through the policy right away; nothing is sent before the last yes |
| `setup/` | Connecting: `google.py` for the page and the terminal, `wizard.py` for the terminal | Every step verified with a read; Enter is always the safe answer |
| `web/` | The page: `server.py` (local only), `session.py` (state and jobs), `static/` | No secrets to the page; nothing loaded from elsewhere; no build step |
| `shop.py` | What wrap shops sell, and which searches rarely bring customers | General knowledge only, never one shop's numbers |
| `demo.py` | The made-up shop | Goes through the real checks and the real policy |
| `command.py` | How this computer calls a command: `ads-agent …` or `sh start.command …` | Every message that names a command uses it |
| `guide.py` | What is missing, what works without it, how to get it | Fixed rules, no AI: it works before one is connected and can't make up a step. One connection never stops another; `tests/test_guide.py` tries every combination |
| `pipeline.py` | The steps, in order | Each step reads and writes the run folder |
| `cli.py` | Commands | Thin: no logic beyond printing |

`start.command` is outside the package: a small `sh` script that fetches uv and Python into
`.tools/` and runs the command ([reference.md](reference.md)).

## The page

`ads-agent start` serves a page on `127.0.0.1`, for this computer only. It is plain HTML, CSS and
JavaScript, and talks to a small JSON API in `web/server.py`. Anything that takes longer than a
moment (a sign-in, the check of the connection, a report, suggestions) is a job in
`web/session.py`; the page asks for the state once a second while one runs. Safety:

- Each start makes a new secret key. It is in the link after `#`, so it never travels in a
  request line, and every API call must carry it in a header.
- The `Host` header must be the page's own address, so another website can't pose as it.
- A strict Content-Security-Policy: no script, style or picture from anywhere else.
- Texts from accounts are added as text, never as HTML.
- The page can't change ads. That happens in the terminal (`apply`, `edit`); the page shows what to
  type.

## Looking back

`memory/` answers one question: did a change help? No model is involved.

1. **Remember** (`edits.py`, `store.py`). Google's change history goes back 30 days. Each run adds
   what is new to `memory/<account>.json`: what changed, when, and through what (by hand, a
   connected program, Google itself, Ads Agent). Never who: the email in Google's history isn't
   asked for.
2. **Group** (`history.py`). Changes in one campaign with fewer than four full days between them
   become one record, because nobody can tell their effects apart. Changes that decide who sees the
   ads or what a click costs are compared by leads and money, new ad texts and photos by how many
   people click. The rest is only listed.
3. **Compare** (`verdict.py`). Up to four weeks after a change against up to four weeks before it,
   never across another change. In a page test the two halves are compared with each other. Leads
   decide first; if there are too few, the price of a click does.
4. **Look again** after 7, 14 and 28 full days, then the verdict is final.

It knows only what Google's history knows: a new page on the website or a holiday offer elsewhere
moves the numbers too. The report adds a note when Christmas or New Year is in between.

Small shops have few leads, so the rule is careful. `tests/test_verdict.py` runs it on made-up shops
where the truth is known: with nothing changed it is wrong in about 1 of 20 comparisons.

The same record tells `changes/policy.py` when to wait: 14 full days after a change of that kind, or
until a test ends. The reason goes to the model (`leave_alone` in the facts), into the report and, for
a change of the owner's, onto the screen before the question.

## Text until a day

Google has a last day for callouts and promotions, but not for a line of an ad. `memory/endings.py`
keeps the ad, the line, its last day and the line that comes back. A run forgets it when the line is
no longer in the ad, whoever changed it. Once the day is over, `changes/put_back.py` puts the way
back into the plan as the owner's change, and the report says at the top that the line is out of
date. Nothing changes by itself.

## Where the model fits

The model gets `build_facts()` from `llm/planner.py`:

- account name and currency (no customer id, no tokens, no raw rows)
- this period vs the previous one, with "not enough data" notes from code
- the findings, each with its exact numbers and its `allowed_actions`
- the latest changes with their verdicts, and the campaigns to leave alone for now
- URLs that passed a live check, and the owner's rules

It answers in `RESPONSE_SCHEMA` (strict JSON schema, enforced by the API). Then:

- every proposal must name a finding from this run and use one of its allowed actions;
- every proposal goes through the same policy check as a change the owner writes by hand;
- anything that fails stays in the plan as `blocked`, with the reason, so the owner sees it.

The system prompt is fixed text and the facts go in the user message, so the prompt
prefix is identical between runs. It ends with the skills that are switched on: first those that come
with Ads Agent, then the owner's own. When two disagree, the later one counts, so the owner's does. A
skill never changes what the model may propose: that is decided in code, below.

## When the API can't do something

The rule from the owner: use JSON through the API for everything the API supports, and
fall back to the UI only for what it can't change. In this beta:

- everything the tool changes goes through the API;
- anything else is reported as a finding or an observation, with what to do by hand.
  The tool never clicks through the Google Ads UI.

The Business Profile (Maps) is read-only for the same reason: the tool reports, the owner changes.

## Safety rules, all enforced in code

| Rule | Where |
|---|---|
| Model proposals must answer a finding and use an allowed action | `changes/policy.py` |
| Budgets, click price limits and ad text only from the owner | `actions/set_campaign_budget.py`, `set_click_limit.py`, `change_ad_text.py` |
| A lot more money is asked twice: more than `max_budget_change_pct` above now, or more than the owner wants to spend in a month | `actions/money.py`, `actions/set_campaign_budget.py`, `cli.py` |
| No negatives that would block a converting search, an own keyword or a protected word | `actions/add_negative_keyword.py` |
| Nothing is blocked when the model wants to block nearly every search without a lead | `changes/policy.py` |
| Pause only when at least 3 leads were due and none came, and only while every way of counting leads works | `analysis/evidence.py`, `actions/pause_keyword.py` |
| Sitelink URL changes need a passing live check from the last hour | `actions/update_sitelink_url.py` |
| The model leaves anything alone that was changed in the last `recent_change_days` | `changes/policy.py` |
| No second change while the last one is still being compared, no change in one half of a test | `changes/policy.py`, `memory/history.py` |
| Protected keywords and campaigns are never touched | `changes/policy.py`, `actions/pause_keyword.py`, `actions/add_negative_keyword.py`, checks |
| Dry run before every apply; read back after | `changes/executor.py` |
| Settings and ad texts are read again before a change is judged, and ad texts once more after the yes, so nothing done by hand meanwhile is overwritten | `pipeline.go_live`, `changes/executor.py` |
| Hand-edited plans are checked again before anything is sent | `pipeline.apply` |
| `--yes` only together with explicit change ids | `cli.py` |

## Performance

- Google Ads, Search Console and GitHub reads run in parallel (`ThreadPoolExecutor`),
  over one pooled `httpx.Client`. A full pull is 19 requests to Google Ads and a few to the others,
  a look right before a change is 3.
- Page checks run in parallel; each URL is checked once per run.
- One model call per `analyze`; `--no-llm` skips it.
- No automatic retries with Google Ads: a failed call stops that step and says why, so nothing is
  half-done or sent twice. Only the model is asked again when it is too busy (`agents/`). Without an
  answer, `analyze` saves the report without suggestions.

## Extending it

**A new check:** add `analysis/checks/<name>.py` with `run(inputs) -> list[Finding]`,
register it in `analysis/checks/__init__.py`, add a test in `tests/test_analysis.py`.

**A new change type:** add `changes/actions/<name>.py` with a subclass of `Action`
(`check`, `operation`, `is_done`, `describe`, `touched_resource`), register it in
`changes/actions/__init__.py`, add it to `ActionName` in `changes/models.py`, and test
its rules and its exact operation JSON in `tests/test_changes.py`. Give it plain words in
`report/in_words.py`. If the model may propose it, it also appears in the response schema
automatically.

**A new data source:** add a connector in `connectors/`, read it in
`snapshot/collector.py` as an optional job (a failure becomes a warning), add its
fields to `Snapshot`, and a setup step in `setup/`.

**A skill:** what holds for other shops too goes into `skills/`, in a sentence or two
([how](../skills/README.md)). A new one is switched off until its name is in `ON_FROM_THE_START` in
`skills/shelf.py`. The run's `trace.json` lists what the model read. A change to the instructions
themselves raises `PROMPT_VERSION` in `llm/prompts.py`.

**An AI company:** a folder in `agents/` ([how](../src/ads_agent/agents/README.md)).

**Words for the page:** a new check needs a method in `report/plain.py` and a case in `demo.py`.
Say what it means for the shop first, then what to do. Explain a word of Google's the first time.

## Testing

All tests run offline. `tests/fakes.py` has a fake Google Ads API (with state: a
mutate shows up in the next read), Search Console, GitHub, a small website, and stand-ins for
Claude's tool runner and Google ADK's runner. `tests/test_pipeline.py` runs the whole cycle end
to end against them, `tests/test_web.py` the page's first setup from the key to the report.
`tests/agents/` has one file per AI company, and `contract.py` with what all of them must do.
`tests/test_skills.py` checks every skill in the repository, and `tests/exam/` every made-up shop:
its numbers add up, and its right answers pass the safety rules.

None of that says whether the suggestions are any good, because no test calls a model. For that there
is the [exam](../exam/README.md), which does. Run it when a skill, the instructions or the default model
changes.
