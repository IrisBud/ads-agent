# Security

ads-agent holds sign-ins that can change a Google Ads account, so security reports
are taken seriously.

## Reporting a problem

Please **don't open a public issue**.
[Report it privately](https://github.com/Loganpxu/ads-agent/security/advisories/new) on GitHub, with steps
to reproduce. You'll get an answer within a few days.

## How secrets are handled

- Secrets live only in `~/.ads-agent/secrets.json`, written with `0600` permissions in a
  `0700` folder. Settings without secrets are in `settings.json`.
- `GITHUB_TOKEN` and the key of the AI company can come from the environment instead.
- Google sign-in uses your own Desktop OAuth client with a loopback redirect and PKCE.
  Refresh tokens never leave your computer except to Google's token endpoint.
- The audit log, the run folders and the memory of changes hold ids, actions, numbers and Google's
  answers, never tokens. Google's change history also names the person behind each change; that field
  isn't asked for.
- The model receives a compact fact table: no tokens, no customer id, no raw API rows. Text from
  search terms and web pages is marked as data in the prompt, and every proposal is checked by code
  before it can run.
- The keyword list (`keywords/`) holds what people searched and how often, never who.
- A skill is text for the model, and only text: nothing in its folder is run, and what a reader
  can't see (notes, invisible characters) is taken out. Whatever a skill says, the model can still
  only propose the few kinds of changes that the code allows. A person reads every skill before it
  comes with Ads Agent, and a new one starts switched off.
- The page of `ads-agent start` is served to this computer only (`127.0.0.1`). Each start has a new
  secret in its link, and the page never receives a key or a sign-in. More in
  [docs/architecture.md](docs/architecture.md#the-page).
- `start.command` downloads uv, Python and the libraries over https and checks each against a
  fingerprint before using it. It writes only into the folder `.tools` next to itself.

## Recommended token scopes

| Credential | Scope |
|---|---|
| GitHub | Fine-grained token, one repository, *Contents: Read-only* |
| Google | `adwords`, and if connected `webmasters.readonly` and `business.manage` (Google has no read-only one), asked for at sign-in |
| The AI company | A key used only for ads-agent, so it can be switched off on its own |

## Supported versions

Only the latest release gets fixes while the project is in beta.
