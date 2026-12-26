# Skills: what shops learned about their ads

The most useful part of Ads Agent isn't code. It is knowing how to run the ads of a small shop: what
to check first, which searches are never customers, when to wait. That knowledge is in this folder, in
short texts. The AI model reads them before it suggests anything.

**Everyone can add to it. You don't need to program.**

| Folder | What belongs in it | What is there |
|---|---|---|
| [`how-to/`](how-to/) | How to run ads, whatever the shop sells | [small-shop-google-ads](how-to/small-shop-google-ads/SKILL.md), [finding-keywords](how-to/finding-keywords/SKILL.md) |
| [`trades/`](trades/) | What one kind of shop sells, who searches for it, and who never buys | [wrap-shop-google-ads](trades/wrap-shop-google-ads/SKILL.md) |

## Share what you know

**You'd rather just tell it?**
[Fill in this form](https://github.com/Loganpxu/ads-agent/issues/new?template=skill.yml). Four questions.

**You know your way around GitHub?**

1. Make a folder for it, like `skills/trades/tint-shop-google-ads/`.
2. Copy [TEMPLATE.md](TEMPLATE.md) into it, call it `SKILL.md`, and fill it in.
3. Look whether anything is missing: `ads-agent skills check skills/trades/tint-shop-google-ads`
4. If you have a key for an AI, find out whether it helps:
   `ads-agent exam skill skills/trades/tint-shop-google-ads`. The AI reviews
   [made-up shops](../exam/README.md) without your skill and with it.
5. Open a pull request, and put the result of the exam in it.

Correcting a line in a skill that is already there helps just as much.

### What makes a good one

- **It comes from doing it.** Say how you know, in the line `based-on`: "Running the ads of one tint
  shop for two years". One shop is fine. Just say so.
- **A rule, and the reason for it.** "Leave an ad alone for two weeks after a change. Before that, a few
  leads more or less are luck."
- **When it doesn't hold.** That is often the part others miss.
- **It is still true next year.** No prices, and nothing that Google changes every few months.
- **It is short.** The model reads every word in every review, and each shop pays for that. 300 words
  are plenty, 1,000 are the most.

### What never belongs in one

- Names of shops or people, email addresses, phone numbers, account numbers
- Your own numbers, like your budget or what a lead costs you. They are private, and wrong for the
  next shop
- Advertising
- Scripts or other files. Only `SKILL.md` is read, and nothing is ever run

### What happens with it

1. GitHub checks the form by itself, with the same check as in step 3.
2. A person reads it. Is it true? Does it hold for other shops too?
3. It comes with the next version, switched off. Every owner sees it in the list and can switch it on.
4. Once it has proven itself, in the [exam](../exam/README.md) and in real shops, it is on from the
   start.

## Only for your own shop

Some things hold only for you: "We don't wrap boats", or "Most of our customers come from the next
town". Write those down too:

```bash
ads-agent skills new my-shop
```

That one stays on your computer, in the folder `~/.ads-agent/skills/`, and an update doesn't touch it.
Only the AI company you chose gets to read it. Don't put customers' names in it.

`ads-agent skills` shows what the model reads. `ads-agent skills off NAME` switches one off. If you
start Ads Agent with `start.command`, type `sh ads-agent-main/start.command skills` instead of
`ads-agent skills`.

## What a skill can't do

A skill is advice for the model, and nothing more. Whatever it says, the program itself makes sure that
the model can't touch what you pay or what your ads say, that every change passes the safety rules, and
that nothing happens before the owner's yes.

Notes in `<!-- -->` and invisible characters are taken out before the model reads a skill, so nobody
can hide something there. Still, read a skill from someone else before you put it on your computer.

## In other apps

These folders follow an open standard, [Agent Skills](https://agentskills.io). So the same skill can
help in a chat about your ads somewhere else. Copy its folder to

- `~/.claude/skills/` for [Claude Code](https://code.claude.com/docs/en/skills),
- `~/.agents/skills/` for [ChatGPT's Codex](https://learn.chatgpt.com/docs/build-skills) and
  [Google's Antigravity](https://antigravity.google/docs/skills).
