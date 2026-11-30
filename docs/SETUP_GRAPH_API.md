# Connecting Instagram (official Graph API)

This is the one genuinely fiddly part of the setup. It is a 20-minute job, once
per set of accounts, and after it you never touch Meta's console again.

## What you need first

1. **An Instagram Business or Creator account.** In the Instagram app:
   Settings → Account type and tools → Switch to professional account.
   The publishing API does not work on personal accounts.

2. **A Facebook Page, linked to it.** Instagram requires this even though you
   will never post to the Page. Create an empty one if you have to, then:
   Instagram app → Settings → Accounts Centre → add the Page.

## Create the Meta app

1. Go to <https://developers.facebook.com/apps> → **Create App**.
2. Use case: **Other** → type: **Business**.
3. Add the **Instagram** product (and **Facebook Login for Business**).
4. From **App settings → Basic**, copy the App ID and App Secret into `.env`:

```ini
META_APP_ID=...
META_APP_SECRET=...
META_WEBHOOK_VERIFY_TOKEN=any-random-string-you-invent
```

## One choice that cannot be changed later

Add **Facebook Login for Business**, not Instagram Login. Both produce a
token that publishes, so the difference is invisible until it matters:
Meta's `/ig_audio` endpoint - the only lawful way to put Instagram's
trending music on a Reel - is available on Facebook Login and Unified
Login, and is **not available on Instagram Login**. An account connected
the wrong way falls back to the local royalty-free library forever.

`python run.py connect` probes the catalogue and tells you which one you
ended up with, so you find out in the first minute rather than in a month.

## Permissions

Request these. In development mode they work on accounts with a role on the
app, which is enough for your own accounts — you only need App Review if you
intend to manage accounts you do not control.

| Permission | What breaks without it |
|---|---|
| `instagram_basic` | everything |
| `instagram_content_publish` | publishing |
| `instagram_manage_comments` | reading comments, public replies |
| `instagram_manage_messages` | **the DM funnel** |
| `instagram_manage_insights` | metrics, so the learner never learns |
| `pages_show_list`, `pages_read_engagement` | finding the linked Page |

## Get a token and connect — one step

1. Open the **Graph API Explorer**, pick your app, tick the permissions above,
   and **Generate Access Token**. This token expires in about an hour, which is
   fine: it only has to survive the next command.

2. Hand it to Cadence:

```bash
python run.py connect PASTE_THE_TOKEN
```

That exchanges it for a 60-day token, finds the Facebook Page and the
Instagram Business account behind it, checks every permission by name, probes
Instagram's music catalogue, verifies through the same adapter the scheduler
uses, and stores the result encrypted. Add `--probe` to see the report without
saving anything, or `--handle NAME` if the token reaches more than one account.

The same thing is in the dashboard: **Settings → Connection…**, paste the
token, leave the two optional fields blank.

It refuses to store a token that is missing a permission it depends on. A
connection that looks healthy and cannot publish is worse than no connection,
because the failure then arrives days later as posts that never went out.

<details>
<summary>Doing it by hand instead</summary>

```bash
# 1. exchange for a 60-day token
curl -s "https://graph.facebook.com/v22.0/oauth/access_token\
?grant_type=fb_exchange_token\
&client_id=APP_ID\
&client_secret=APP_SECRET\
&fb_exchange_token=SHORT_LIVED_TOKEN"

# 2. list your Pages
curl -s "https://graph.facebook.com/v22.0/me/accounts?access_token=LONG_TOKEN"

# 3. read the Instagram account off the Page
curl -s "https://graph.facebook.com/v22.0/PAGE_ID\
?fields=instagram_business_account&access_token=LONG_TOKEN"
```

Step 3 returns `instagram_business_account.id`, a 17-digit number. Paste it and
the long-lived token into **Settings → Connection…**.
</details>

Tokens are encrypted at rest with `CADENCE_SECRET_KEY`.

> **Renewal.** A 60-day token has to be refreshed. Cadence warns in the
> dashboard when one is within a week of expiring; generate a fresh token in
> the Explorer and run `python run.py connect` again.
>
> To stop thinking about it, use a **System User** token instead
> (Business Settings -> System Users -> Generate token). Those do not
> expire, and `connect` reports `never expires` when it sees one.

## Webhooks (optional, recommended)

Without this the DM funnel runs on a 5-minute poll. With it, it fires in
seconds — which matters, because a reply that lands while someone is still
looking at your post converts far better than one that arrives later.

1. In your app: **Instagram → Webhooks → Subscribe** to the `comments` field.
2. Callback URL: `https://yourdomain.com/webhooks/instagram`
3. Verify token: whatever you put in `META_WEBHOOK_VERIFY_TOKEN`.

Cadence verifies the `x-hub-signature-256` header against your app secret and
rejects anything unsigned.

## The thing that catches everyone

**Instagram fetches your media from a public URL.** It will not accept an
upload. So:

- `CADENCE_PUBLIC_URL` must be a real, publicly reachable HTTPS domain
- it must serve `/m/<filename>` (nginx does this straight from disk)
- `http://localhost:8080` **cannot work**, and `run.py doctor` flags it

If publishing fails with a media error, this is almost always why. Check that
`curl -I https://yourdomain.com/m/<some-rendered-file>.jpg` returns 200 from
outside your network.

## Limits worth knowing

- **Publishing**: Meta's docs say 50 in one place and 100 in another; Cadence
  enforces 25/day locally and also queries the live
  `content_publishing_limit` endpoint. You want 1–3/day anyway.
- **Reels**: 3 s to 15 min, ≤ 300 MB. Only Reels under 3 minutes are eligible
  to be recommended to non-followers, so the renderer caps at 90 s.
- **Carousels**: 2–10 items.
- **Containers** expire 24 h after creation if never published.
- **Private replies**: one per comment, within 7 days of it.
- **Stories**: no caption, no interactive stickers via the API.
- **Hashtag search**: 30 unique tags per 7 days per account, which is why
  Cadence ships a curated bank instead of querying live.
