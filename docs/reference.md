# Reference: commands, rules and files

For shop owners there is the [README](../README.md). This page is the technical side.

## Two ways to run it

**With `start.command`** (what the README uses). The first start downloads
[uv](https://docs.astral.sh/uv/), a Python of its own and the libraries in `uv.lock` into the
folder `.tools` next to the script. Every download is checked against a fingerprint: the uv
installer in `start.command`, uv in its installer, the libraries in `uv.lock`. Nothing outside
the folder is touched, and it needs nothing but `curl`. Without arguments it runs `start`;
anything else is passed on: `sh start.command apply` is `ads-agent apply`.

**With pip**, on Python 3.11 or newer:

```bash
git clone https://github.com/Loganpxu/ads-agent.git && cd ads-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[claude]"    # or ".[gemini]", ".[all]", or "." without a model
ads-agent start
```

## Commands

| Command | What it does | Changes the account? |
|---|---|---|
| `ads-agent start [--port N] [--no-browser]` | The page: connect, answer, read the report | No |
| `ads-agent setup [--only website\|google\|model]` | The same connections in the terminal, plus the website's code and the model | No |
| `ads-agent status` | Show what's connected | No |
| `ads-agent guide` | Ask every connection whether it works, and say what is missing, what works without it and how to get it | No |
| `ads-agent run [--days 28] [--no-llm]` | `pull` + `analyze` | No |
| `ads-agent pull [--days 28]` | Read the accounts into a new run | No |
| `ads-agent analyze [--run ID] [--no-llm]` | Checks, the agent's summary and proposals, `report.md` | No |
| `ads-agent plan [--run ID]` | Show the plan | No |
| `ads-agent apply [--run ID] [-c ID…] [--dry-run] [--yes]` | Dry run, ask, apply, read back | **Yes, after you approve** |
| `ads-agent edit` | Change what one click may cost, a daily budget or a line of text in an ad, one question at a time | **Yes, after you approve** |
| `ads-agent changes [--run ID]` | What was changed, by whom, and whether it helped | No |
| `ads-agent keywords [--planner FILE] [--town TOWN]` | What people search, by service, and what has no keyword yet. Works before the first ad | No |
| `ads-agent skills` | What the model knows about running ads, and which of it it reads | No |
| `ads-agent skills on\|off NAME` | Switch a skill on or off | No |
| `ads-agent skills new NAME` | Write your own, from a template | No |
| `ads-agent skills check NAME` | Whether a skill works and is ready to share. Takes a folder, too | No |
| `ads-agent exam skill NAME… [--rounds 2] [--ai COMPANY[/MODEL]] [--yes]` | Whether a skill makes the suggestions better: made-up shops, without it and with it ([exam](../exam/README.md)). Takes a folder, too | No, doesn't even read it |
| `ads-agent exam ai COMPANY[/MODEL] [--rounds 2] [--yes]` | The same for another AI, against yours | No, doesn't even read it |
| `ads-agent runs` | List runs | No |
| `ads-agent audit` | What was sent to Google Ads, and the result | No |

`--no-llm` runs the code checks only, at no model cost; so does a setup without a model.
`--yes` only works together with explicit `-c` change ids, and it still asks when a change comes at
a bad moment or costs a lot more (see below).

## What can be connected

| Service | What for | Needed? |
|---|---|---|
| Google Ads | The account to review | Yes |
| Search Console | Which searches already find the site | Recommended |
| Business Profile | Calls, website clicks and direction requests from Google Maps, and the searches behind them. Read-only | Recommended |
| Website code | A folder on this computer or a GitHub repository (fine-grained token, *Contents: read-only*): is there a page behind every ad? The live check of each page works without it | Optional |
| An AI model: Claude or Gemini | A summary and proposals ([agents.md](agents.md)) | Optional |

How to connect Google: [google-cloud-setup.md](google-cloud-setup.md).

## Finding keywords

`ads-agent keywords` reads three months of what people typed and writes the list to
`~/.ads-agent/keywords/`. No model is involved.

| Source | What it says | How it is read |
|---|---|---|
| Google Ads | Searches your ads showed for, with clicks, cost and leads | Google Ads API |
| Search Console | How often your website showed for a search, and at which place | Search Console API |
| Business Profile | How often your place on Maps showed. Google hides small numbers, those count as zero | Business Profile API |
| Keyword Planner | How often something is searched in a month | A file you save on the Google Ads website: `--planner FILE` |

Why a file? Google closes Keyword Planner to programs that have its first access level (Explorer), and that is
the one every new key gets
([access levels](https://developers.google.com/google-ads/api/docs/api-policy/access-levels)). The file is read as
Google saves it (tabs, UTF-16) or as a spreadsheet does (commas). New accounts get a range like "1K – 10K"
there; then the lower end counts.

What it does with them: spellings of the same words become one line, the shop's own name stands apart, and searches
with fewer than 10 showings are left out. A search has a keyword when a keyword's words are all in it (for an exact match: when they
are the same) or when your ads already showed for it. It is blocked only when no campaign would show an ad. The phrases at the end are the
shortest list that reaches most of what is missing.

## Changes it can make

| Action | Proposed by | Rules code enforces |
|---|---|---|
| `add_negative_keyword` | The agent or you | EXACT/PHRASE only; never blocks a converting search or one of the campaign's own keywords; not a duplicate. When the agent wants to block nearly every search without a lead, none of it is taken |
| `pause_keyword` | The agent or you | The agent's: at least 3 leads were due by now and none came, and both forms and calls are being counted; yours skip those. Never a protected keyword |
| `add_keyword` | The agent or you | EXACT/PHRASE only; answers a `search_console` finding; not a duplicate; no negative blocks it |
| `update_sitelink_url` | The agent or you | `https://`; a passing live page check of that exact URL from the last hour |
| `set_keyword_final_url` | The agent or you | Same page-check rule as sitelinks; the new page must not redirect |
| `set_search_partners` | The agent (off only) or you | Search campaigns; the agent may only turn partners **off**, answering a `search_partners` finding; turning them on is yours |
| `set_click_limit` | **You only** | Campaigns that go for as many clicks as possible, without a shared bidding strategy; above zero and not above the budget of a day; there is no way to take a limit off |
| `set_campaign_budget` | **You only** | Above zero |
| `change_ad_text` | **You only** | Responsive search ads; within Google's limits, no phone number, no "!!"; the ad is read right before and its other lines stay as they are; optional last day |
| `create_ad_group` | **You only** | Search campaign; keywords EXACT/PHRASE; ad text within Google's limits; checked page; ad group, keywords and ad in one atomic mutate; no bid set |
| `create_responsive_search_ad` | **You only** | Ad text within Google's limits; checked page |
| `pause_ad` | **You only** | Never the ad group's last enabled ad, and only once another enabled ad is approved (checked live) |
| `add_promotion` | **You only** | End date required; 1-90% off; checked page |
| `add_callout` | **You only** | Up to 25 characters; optional end date; campaign level |

Nothing touches your protected campaigns, and no protected word is paused or blocked. The agent
also leaves anything alone that was changed in the last `recent_change_days` (default 7).

**"No lead yet" is no reason to pause a keyword.** Every keyword starts without one. Ads Agent works out
how many leads should have come by now: as many as the same number of clicks bring in that campaign, or
as many as the money should have bought, if you said what a lead may cost. Fewer than 3, and "none" can
be plain luck. And while your form or your calls count nothing, nobody knows whether a lead came.

**One change at a time.** For 14 full days after a change to the budget, click price, hours, places,
keywords or pages of a campaign, the agent can't propose another one there, and while a page test
runs, nothing that would touch only one half of it. Your own changes are allowed, but you are told
first what they would spoil. Negative keywords are fine at any time: they go to both halves. So do
your own click price limit and ad text, and the budget is shared anyway.

**A lot more money is asked twice.** You type the amount again when a budget or a click price limit
goes up by more than `max_budget_change_pct` (default 20%), or when a higher budget could take all
your ads above `monthly_budget`. Less money always passes.

**Text until a day.** Google has no end date for a line of an ad. With a last day (`end_date`), Ads
Agent remembers the line before it. From the day after, each report says that the line is out of
date and has a change ready that puts the old one back. It waits for your yes like every other.

For your own changes there is `ads-agent edit`. The ones it doesn't have go into a run's `plan.json`
with `"source": "owner"`, and through the same checks. Details: [change-types.md](change-types.md).

## Your rules

The page writes your answers into `~/.ads-agent/settings.json`. The rest can be edited there:

```json
{
  "shop": {
    "services": ["color_wraps", "tint"],
    "monthly_budget": 1500
  },
  "rules": {
    "target_cpa": 120,
    "protected_keywords": ["your brand"],
    "max_budget_change_pct": 20,
    "min_clicks_to_judge_keyword": 20,
    "min_cost_to_flag_search_term": 5.0,
    "recent_change_days": 7,
    "protected_campaign_ids": []
  }
}
```

`target_cpa` is the page's "The most one new lead may cost you", `protected_keywords` its "Words
that must never be blocked or paused". The services are listed in `src/ads_agent/shop.py`.

The AI model has two parts in the same file. `agent` says which company's model runs, and how often it
may look something up in one review. A part with the company's name changes that company's settings;
what isn't there has its default:

```json
{
  "agent": { "provider": "claude", "max_tool_calls": 10 },
  "claude": { "model": "claude-opus-5-5", "effort": "high", "max_output_tokens": 16000 },
  "gemini": { "model": "gemini-3.8-flash", "max_output_tokens": 16000 }
}
```

## Where things are stored

Everything lives in `~/.ads-agent/` (override with `ADS_AGENT_HOME`), a folder only your login
can open:

```text
settings.json   connections, answers and rules (no secrets)
secrets.json    Google key and sign-ins, API keys (mode 0600)
audit.jsonl     every request sent to Google Ads, and its answer
memory/         one file per Google Ads account: every change since the first run, why it was made,
                the final verdicts, and the lines of text with a last day (mode 0600)
keywords/       the lists of `ads-agent keywords`, one file a day
skills/<name>/  skills you wrote or added yourself. The others come with Ads Agent
exam/           what an AI answered about the made-up shops. Delete it whenever you like
runs/<id>/      snapshot.json · page_checks.json · findings.json · changes.json · plan.json ·
                report.md · trace.json
```

Google keeps its change history for 30 days. A run adds what is new to `memory/`, so run it at least
once a month. After a longer break it starts counting anew, because it can't know what it missed.

The environment variables `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) and
`GITHUB_TOKEN` take priority over `secrets.json`.

## Limits and costs

- The Google Ads API's Explorer access allows 2,880 operations a day; a run uses 19. The
  Search Console, Business Profile and GitHub APIs are free as well.
- One model review per `analyze`, with at most `agent.max_tool_calls` (default 10) look-ups. With 0 the
  model answers from the facts alone, in one single request.
- When too many people use the model at the same moment, its company answers "busy". Ads Agent waits and
  asks again by itself, up to about ten minutes in one review. If there is still no answer, you get the
  report without suggestions, and `ads-agent analyze` asks again about the same report.
- An exam of two rounds is 16 requests, each about a quarter of a review.
- The model reads every skill that is switched on in every review: the first two have about 800 words
  together. One skill can have 2,000 words at most.

## Roadmap

- [x] Memory: look at each change again after one and two weeks, and judge it by its numbers.
- [x] The owner's own changes: a limit for the price of a click, the budget, ad text until a day.
- [x] One folder per AI company, and a place where others can add what they know (skills).
- [x] An exam: does a skill, or another AI, make the suggestions better?
- [ ] Yes and no on the page.
- [ ] Ad text drafted for the owner to approve.
- [ ] Runs by itself once a week.
- [ ] The first campaign, for a shop that has none.
- [ ] ChatGPT.
- [ ] Windows.
- [ ] Linked changes: a pull request for the website half before the Ads half.
