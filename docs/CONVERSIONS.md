# Wiring sales back in

This is the step most people skip, and it is the one that makes the system
smarter than a scheduler. Without it, Cadence optimises for reach. With it, it
optimises for **revenue**.

## How attribution works

```
post → caption CTA → /l/<slug> → click recorded → your storefront → sale
                                       ↓                              ↓
                                   links table                   POST /c/<token>
                                       └──────── matched ────────────┘
                                                    ↓
                                            conversions table
                                                    ↓
                                     the learner's reward function
```

Every outbound link goes through `/l/<slug>`, which records the click and
redirects with UTM parameters attached. When your storefront tells Cadence a
sale happened, it attaches that sale to the link — and therefore to the post.

Attribution is **last-touch within 7 days**, matched on the product name. It is
not perfect and does not pretend to be. It is enough for the bandit to tell
which content sells.

## Your webhook URL

Dashboard → **Funnel** → copy the conversion webhook. It looks like:

```
https://yourdomain.com/c/10b85ed32e6f6eaf7d29ee57
```

The token is derived from `CADENCE_SECRET_KEY`, so it survives a database
restore and rotates if you rotate the secret.

## Payload

`POST` JSON or form-encoded. Only `value` is required.

```json
{
  "value": 12.99,
  "currency": "USD",
  "product": "Clear Skin Reset",
  "ref": "order_12345",
  "slug": "ab12cd3"
}
```

| Field | Notes |
|---|---|
| `value` | Also accepted as `amount` or `total`. `$` and commas are stripped. |
| `product` | **Must match the link's Product field** for fallback attribution. |
| `ref` | Order ID. Used to de-duplicate — resends are safe. |
| `slug` | If your storefront can pass it through, attribution is exact. |

## Selar

Selar supports a custom webhook per product (Dashboard → Product → Integrations).
Point it at your conversion URL. Map:

| Selar field | Cadence field |
|---|---|
| `amount` | `value` |
| `product_name` | `product` |
| `reference` | `ref` |

If Selar's payload field names differ from the above, Cadence already accepts
`amount`, `total`, `product_name`, `order_id` and `id` as aliases — so in most
cases the raw payload works unmodified.

Make the **Product** field on your Cadence link exactly match the product name
Selar sends. That one string is what links a sale to a post when no slug comes
through.

## Gumroad

Settings → Advanced → Ping URL. Gumroad posts form-encoded with `price` in
cents — add a tiny mapper, or set the link's product name to match `product_name`
and let the 7-day fallback do the work.

## Payhip

Settings → Integrations → Webhooks → `sale` event.

## Testing it

```bash
curl -X POST https://yourdomain.com/c/YOUR_TOKEN \
  -H 'content-type: application/json' \
  --data '{"value":12.99,"product":"Clear Skin Reset","ref":"test-1"}'
```

Expect `{"ok":true,...}`. Check **Funnel** — the link should show one sale.
Send it twice; the second is ignored on `ref`.

## If you cannot wire a webhook

Two fallbacks, in order of preference:

1. **UTM in your blog analytics.** Every redirect already appends
   `utm_source=instagram&utm_medium=social&utm_campaign=<product>&utm_content=post<id>`.
   You can read which post drove a sale manually and add conversions by hand.
2. **Clicks as a proxy.** The learner still works without conversions — the
   revenue term simply contributes zero, and sends/saves/follows carry the
   reward. You lose the sharpest signal but not the system.
