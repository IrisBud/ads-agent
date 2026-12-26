<h1 align="center">Ads Agent</h1>

<p align="center">
  <b>An open source AI agent that looks after the Google Ads of a small business.</b><br>
  It starts with wrap, PPF, tint and ceramic coating shops. It runs on your own computer,<br>
  and nothing in your ads changes without your yes.
</p>

<p align="center">
  <a href="https://github.com/Loganpxu/ads-agent/actions/workflows/ci.yml"><img alt="Tests" src="https://github.com/Loganpxu/ads-agent/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
  <img alt="Python 3.11 or newer" src="https://img.shields.io/badge/python-3.11%2B-blue">
  <img alt="Works with Claude and Gemini" src="https://img.shields.io/badge/AI-Claude%20%7C%20Gemini-8a63d2">
  <a href="skills/README.md"><img alt="Skills welcome" src="https://img.shields.io/badge/skills-welcome-2ea44f"></a>
</p>

<p align="center">
  <a href="#start-it">Start it</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#whats-in-this-repository">What's in here</a> ·
  <a href="#help-build-it">Help build it</a> ·
  <a href="docs/reference.md">All commands</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/report-dark.png">
  <img src="docs/images/report-light.png" width="880" alt="A report: 15 leads in 28 days, at about $93 each, with the numbers behind it and what to fix first.">
</picture>

*A report of a made-up shop. You can look around in it before you connect anything.*

> **Beta.** It has worked with one real shop so far. Something unclear or broken?
> [Tell us](https://github.com/Loganpxu/ads-agent/issues).

## Why this exists

I own [Aero Wraps](https://aerowrapsdallas.com), a car wrap shop near Dallas, Texas. Google Ads brings us
customers, but running it well is a job of its own, and most small shops can't pay someone to do it. AI
models have become good enough to help with that. So I started building the helper I wanted: one that
reads the real numbers, explains them in plain words, and asks before it touches anything.

What it knows comes from running our own ads day by day, mistakes included. That is why this first version
is made for wrap shops. The rest is not tied to them. If you know another trade, another way to run ads,
or how to write code, [help build it](#help-build-it), so that more small businesses can use it.

## What it looks for

- Searches that cost you money and bring nobody, like "how to wrap a car yourself"
- Searches for work you don't offer
- People who search for what you do, where you have no ad yet
- Ads that open a broken or missing page
- Keywords that should have brought a customer by now, and those that only need more time
- Campaigns that run out of money during the day
- Changes made through Google's own suggestions
- An offer that is over but still in your ads, if you told it the last day
- Whether your calls and quote requests are counted at all

## Did that change help?

Ads Agent remembers every change in your ads, whoever made it: you, Google, or Ads Agent itself.
After a week or two it compares the days before and after and gives you an answer.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/changes-dark.png">
  <img src="docs/images/changes-light.png" width="880" alt="Three changes and what came of them: a new ad text is too early to tell, two keywords added by Google were not worth it, a lower click price helped.">
</picture>

A small shop gets few leads a week, so a difference can also be luck. Then it says that instead of
guessing. And while one change is still being compared, it asks you to wait with the next one.
Otherwise nobody can tell which of the two worked.

It only sees what was changed in Google Ads. If you also changed your website in those days, keep
that in mind.

## How it works

Code does everything that has to be exact: reading, counting, checking, changing. The AI model does one
thing, judging what the numbers mean, and everything it suggests has to pass the safety rules and then you.

```mermaid
flowchart TB
    subgraph sources["What it reads"]
        direction LR
        ads["<b>Google Ads</b><br/>campaigns, searches, leads"]
        sc["<b>Search Console</b><br/>how people find you"]
        bp["<b>Business Profile</b><br/>calls and searches on Maps"]
        web["<b>Your website</b><br/>do the pages open?"]
        ads ~~~ sc ~~~ bp ~~~ web
    end

    subgraph computer["Ads Agent, on your computer"]
        direction LR
        read["<b>1 Read</b><br/>connectors<br/>snapshot"] --> check["<b>2 Check</b><br/>analysis<br/>memory"]
        check --> ask["<b>3 Suggest</b><br/>llm<br/>agents"]
        ask --> rules["<b>4 Safety rules</b><br/>changes"]
        rules --> you{{"<b>5 You</b><br/>yes or no"}}
    end

    subgraph helpers["What helps it judge"]
        direction LR
        skills["<b>Skills</b><br/>what shops learned"]
        ai["<b>The AI you choose</b><br/>Claude, Gemini,<br/>ChatGPT is open"]
        exam["<b>Exam</b><br/>does a skill or an AI<br/>really help?"]
        skills ~~~ ai ~~~ exam
    end

    sources <==>|"numbers in · changes to Google Ads,<br/>only after your yes"| computer
    computer <-.->|"step 3, if you like"| helpers

    classDef step fill:#ddf4ff,stroke:#0969da,color:#0a3069
    classDef source fill:#f6f8fa,stroke:#8c959f,color:#1f2328
    classDef open fill:#dafbe1,stroke:#1a7f37,color:#0f5323
    classDef person fill:#fff1c2,stroke:#9a6700,color:#4d2d00
    class read,check,ask,rules step
    class ads,sc,bp,web source
    class skills,ai,exam open
    class you person
    style sources fill:transparent,stroke:#8c959f
    style computer fill:transparent,stroke:#0969da
    style helpers fill:transparent,stroke:#1a7f37
```

Green is what [others can add to](#help-build-it) most easily. The long version, with every safety rule and the
code behind it: [docs/architecture.md](docs/architecture.md).

### What it is made of

| Part | What it does here | Where it comes from |
|---|---|---|
| [Google Ads API](https://developers.google.com/google-ads/api/docs/start) | Reads your ads, makes the changes you said yes to | Google, free, with your own key |
| [Search Console API](https://developers.google.com/webmaster-tools) | Which searches already find your website | Google, free |
| [Business Profile API](https://developers.google.com/my-business) | Calls, directions and searches on Maps | Google, free, [you have to ask for access](docs/google-cloud-setup.md) |
| [Claude](https://platform.claude.com/docs) or [Gemini](https://ai.google.dev/gemini-api/docs) | Suggestions, if you want them | Anthropic or Google, with your own key |
| [Agent Skills](https://agentskills.io) | The format of the know-how in `skills/` | An open standard |
| [Python](https://www.python.org), [httpx](https://www.python-httpx.org), [Pydantic](https://docs.pydantic.dev), [Typer](https://typer.tiangolo.com) | The program itself. No framework, no database | Open source |
| [uv](https://docs.astral.sh/uv/) | Lets `start.command` fetch all of that by itself | Open source |

There is no server. **Your website stays yours** and can be built with anything. Ads Agent only needs its
form and calls to be counted by Google. As an example, [our own shop's website](https://aerowrapsdallas.com) runs on
[Cloudflare Workers](https://workers.cloudflare.com), sends quote requests by email with
[EmailJS](https://www.emailjs.com), and notes in a small Cloudflare D1 database which ad a request came from. None of that is
in this repository, and you don't need it.

## Start it

**What you need**

| | For what | Needed? |
|---|---|---|
| A Mac or a Linux computer | Windows comes later | Yes |
| Google Ads that are running, and the login for them | Reading and changing your ads | For the report |
| [Search Console](https://search.google.com/search-console) for your website | What people search before they find you. The best source for keywords | Recommended |
| A key from [Claude](https://platform.claude.com/keys/api-keys) or [Gemini](https://aistudio.google.com/apikey) | Suggestions from an AI model. The report works without it | If you like |

You don't need Python, git or a card at Google. No account yet? Look around in the made-up shop first.
And if you have only some of it, [the rest still works](#you-dont-have-all-of-it).

**1. Open a terminal window.** On a Mac, press <kbd>⌘</kbd> and the space bar together, type
`terminal` and press Enter.

**2. Get Ads Agent.** Copy this line into the window and press Enter. You now have a folder
called `ads-agent-main`.

```bash
curl -L https://github.com/Loganpxu/ads-agent/archive/refs/heads/main.tar.gz | tar xz
```

**3. Start it.** A page opens in your browser.

```bash
sh ads-agent-main/start.command
```

The first start takes about a minute. It downloads what it needs into that folder and
changes nothing else on your computer. After that, only step 3 is needed.

On the page, press **Look around with a made-up shop** to see what you get, or **Connect my
Google Ads** to begin.

<details>
<summary>You'd rather click than type?</summary>

1. At the top of [this page](https://github.com/Loganpxu/ads-agent), press the green **Code**
   button, then **Download ZIP**. Double-click the file if it doesn't open by itself.
2. In the terminal window, type `sh` and a space.
3. Drag the file `start.command` from the new folder into the window and press Enter. If the
   Mac asks whether Terminal may open files in your Downloads, allow it.

</details>

## Connect your Google Ads

The page takes you through it, one step at a time:

1. **Get your own key from Google.** Press **Open Google's page** and sign in there with the
   login you use for Google Ads. Accept Google's terms, press **Continue**, then **Download
   JSON**. Drop that file on the page. It is free, and no card is needed.
2. **Sign in with Google.** Choose the same login and tick every box.
3. **Check the connection.** If Google wants one more thing switched on, you see what it is,
   with a button to the right place.
4. **Four questions about your shop:** what you sell, the most you want to spend on ads in a
   month, the most one new lead may cost, and words that must never be blocked or paused.
5. **Your first report.** It takes a few seconds.

All of this only reads. If Google's pages look different or something is refused, there is
[a longer way](docs/google-cloud-setup.md).

## You don't have all of it?

Most shops don't. An agency runs the ads, a cousin made the website, nobody ever opened Search Console.
Whatever is missing or stops working, Ads Agent goes on with the rest:

| You have | What works |
|---|---|
| Only Google Ads | The report, the checks, changes, suggestions |
| No Google Ads yet | Finding keywords, from Search Console or Google Maps alone |
| No website code, or a website made with Wix or the like | Everything. The pages behind your ads are opened and checked anyway |
| No AI model | Everything except the suggestions |

A guide looks at every connection and tells you what one more would add, what works without it, and how to
get it, also when somebody else looks after it for you:

```bash
sh ads-agent-main/start.command guide
```

## Get suggestions, and say yes or no

The report is made without AI. If you like, an AI model can also look at it and suggest
changes, for example a word to block or a keyword to pause. You choose whose: Claude
(from Anthropic) or Gemini (from Google).

```bash
sh ads-agent-main/start.command setup --only model
```

Then press **Ask for suggestions** in your report. Nothing changes yet. To go through them:

```bash
sh ads-agent-main/start.command apply
```

It shows you one suggestion at a time and asks. After your yes it makes the change and checks
with Google that it took. Whatever the AI says, the program itself makes sure that:

- what you pay and what your ads say stay as they are. Only you can
  [change that yourself](#change-something-yourself);
- nothing is deleted. A keyword is paused, and you can switch it on again in Google Ads;
- no keyword is paused too early. A few weeks without a customer can be plain luck, so the program
  works out how many should have come by now;
- no search is blocked that brought you a customer, none of your own keywords, and none of the
  words you protected;
- a campaign is left alone while an earlier change there is still being compared. Only words can
  be blocked at any time;
- a link only ever goes to a page that opens.

### What the AI model knows

Before it suggests anything, it reads what others learned: how to look after the ads of a small shop,
and what a wrap shop sells. These short texts are called skills. The first ones come from running a
real shop's ads. You can look at them, switch one off, and write down what is special about your own
shop, like work you don't do or the towns your customers come from:

```bash
sh ads-agent-main/start.command skills
```

Did you learn something that other shops should know? [Share it](skills/README.md). You don't need to
program.

## Find your keywords

Keywords shouldn't be a guess. This command reads what people really
searched before they found your website, your place on Maps or your ads. It sorts that by service and shows what has
no keyword yet, with the number behind every line:

```bash
sh ads-agent-main/start.command keywords
```

It also works before your first ad. Google doesn't let new programs read its Keyword Planner, so for that one you
save the list on the Google Ads website, and Ads Agent adds the numbers:
`keywords --planner FILE`. How to choose from all that is written down in
[a skill of its own](skills/how-to/finding-keywords/SKILL.md).

## Change something yourself

You can change three things without finding your way around Google Ads:

- **The most one click may cost.**
- **Your daily budget.**
- **A line of text in an ad**, for good or only until a day. Google has no last day for a line, so
  old offers easily stay in ads for months. Ads Agent remembers the day. The first report after it
  has the old line ready, and you only say yes.

```bash
sh ads-agent-main/start.command edit
```

It asks one question at a time and shows what is live right now. At the end it tells you what will
happen, and nothing changes before your yes. If it is a lot more money than now, you type the
amount a second time: 350 is quickly typed instead of 35.

## What it can't do yet

- **Your first campaign.** It finds the keywords for one, but you set it up in Google Ads yourself.
- **ChatGPT.** Claude and Gemini work. There is a place for ChatGPT, but nobody has written it yet.
- **Changes on the page.** Saying yes or no and changing something yourself still happen in the
  terminal window. The page shows you what to type.
- **Running by itself.** You start it when you want a report. Once a week is plenty. Do it at
  least once a month: Google forgets changes after 30 days, and Ads Agent can only remember what
  it has seen. Do it also when an offer in your ads is over: the old line doesn't come back by
  itself.
- **Windows.**

## What it costs

| For | You pay |
|---|---|
| Ads Agent and the report | Nothing |
| The connection to Google | Nothing. Never add a card to your Google project; nothing here needs one |
| Suggestions from an AI model, if you want them | That company, about $1 or less each time |

The one we measured came to about $0.60 at Claude's prices and $0.22 at Gemini's (80,000
tokens read, 14,000 written; prices of [Anthropic](https://platform.claude.com/docs/en/about-claude/pricing)
and [Google](https://ai.google.dev/gemini-api/docs/pricing) for January 2027). Claude is paid
in advance, from $5; its Max, Ultra and Team plans include some credit each month. Gemini has a
free level. It is enough for about three times a day, with or without a Google AI Pro membership. But
there Google may use what it gets to improve its products.

## Your data stays with you

- Your key, your sign-in, your answers, your reports and the list of changes are on this computer
  only, in a folder called `.ads-agent`. There is no server of ours and nobody counts what you do.
- Ads Agent talks to Google (your account), to your own website (do the pages behind your ads
  open?) and, only if you connect them, to the AI company and to GitHub (the code of your website).
- The AI company gets your shop's name, the campaigns, keywords and searches with their numbers,
  what was changed lately and whether it helped, the addresses of your pages, the name of the folder
  with your website's code, your limits and the skills that are switched on. It never gets your logins or your account number.
- Ads Agent doesn't read names, phone numbers or emails of your customers at all.

## Stop, start again, update, remove

| To | Do this |
|---|---|
| Stop | Press **Quit** on the page |
| Start again | `sh ads-agent-main/start.command` |
| Update | Stop it, then do step 2 again. Your reports, answers and the list of changes stay |
| Remove | `rm -r ~/ads-agent-main ~/.ads-agent` deletes the program and your reports. Then remove its access in [your Google account](https://myaccount.google.com/connections) |

## If something goes wrong

| What you see | What helps |
|---|---|
| No page opens | The terminal window shows a link. Copy it into your browser |
| "command not found" or "No such file" | Open a new terminal window and try again. It must start in your home folder, where `ads-agent-main` is |
| "The download didn't work" | Check your internet connection, then start again |
| Google says the app isn't verified | That app is your own key. Press **Advanced**, then **Go to** and its name |
| Google says this login can't use it | A key only works for the login that made it. Choose that one, or make a new key with the right login |
| Anything else | [Write to us](https://github.com/Loganpxu/ads-agent/issues). Never post the key file or anything from the `.ads-agent` folder |

## What's in this repository

```text
ads-agent/
├── start.command          fetches everything it needs and opens the page
├── skills/            ★   what the AI model knows about running ads. Plain text
│   ├── how-to/            for any shop: looking after ads, finding keywords
│   └── trades/            one kind of shop each: wrap shops so far
├── exam/              ★   made-up shops that show whether a skill or an AI really helps
├── src/ads_agent/
│   ├── connectors/        talk to Google Ads, Search Console, Business Profile, GitHub
│   ├── snapshot/          one exact picture of the account
│   ├── analysis/          the checks: what costs money, what is broken, what is missing
│   ├── memory/            every change, and whether it helped
│   ├── agents/        ★   one folder per AI company: claude, gemini, chatgpt (empty)
│   ├── llm/               the question to the model, and the form of its answer
│   ├── changes/           the only place that writes to Google Ads, with the safety rules
│   ├── report/  web/      the report in plain words, and the page that shows it
│   ├── setup/             connecting, one step at a time
│   └── guide.py       ★   what is missing, what works without it, how to get it
├── docs/                  how it is built, every command, every kind of change
└── tests/                 all offline, no real account needed

★ made for others to add to
```

## Help build it

You don't have to write code. The most useful thing here is what people learned from paying for their own ads.

| You | Add this | Start here |
|---|---|---|
| Run a shop, or ads for one | What you learned, as a skill. A form with four questions is enough | [skills/](skills/README.md) |
| Know another trade: detailing, signs, tires, roofing … | A skill for that trade | [skills/trades/](skills/README.md) |
| Like puzzles | A made-up shop for the exam | [exam/](exam/README.md) |
| Write Python | ChatGPT, the third AI company. The place and the tests are ready | [agents/chatgpt/](src/ads_agent/agents/chatgpt/README.md) |
| Use Windows | A start file like `start.command` | [open an issue](https://github.com/Loganpxu/ads-agent/issues) |
| Found something odd | Tell us. A sentence that confused you counts too | [open an issue](https://github.com/Loganpxu/ads-agent/issues) |

How we work, and what a pull request needs: [CONTRIBUTING.md](CONTRIBUTING.md). If Ads Agent helps you, a star helps
other shops find it.

**More to read:** [commands, rules and files](docs/reference.md) · [how it is built](docs/architecture.md) ·
[the AI companies](docs/agents.md) · [every kind of change](docs/change-types.md) · [security](SECURITY.md) ·
[what's new](CHANGELOG.md)

## License

[MIT](LICENSE): use it, change it, share it, also in a business. Ads Agent is an independent project and has no
connection with Google, Anthropic or OpenAI. You decide what changes in your ads, and you pay Google for them.
