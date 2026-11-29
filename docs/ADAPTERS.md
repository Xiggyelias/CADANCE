# Adapters: official vs private

Cadence can talk to Instagram two ways. This document exists so the choice is
made with open eyes.

## Short version

**Use the Graph adapter.** It is the default, and it does everything that makes
money in this system. The private adapter buys you three capabilities, two of
which will cost you the account and the third of which you can do by hand in
four seconds.

## What each can do

| | Graph (official) | Private (instagrapi) |
|---|---|---|
| Publish Reels / carousels / images / Stories | yes | yes |
| Insights (reach, saves, sends, watch time) | yes | partial, unreliable |
| Read comments, reply publicly | yes | yes |
| **DM someone who commented** (Private Replies) | **yes** | yes |
| DM someone who never contacted you | no | yes |
| Follow / unfollow programmatically | no | yes |
| Write the link in your bio | no | yes |
| Violates the Instagram ToS | **no** | **yes** |
| Can get the account permanently disabled | no | **yes** |

## What "violates the ToS" actually means here

The private adapter signs in with your username and password and pretends to be
the Instagram mobile app. Realistic outcomes, roughly in order of likelihood:

1. **Action block** — following, liking or DMing stops working for hours or days.
2. **Feature block** — one capability disabled for weeks.
3. **Forced re-verification** — checkpoint loops, SMS/email codes on every login.
4. **Reach suppression** — the account keeps working but stops being distributed.
   You will not be told this happened.
5. **Permanent disablement** — the account and its audience are gone. Appeals
   for automation-flagged accounts rarely succeed.

Risk scales with volume and with how "unhuman" the pattern looks. Publishing
through it occasionally is low risk. Mass-following is high risk. Cold DM
blasting is the highest risk there is.

## Why you do not need it

**Cold DMs.** The comment-to-DM funnel converts better than cold outreach, by a
wide margin, because the recipient asked. Unsolicited DMs to strangers mostly
get marked as spam, which damages your account's standing with Instagram even
when it does not trigger a block.

**Follow/unfollow.** It still "works" in the sense that follow-back rates are
non-zero. But follow-churn audiences do not buy — they followed a notification,
not your content. For a blog selling $13 guides, 500 engaged followers beat
5,000 churned ones, and Cadence's reward function is built around that.

**Bio link.** You paste one URL into Instagram **once**. That is what the
hosted link-in-bio page is for: the URL never changes again, and you reorder
what sits behind it from the dashboard.

## If you enable it anyway

Your call. It is your account. If you do:

```bash
pip install -r requirements-private.txt
# .env:
CADENCE_ENABLE_PRIVATE_ADAPTER=true
```

Then, seriously:

- **Use a secondary account first.** Not the one with your audience on it.
- **Keep the session file.** Cadence persists and reuses it. A fresh login from
  a new device fingerprint is what triggers most checkpoint loops.
- **Leave the rate limits alone.** They are already conservative.
- **Do not raise the follow/DM caps.** They are the two riskiest actions.
- **Expect to re-verify by hand.** When Instagram throws a challenge, Cadence
  marks the account `error` and stops. Resolve it in the app, then reconnect.
- **Never run it behind a datacentre proxy** you share with other automation.
  Shared proxy IPs are heavily flagged.

## Mixing them

You can run one account on Graph and another on private — the adapter is a
per-account setting. A reasonable split, if you insist on the private adapter:
your real account on Graph, an experimental one on private.

The dashboard greys out controls an adapter cannot support, so you never queue
something that is going to fail.
