# Change types

A change in `plan.json` is our own small JSON object, not a raw API call. Code checks
every field and builds the Google Ads `MutateOperation` itself, so a hand-edited or
model-written plan can never send something the rules don't allow.

```json
{
  "id": "chg-001",
  "action": "add_negative_keyword",
  "source": "model",
  "finding_id": "search_term-3f2a9c1b0d",
  "reason": "DIY searches buy kits, not installs",
  "campaign_id": "1234567",
  "keyword_text": "diy",
  "match_type": "PHRASE",
  "status": "proposed"
}
```

**Statuses:** `proposed` → `validated` (dry run passed) → `applied` (sent and read back).
Or `blocked` (a rule says no, see `blocked_reason`), `skipped` (already in effect in
the account), `failed` (Google rejected it, or the read-back didn't match).

## Rules that apply to every change

- **Model proposals** (`"source": "model"`) must name a `finding_id` from this run, and
  the finding must list the action in its `allowed_actions`.
- Nothing in `rules.protected_campaign_ids`, and no pause or negative for a word in
  `rules.protected_keywords`.
- **From the model:** nothing changed in the last `rules.recent_change_days` days (from the
  account's change history).
- **From the model: a choice, not a clean sweep.** When its negative keywords would stop at least 9 of
  10 searches without a lead, all of them are `blocked`: some of these people may still become
  customers. That counts from five such searches on. Searches that Ads Agent's own word lists know as
  junk (jobs, DIY) don't count, and their negatives stay.
- **One change at a time.** While an earlier change in the campaign is still being compared, or the
  campaign is half of a running test, a change that would mix with it is `blocked` when it comes from
  the model. One of the owner's gets a `caution`: `apply` shows it and asks, even with `--yes`.
  Negative keywords, click price limits, ad text and the shared budget reach both halves of a test
  and don't disturb it. Negatives, callouts, promotions, new ads and ad text don't disturb the
  comparison after a change ([Looking back](architecture.md#looking-back)).
- **A lot more money is asked twice.** `ask_again` says why, and the owner types the amount again,
  even with `--yes`.
- The policy check runs when the plan is made **and again** right before applying, on settings and
  ad texts that were just read again.
- Apply order: already in effect? → live check (some types) → dry run (`validateOnly`) →
  your OK → live check again → apply → read back. If something was changed in Google Ads while the
  question was open, nothing is sent. A change with several operations (a new ad group with its
  keywords and ad, an asset and its link) goes in **one atomic mutate**: all or nothing.
- Any change with a `url` for people to land on needs a passing, non-redirecting live
  check of that page from the last hour.

## `add_negative_keyword`

Adds a campaign-level negative keyword. Proposed by the agent or the owner.

| Field | Required |
|---|---|
| `campaign_id`, `keyword_text`, `match_type` (`EXACT` or `PHRASE`) | yes |

Blocked when: `BROAD`; more than 10 words or 80 characters; the campaign isn't in the
snapshot; the negative already exists; it would stop one of the campaign's enabled keywords
(by Google's matching: the PHRASE negative "car wrap" also stops the keyword "car wrap denver");
it would block a search term that converted in this period.

```json
{"campaignCriterionOperation": {"create": {
  "campaign": "customers/{cid}/campaigns/{campaign_id}",
  "negative": true,
  "keyword": {"text": "diy", "matchType": "PHRASE"}}}}
```

Read back: the negative is listed on the campaign.

## `pause_keyword`

Pauses a keyword. Pausing is one click to undo; removing isn't, so there is no remove.

| Field | Required |
|---|---|
| `ad_group_id`, `criterion_id` | yes |

Blocked when: the keyword isn't enabled. From the model also when:

- it brought a lead in this period or in the one before;
- a way of counting leads is silent: no form, or no call, was counted in the whole period. Then a lead
  may have come, and nobody knows;
- fewer than 3 leads were due by now. How many were due: as many as the same number of clicks bring in
  its campaign, each period at its own rate. Or as many as its cost should have bought, when
  `rules.target_cpa` says what a lead may cost.

Why 3: when three were due and none came, luck alone explains it in at most 1 of 20 cases. Under
`rules.min_clicks_to_judge_keyword` clicks, a keyword isn't judged by its clicks at all.

```json
{"adGroupCriterionOperation": {
  "update": {"resourceName": "customers/{cid}/adGroupCriteria/{ad_group_id}~{criterion_id}", "status": "PAUSED"},
  "updateMask": "status"}}
```

Read back: the keyword's status is `PAUSED`.

## `update_sitelink_url`

Points a sitelink at a new URL.

| Field | Required |
|---|---|
| `asset_id`, `url` | yes |

Blocked when: the URL isn't `https://`; it's already the sitelink's URL; there is **no
passing live check of that exact URL from the last hour**. The check loads the page,
requires status 200, no `noindex`, and, for a `#section` URL, an element with that id
in the page. `analyze` and `apply` both run the check themselves.

```json
{"assetOperation": {
  "update": {"resourceName": "customers/{cid}/assets/{asset_id}", "finalUrls": ["https://…"]},
  "updateMask": "finalUrls"}}
```

Read back: the asset's final URLs equal `[url]`.

## `set_keyword_final_url`

Sends one keyword's clicks to a page made for it (a keyword-level final URL overrides
the ad's). The usual fix for a low Quality Score caused by a general landing page.
The agent may propose it only for a `quality_scores` finding.

| Field | Required |
|---|---|
| `ad_group_id`, `criterion_id`, `url` | yes |

Blocked when: the keyword isn't in the snapshot; the URL isn't `https://`; the keyword
already uses it; there is no passing live check of that exact URL from the last hour,
or the URL redirects somewhere else.

```json
{"adGroupCriterionOperation": {
  "update": {"resourceName": "customers/{cid}/adGroupCriteria/{ad_group_id}~{criterion_id}",
             "finalUrls": ["https://…"]},
  "updateMask": "finalUrls"}}
```

Read back: the keyword's final URLs equal `[url]`. Undo: clear the keyword's final URL.

## `set_search_partners`

Turns Google's search partner sites on or off for a Search campaign. The agent may only
propose `"enabled": false`, and only to answer a `search_partners` finding (partners
cost at least `min_cost_to_flag_search_term` with no conversion). Turning partners on is
the owner's call.

| Field | Required |
|---|---|
| `campaign_id`, `enabled` | yes |

Blocked when: the campaign isn't in the snapshot or isn't a Search campaign; partners
are already in that state; `enabled` is `true` and `"source"` isn't `"owner"`.

```json
{"campaignOperation": {
  "update": {"resourceName": "customers/{cid}/campaigns/{campaign_id}",
             "networkSettings": {"targetSearchNetwork": false}},
  "updateMask": "networkSettings.targetSearchNetwork"}}
```

Read back: `campaign.network_settings.target_search_network` equals `enabled`.

## `set_campaign_budget` (owner only)

Sets a campaign's daily budget, also that of the campaigns that share it. **The agent can never
propose this**; the schema doesn't offer it and the policy blocks it if it appears.

| Field | Required |
|---|---|
| `campaign_id`, `daily_budget` (account currency) | yes |

Blocked when: `"source"` isn't `"owner"`; it isn't above zero.

Asked twice when: it is more than `rules.max_budget_change_pct` (default 20%) above the current
budget; or it is a raise and all running campaigns together could then cost more in a month than
`shop.monthly_budget` (30.4 days, with 2% to spare). A lower budget always passes.

```json
{"campaignBudgetOperation": {
  "update": {"resourceName": "customers/{cid}/campaignBudgets/{budget_id}", "amountMicros": "55000000"},
  "updateMask": "amountMicros"}}
```

Read back: the campaign's budget equals the new amount.

## `set_click_limit` (owner only)

Sets the most one click may cost in a campaign (Google: "max. CPC bid limit"). It exists only for
campaigns that go for as many clicks as possible ("Maximize clicks", `TARGET_SPEND` in the API).
**The agent can never propose this** either.

| Field | Required |
|---|---|
| `campaign_id`, `click_limit` (account currency) | yes |

Blocked when: `"source"` isn't `"owner"`; the campaign has another way of bidding, or shares its
bidding strategy with others; it isn't above zero; one click could cost more than the budget of a
whole day.

Asked twice when: it is more than `rules.max_budget_change_pct` (default 20%) above the current
limit.

While a test runs in the campaign, both halves get the limit in one mutate.

```json
{"campaignOperation": {
  "update": {"resourceName": "customers/{cid}/campaigns/{campaign_id}",
             "targetSpend": {"cpcBidCeilingMicros": "6500000"}},
  "updateMask": "targetSpend.cpcBidCeilingMicros"}}
```

Read back: every campaign it went to has the new limit.

## `add_keyword`

Adds a keyword to an existing ad group. The agent may propose it for a `search_console`
finding (a search that shows the site on Google but matches no keyword).

| Field | Required |
|---|---|
| `ad_group_id`, `keyword_text`, `match_type` (`EXACT` or `PHRASE`, never `BROAD`) | yes |
| `url` (keyword-level final URL) | no |

Blocked when: the ad group already has it; a campaign or ad-group negative would block
it; the text is over 10 words or 80 characters, or has quotes or other odd characters.

Read back: the ad group has a keyword with this text and match type.

## `create_ad_group` (owner only)

A new ad group in a Search campaign with its keywords and one responsive search ad,
sent as one atomic mutate. The ad group uses the temporary id `-1`, so the keywords
and the ad can point at it before it exists. No bid is set: the campaign's bid
strategy decides.

| Field | Required |
|---|---|
| `campaign_id`, `name`, `url`, `keywords` (1-20 `{"text", "match_type"}`, EXACT or PHRASE) | yes |
| `headlines` (3-15, up to 30 characters), `descriptions` (2-4, up to 90) | yes |
| `path1`, `path2` (one word each, up to 15 characters) | no |

Blocked when: the campaign isn't Search; an ad group with that name exists; a keyword
is BROAD, listed twice or blocked by a campaign negative; the ad text breaks a limit.

To **move keywords** here: apply this first, then pause the originals with owner
`pause_keyword` changes (the owner's pauses skip the performance rules).

Read back: the campaign has an ad group with this name.

## `create_responsive_search_ad` (owner only)

A new responsive search ad in an existing ad group. Same ad fields and limits as above.
To replace an ad, add the new one, then `pause_ad` the old one.

Read back: the ad group has a responsive search ad with these headlines and this URL.

## `change_ad_text` (owner only)

Gives lines of a responsive search ad another text. The ad stays the same ad and keeps its history;
only Google's review starts again.

| Field | Required |
|---|---|
| `ad_id`, `lines` (`[{"old", "new"}]`, headlines or descriptions) | yes |
| `end_date` (YYYY-MM-DD, the last day the new lines show) | no |

Blocked when: `"source"` isn't `"owner"`; the ad doesn't have the old line any more, or already has
the new one; the new line is longer than 30 characters (a headline) or 90 (a description), has a
phone number or the same sign twice in a row ("!!"); there is a `start_date`: the text changes right
after the yes.

Google takes the text of an ad only as a whole. So the ad is read right before the dry run, and
again after the yes, and all other lines go back as they are, with their fixed places. While a test
runs in the campaign, the copy of the ad in the other half gets the same lines in the same mutate.

```json
{"adOperation": {
  "update": {"resourceName": "customers/{cid}/ads/{ad_id}",
             "responsiveSearchAd": {
               "headlines": [{"text": "Car Wraps", "pinnedField": "HEADLINE_1"}, {"text": "…"}],
               "descriptions": [{"text": "…"}]}},
  "updateMask": "responsiveSearchAd.headlines,responsiveSearchAd.descriptions"}}
```

Read back: the ad has the new lines and no longer the old ones.

**With an `end_date`** the old line goes into `memory/` together with the last day. From the day
after, each run puts a change with the id `back-…` into the plan that brings the old line back, as
long as the ad still has the new one (`changes/put_back.py`). It is the owner's own change, because
the owner set the day, and it waits for a yes like every other. A line that replaces another one
with a last day leads back to the same old line. `ads-agent edit` can also give a line that is in
the ad already a last day, another one, or none again, without sending anything.

## `pause_ad` (owner only)

| Field | Required |
|---|---|
| `ad_group_id`, `ad_id` | yes |

Blocked when: the ad isn't enabled, or (checked live, right before sending) it is the
ad group's last enabled ad, or no other enabled ad there is approved yet.

## `add_promotion` (owner only)

A promotion asset ("20% off Ceramic coating jobs") linked to a campaign: the asset
(temporary id `-1`) and the link go in one mutate.

| Field | Required |
|---|---|
| `campaign_id`, `text` (what it's for, up to 20 characters), `percent_off` (1-90), `end_date`, `url` | yes |
| `start_date` (YYYY-MM-DD, today or later; leave out to start now) | no |

Read back: the campaign has a promotion with this text and end date.

## `add_callout` (owner only)

A callout ("Spring Tint From $149", up to 25 characters) on a campaign, with optional
`start_date` / `end_date`. Campaign level on purpose: a callout on an ad group would
replace all the campaign's callouts for that ad group.

| Field | Required |
|---|---|
| `campaign_id`, `text` | yes |

Read back: the campaign has a callout with this text.

## Making your own change

`ads-agent edit` asks for a click price limit, a budget or a line of text, step by step. It adds the
change to the latest plan and runs it.

For everything else, open the run's `plan.json` (`ads-agent plan` prints its path) and add an entry
with `"source": "owner"` and a new id:

```json
{"id": "own-1", "action": "add_callout", "source": "owner",
 "campaign_id": "1234567", "text": "Spring Tint From $149", "end_date": "2027-01-01"}
```

Then dry-run and apply it:

```bash
ads-agent apply -c own-1 --dry-run
ads-agent apply -c own-1
```

## Not supported, on purpose

Removing anything (a click price limit too: without one, Google may pay any price for a click),
another way of bidding, bids for single keywords, a fixed place for a line of an ad, applying
Google's recommendations, billing, users and account links. These stay with the owner in the Google
Ads UI.
