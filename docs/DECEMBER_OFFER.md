# December offer: Blog-to-Instagram Content Sprint

This is a productized service using Cadence's article-to-content workflow. It
is designed for coaches, educators, and small brands that already have useful
public articles or educational pages and need a month of Instagram ideas they can record themselves.

## The offer

**30-Day Blog-to-Instagram Content Sprint — US$229, paid before work begins.**

The client sends up to four public article or educational-page URLs. Within five working days, they
receive an editable document with:

- 12 original Reel scripts, each with a hook, short voiceover, on-screen text,
  and an appropriate call to action;
- 12 matching captions with a small, relevant hashtag set;
- 4 slide-by-slide carousel outlines;
- a four-week posting calendar and links back to the source pages; and
- one round of revisions.

The client records and publishes the posts. Filming, account access, publishing,
paid advertising, and reach or sales guarantees are outside the scope. Avoid
unsupported health or income claims. Keep source links with the deliverables;
leave claims out if they cannot be checked against the cited article.

## Revenue target

Three clients at US$229 is **US$687 gross**. Payment and currency conversion fees
come out of that, so this is a working target rather than a promise of $500 net.
Use the payment option already available to you and confirm its fees and payout
timing before accepting a booking. Take payment upfront; offer a short article
sample before asking someone to buy rather than doing the full pack for free.

## Publish the offer page

1. To make WhatsApp the primary booking option, set `CADENCE_SERVICE_WHATSAPP`
   in `.env` to your number in international format with digits only (for
   example, `263771234567`). This is optional; the buttons fall back to a
   prefilled email request at `ebubechiezugwu@gmail.com` when no number is set.
2. Deploy Cadence to publish the `/offer` page. It is currently only present in
   this workspace, so do not send a public-page link until deployment succeeds.
3. Make sure the public site uses HTTPS before sending the link to prospects.
4. Replace the US$229 price or December wording in `cadence/web/offer.html` if
   your capacity, currency, or delivery terms change.

The contact number is read when the app starts. Restart Cadence after changing
`.env`. Never put an Instagram password or access token in the public page.

## Find the first three clients

Use the zero-ad prospecting schedule and sample-first outreach in
[NO_ADS_LAUNCH.md](NO_ADS_LAUNCH.md). No public website or paid hosting is
required to send the offer sheet and one-sample preview directly.

Personalize this note before sending:

> Hi [name] — I read your post about [specific topic]. The section on [specific
> detail] could make a clear short Instagram script. I’m offering a five-day
> content sprint: 12 Reel scripts and captions, four carousel outlines, and a
> month calendar from up to four of your articles or educational pages. It’s US$229, and you record
> and publish the posts. Would one free sample script and caption from an
> article be useful?

If they ask for a sample, send one script with the original page linked and
label it as a sample. If they want to proceed, confirm their four URLs, handle,
audience, brand voice, sensitive topics, payment, and the delivery date in
writing. For the current outreach, do not follow up unless a prospect replies;
all messages already sent or scheduled promised that. For future outreach, only
offer a follow-up if the initial message says so, and honor any stop request.
Use [CONTENT_SPRINT_SALES_REPLIES.md](CONTENT_SPRINT_SALES_REPLIES.md) for the
sample, order, payment, and decline replies.

## Fulfilment checklist

- Confirm all four URLs are public and relevant to the customer's audience.
- Note each source URL beside the ideas it supports.
- Draft the 12 scripts and 4 carousel outlines; remove duplicates and factual
  claims that the source does not support.
- Send the short direction outline for approval before completing the pack.
- Deliver an editable document within the agreed five working days.
- Apply one revision round and confirm the client has received the final files.
