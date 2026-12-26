# Changelog

All notable changes are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.2.0] - 2026-12-26

### Added

- **Keywords from what people really search.** `ads-agent keywords` reads the searches behind the ads,
  Search Console and Business Profile, sorts them by service and shows which have no keyword yet, with
  the number behind each. It works before the first ad. A list saved from Keyword Planner can be added.
- A skill about it: `finding-keywords`.
- **A guide for shops that don't have everything.** `ads-agent guide` asks every connection whether it
  works and says what is missing, what works without it and how to get it, also when an agency or
  somebody else looks after it. The report and the page show the same.
- **Open source** under the MIT license, with a new README: why this exists, how it works, what is in
  the repository and where others can add to it.
- **An exam: do the suggestions really get better?** `ads-agent exam skill NAME` lets the AI review four
  made-up shops without a skill and with it, `ads-agent exam ai claude` compares two AIs. Code holds every
  answer against 81 known decisions (block this, keep that, wait here) and says whether the difference
  is more than luck. Answers are kept, so an exam goes on where a used-up free limit stopped it. The
  shops are in `exam/`, one file each, and anybody can add one.
- `agent.max_tool_calls` can be 0: the model then answers in one single request, without looking closer.
- **A place for what others know: `skills/`.** Short texts about running ads that the model reads
  before it suggests anything, in the open Agent Skills format. The first two come from running a real
  shop's ads: how to look after a small shop's campaigns, and what a wrap shop sells. New:
  `ads-agent skills` to see them, switch one on or off, write your own (it stays on your computer) and
  check one before sharing it. There is a form on GitHub for people who'd rather just tell it.
- **One folder per AI company.** What belongs to Claude is in `agents/claude/`, what belongs to Gemini in
  `agents/gemini/`, and nowhere else. `agents/chatgpt/` is ready for someone to fill. Every company
  passes the same tests (`tests/agents/contract.py`).
- **Change something yourself.** The new command `ads-agent edit` asks step by step and changes the
  most one click may cost (`set_click_limit`), a daily budget or a line of text in an ad
  (`change_ad_text`). It shows what is live right now and says what will happen before it asks for a
  yes. While a test runs, both halves get the change.
- **Text until a day.** Google has no end date for a line of an ad. With a last day, Ads Agent
  remembers the line before it, and the first report after that day has the way back ready.
- **Did a change help?** Ads Agent remembers every change in the account (`memory/`), whoever made
  it, compares the days before and after it, and says so in the report, on the page and with the new
  command `ads-agent changes`: it helped, not worth it, no clear difference, or too early to tell.
- **One change at a time.** While a change is still being compared, or a page test is running, the
  agent can't propose another one there. The owner can still make one, but is told first.
- **A start for shop owners.** `sh start.command` (Mac or Linux) downloads what it needs into its
  own folder and opens Ads Agent as a page in the browser. No Python and no git needed first. All
  libraries are pinned in `uv.lock`.
- **The page** (`ads-agent start`): get a key from Google, sign in, see which services work and
  what to press when one doesn't, answer four questions about the shop, read the first report.
  It runs on this computer only and can't change ads.
- **A report in plain words** (`report/plain.py`): what happened, why it matters, what to do. Words
  of Google's are explained the first time.
- **A made-up shop** to look around in before connecting anything (`demo.py`). It goes through the
  real checks and the real safety rules.
- **Answers about the shop:** what it sells, the most to spend in a month, the most a lead may cost,
  and words that must never be blocked. Searches for work the shop doesn't offer get a note.
- The setup fetches the library of the chosen model itself (`agents/library.py`).
- **Choose the model: Claude or Gemini.** The review runs in `agents/claude/`
  (Anthropic SDK tool runner) or `agents/gemini/` (Google ADK 2.x); everything before
  and after it is shared. Each is an optional extra: `pip install "ads-agent[claude]"`
  or `"ads-agent[gemini]"`. Setup step `model` (formerly `claude`) asks which one and
  for its key. See `docs/agents.md`.
- Four read-only tools for the agent during a review: `get_finding`, `get_campaign`,
  `get_search_terms` and `check_page` (https pages on the business's own hosts only),
  with a call limit (`agent.max_tool_calls`, default 10).

### Changed

- **A keyword is no longer judged by 20 clicks.** The model may only suggest a pause when at least 3 leads
  were due by now and none came, this period and the one before together. Never while a form or the calls
  count nothing, and never because the whole campaign has no lead. The report says how many were due.
  In the exam, this one mistake had been three quarters of all the harm.
- **No clean sweeps.** When the model wants to block nearly every search without a lead, it didn't choose,
  and none of it is taken.
- **A busy AI is asked again** by itself, and the page and the terminal say what they wait for. If there is
  still no answer, the report is there without suggestions, and `ads-agent analyze` asks again.
- `settings.json` no longer gets a `claude` and a `gemini` part with the defaults in it, so a new
  default model reaches everybody. Parts that are there still count.
- **Budgets:** a big step is no longer refused. Less money always passes. A raise by more than
  `max_budget_change_pct`, or above what the owner wants to spend in a month, is asked twice.
- Before a change is judged, its settings and texts are read again, and ad texts once more after the
  yes. The report's numbers stay.
- `apply` says in plain words what a change does, why, and how to undo it. So do the cards on the
  page, which also has a button to copy each command.
- `recent_change_days` holds back only the agent. The owner is told about a bad moment instead.
- The report lists what was changed since the last one, and Google's own changes one by one.
- The README is for shop owners. Commands, rules and files moved to `docs/reference.md`; the guide
  for Google (`docs/google-cloud-setup.md`) starts with Google's new page for a personal key.
- Without a model, `ads-agent run` makes the report instead of stopping.
- `anthropic` is no longer a core dependency: install the `claude` (or `gemini`) extra.
- `connectors/claude.py` moved to `agents/claude/agent.py`; `AppContext.claude()` is
  now `AppContext.agent()`. The run trace's `model_call` records the provider, turns
  and tool calls.

- Business Profile (read-only): profile website and phone, calls, website clicks,
  direction requests and views for this period vs the previous one, and last month's
  searches that showed the Maps listing. Shown in the report and given to Claude.
- Website code from a local folder (`git ls-files` when it's a git checkout), as an
  alternative to GitHub. The folder wins when both are set.
- Two Google sign-ins when Google Ads is on a different Google account than Search
  Console and the Business Profile. Old `secrets.json` files are migrated on load.
- Google Ads: search partner and display network settings, cost by network,
  conversion actions with their counts, keyword Quality Score.
- Checks: `search_partners`, `conversions`, `quality_scores`, `business_profile`.
- Change type `set_search_partners` (Claude may only turn partners off).
- Change type `set_keyword_final_url`, for a `quality_scores` finding.
- Page checks record redirects; a final URL that redirects is a finding, and a
  redirecting page can't be a new sitelink or keyword URL.
- Ad-group negative keywords are read (they used to be counted as keywords).
- Change types `create_ad_group` (ad group, keywords and a responsive search ad in one
  atomic mutate), `create_responsive_search_ad`, `pause_ad`, `add_promotion` and
  `add_callout` (all owner only), and `add_keyword` (Claude may propose it for a
  `search_console` finding; EXACT or PHRASE only).
- A change can send several operations in one mutate, and can have a last check
  against the live account before its dry run (`pause_ad` waits for an approved replacement and never pauses the last
  enabled ad in an ad group).
- The owner's own `pause_keyword` changes skip the performance rules (to move a
  keyword to a new ad group); Claude's still need them.

### Fixed

- One missing connection no longer stops the others. Without a sign-in for Search Console there was no
  report and no keyword list at all, and a step of the setup that didn't work out ended the setup.
- A word that must never be blocked can't become a negative keyword either. Only pausing a keyword
  with it was refused by code.
- Pressing Enter at a question of the setup no longer ends in a stack trace. A wrong key file or a
  wrong model key is explained and asked for again.
- A block word may no longer stop one of the campaign's own keywords by Google's matching rule
  (the phrase "car wrap" also stops "car wrap denver"). Only the identical text was checked.
- A Google project that may only read test accounts is recognized, also under the new names Google
  uses since API access is managed per project, and the way to Explorer access is shown.
- Without internet there is one sentence instead of a stack trace, for Claude and Gemini too.
- When Gemini's free questions for the day are used up, when it is overloaded or when it rejects the key,
  the owner gets a sentence that says so. The real library reports an error in another way than our
  tests did, and the owner saw "Gemini stopped with RESOURCE_EXHAUSTED".
- A question that Gemini never answers no longer blocks the program for good. Google's own library sets no
  time limit, so there is one now: after five minutes the owner is told.
- The keyword query no longer returns negative keywords as keywords.
- Campaign sitelinks query: added `campaign.status` (Google rejected it without).
- Google Ads errors show the API's detailed message, not just "invalid argument".
- Search terms an existing negative already blocks are no longer flagged.
- A final URL that passes its live check is never reported as "missing from code"
  (pages built from data, like service pages, have no file of their own).
- Search Console gaps treat plurals as the same word (Google's close variants).
- Setup keeps Google sign-ins when a later step fails.

### Changed

- `ads-agent setup --only github` is now `--only website` (the old name still works).
- Search Console and Business Profile periods are shifted back 3 days for reporting lag.

## [0.1.0] - 2026-12-02

First beta.

### Added

- `ads-agent setup`: wizard that connects GitHub, Google (Search Console and Google Ads,
  one sign-in) and Claude, each verified with a read.
- `ads-agent pull`: reads Google Ads (GAQL), Search Console and the website's GitHub
  repo in parallel into `snapshot.json`.
- `ads-agent analyze`: live final-URL checks and seven code checks (search terms,
  keywords, final URLs, budgets, automated account changes, Search Console gaps, repo
  pages), then one Claude call for a summary and proposals, checked by the policy.
- `ads-agent apply`: dry run with `validateOnly`, owner approval, apply, read back,
  audit log.
- Change types: `add_negative_keyword`, `pause_keyword`, `update_sitelink_url`, and the
  owner-only `set_campaign_budget`.
- Offline test suite with fake Google Ads, Search Console, GitHub, website and Claude.
