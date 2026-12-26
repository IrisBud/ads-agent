# Connecting Google, the longer way

Start with the page of Ads Agent (`sh start.command`): it opens the right Google page and leads
you through it. This guide is for when

- Google's page looks different or doesn't let you make a key,
- your Google Ads is on one login and your Business Profile or Search Console on **another**, or
- you want to know what the key is and why it is needed.

Everything here is free. **Never add a card or a billing account to the Google project.**

## Why a key?

Google wants to know which program reads your ads. So every shop makes its own small "project" at
Google, with a key file for Ads Agent. The key alone opens nothing: you still sign in with your
own login. Nothing goes through us or anyone else.

## The short way

1. Open [Google's page for a personal key](https://console.cloud.google.com/auth/overview/personal?clientType=desktop&isAgent=true)
   and sign in with the login you use for Google Ads.
2. "Desktop app" is already chosen. Accept the terms and press **Continue**.
3. Press **Download JSON**.

Such a key works only for the login that made it, and it doesn't run out after a week.

## The longer way

It gives you a key that works for more than one login.

**1. A project.** Open [console.cloud.google.com](https://console.cloud.google.com/), press the
project list at the top, then **New project**. Any name is fine, for example `Ads Agent`. Press
**Create** and choose the new project in the list.

**2. Switch on the services.** Open
[this page](https://console.cloud.google.com/flows/enableapi?apiid=googleads.googleapis.com,searchconsole.googleapis.com,mybusinessaccountmanagement.googleapis.com,mybusinessbusinessinformation.googleapis.com,businessprofileperformance.googleapis.com),
check that your project is chosen, and confirm. It switches on Google Ads, Search Console and the
three services of the Business Profile. Ads Agent can also show you a button for each one later.

**3. Say who the app is for.** Open [Google Auth Platform](https://console.cloud.google.com/auth/overview)
and press **Get started**:

- App name: `Ads Agent`. Support email: your own. **Next**.
- Audience: **External**. **Next**.
- Contact email: your own. **Next**. Agree to the policy, **Continue**, then **Create**.

**4. Publish it.** Open **Audience** and press **Publish app**, then confirm.

Don't skip this one. While the app is on "Testing", Google ends every sign-in after 7 days. An app
that only you use needs no check by Google.

**5. Make the key.** Open **Clients**, press **Create client**, choose **Desktop app** and give it a
name. If Google asks whether an AI-powered agent uses it, tick that. Press **Create**, then
**Download JSON**.

**6. Give it to Ads Agent.** Drop the file on the page, or drag it into the window of
`sh start.command setup --only google`. Then sign in. Google now says *"Google hasn't verified this
app"*, because the app is your own: press **Advanced**, then **Go to Ads Agent**.

The file is like the key to your shop. Never send it to anyone. Ads Agent keeps its own copy in
`~/.ads-agent/secrets.json`, which only your login on this computer can read, so you can delete the
download.

## Two different logins

The easy way is to let the login you use for Google Ads into the other two. Then one key and one
sign-in are enough:

- Search Console: **Settings → Users and permissions → Add user**.
- Business Profile: open your profile on Google, then **Business Profile settings → People and
  access → Add**. *Manager* is enough.

If you'd rather keep the logins apart, make the key the longer way and connect with
`sh start.command setup --only google`. It asks for each login in turn.

## When Google wants one more thing

Ads Agent checks each service and names what is missing. These are the usual ones:

| What it says | What to do |
|---|---|
| Your project may only read test accounts | Open [Google Ads API → Overview](https://console.cloud.google.com/google/ads-apis/overview) and press **Upgrade access level**, then **Explorer**. It is free, and Google says yes by itself in most cases |
| Google wants its terms accepted | On the same page, accept the terms of the Google Ads API |
| A service is switched off | Press the button next to it, then **Enable**. It can take a few minutes |
| The Business Profile needs Google's permission | Google allows each project by hand. Fill in the [request form](https://developers.google.com/my-business/content/prereqs). Until then the report works without it |
| This login can't open any Google Ads account | In Google Ads, open **Admin → Access and security** and check which login is listed. Sign in with that one |
| No website in Search Console | Your site has to be [added there](https://search.google.com/search-console) with this login first |
| This sign-in ends in 7 days | The app is still on "Testing": step 4 above, then sign in once more |
| This login can't use the key | A key from the short way only works for the login that made it |

If a manager account (MCC) opens your Google Ads, choose your shop in the list; Ads Agent finds the
way through the manager by itself.

## What Ads Agent asks Google for

| Permission | Why |
|---|---|
| Google Ads (`adwords`) | Read the account, and make the changes you say yes to |
| Search Console (`webmasters.readonly`) | Read which searches show your website |
| Business Profile (`business.manage`) | Read calls and searches from Google Maps. Google has no read-only version of this permission; Ads Agent never writes to the profile |

The sign-in happens in your own browser and comes back to an address on your own computer
(`127.0.0.1`), with PKCE: the way Google recommends for programs on a computer.

## Taking the access away

Remove the app in [your Google account](https://myaccount.google.com/connections), and delete
`~/.ads-agent/secrets.json`.
