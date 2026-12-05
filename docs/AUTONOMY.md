# Autonomy and operating rules

Cadence runs the routine publishing loop without per-post approval for eligible
content. The owner still needs to connect Instagram, keep the service and
source material available, and review posts that trigger a safety check.

## What the automatic loop does

With live publishing enabled, Cadence polls configured sources, prepares posts,
renders media, assigns audience-timed slots, publishes eligible posts through
Instagram's official Graph API, collects insights, and adjusts future creative
and timing choices. The daily plan targets up to four distinct Reels, one
companion Story after a Reel publishes, and one Carousel on Wednesday and
Friday. The total publishing ceiling is six posts a day. The background workers
render queued work; the scheduler publishes each eligible post at its assigned
time without an approval click.

Posts are paced across active hours. They are not sent as a burst. The
default daily target for new accounts is 6, the setting can be lowered, and
the hard ceiling is 6 per account per day. Reels are limited to four per day;
one Story is queued after a successful Reel when the connected account supports
Story publishing. One Carousel slot is reserved for Wednesday and Friday.
Scheduling applies minimum gaps,
rolling burst limits, and an overnight quiet period. The Instagram API's own
publishing quota is checked at publish time.

## Conditions for live publishing

The dashboard checks these conditions before it enables live mode or autopilot:

- A production secret key and Meta app credentials are configured.
- The media URL is public HTTPS, and a public dashboard has an admin password.
- At least one active account uses the official Graph adapter and has a
  connected Instagram ID and saved access token.
- A saved token is verified as non-expiring or has a recorded expiry more than
  seven days away.
- The scheduler is running.
- Saved Graph tokens are checked against Meta when their recorded expiry is
  unknown. A valid token Meta confirms never expires is recorded separately
  from an unchecked token, so it does not block publishing.

Publishing starts in dry-run mode. Resolve the named setup blockers, preview a
batch, and enable live automatic publishing in the dashboard. Preparing a Reel
batch does not change the account's daily pace. Adjust the daily ceiling in
Settings; Cadence keeps the same Reel, Story and Carousel mix.

## Safety holds

- Health and outcome wording that matches a review rule stays in the approval
  queue, even when autopilot is enabled. This includes rapid weight-loss
  promises, liver or energy benefits, and numeric nutrient comparisons. Review
  its source and wording first.
- Repeated titles, slide copy or source atoms across Reels and carousels are
  held before publishing, including duplicates already in the upcoming queue.
- A weak or unclear Reel hook, an unfulfilled promise, or serial cliffhanger is
  held for repair instead of sent automatically.
- Sensitive subjects and personal medical questions need human judgment.
- A post with a review note cannot be published through the direct publish
  action until it is explicitly approved.
- Automated product replies avoid invented contents and promised outcomes.
- The configured rate is clamped in the API and scheduler; publish limits are
  checked again immediately before sending. When a rate limit or temporary
  setup hold blocks a due post, Cadence moves it to the next safe slot instead
  of retrying and logging the same hold every scheduler tick.

## What still needs an owner

Reconnect credentials when Meta expires or revokes them. Restore service after
hosting, DNS, media-fetch or network outages. Replenish source articles when
there is not enough fresh material to make distinct posts. Review flagged
claims, source quality, major product changes and sensitive audience messages.
Cadence can surface blockers and hold unsafe queued content, but it cannot
renew credentials or make those decisions on the owner's behalf.

If a deploy interrupts a render, the watchdog releases a render that has been
stuck for two hours so it can be tried again. A recoverable post keeps its
scheduled slot unless it is already overdue.

## Practical operating rule

The Home page shows whether Cadence is in preview, live, paused, or waiting on
setup. If it says `Automatic publishing is on`, eligible posts publish on their
scheduled slots. If it says `Finish setup` or a post says `Review source`, fix
the named item. Use `Pause all sending` to stop Instagram posts, replies and ad
changes.
