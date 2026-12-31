# Connect Pick One and Flag Fight

About 30 minutes, once. The account steps are yours to do, because they need your passwords.

## 1. Create the two Instagram accounts

Take the first username that is free. None of these has been checked.

| | Pick One | Flag Fight |
|---|---|---|
| Username ideas | `pickone.daily`, `pickone.games`, `playpickone` | `flagfight.daily`, `flagfight.games`, `playflagfight` |
| Name | Pick One: Daily Game | Flag Fight: Country Battles |
| Category | Gaming video creator | Gaming video creator |
| Picture | `output/pick_one/pick_one/profile_picture.jpg` | `output/pick_one/flag_fight/profile_picture.jpg` |

**Pick One bio**

```
Pick a colour. Watch it win or lose.
New game every day
League final every Sunday
```

**Flag Fight bio**

```
Pick a country. Last flag inside wins.
New round every day
Grand final every Sunday
```

For each account:

1. In the Instagram app, open Settings, then Account type and tools, and switch to a professional account.
2. Create an empty Facebook Page for it and link the two. Each Instagram account needs its own Page.

## 2. Deploy

In Dokploy's Environment tab set these, then deploy the new code:

```
CADENCE_STUDIO=true
CADENCE_MEM_LIMIT=1G
```

About five minutes after it starts, **@pick_one** and **@flag_fight** appear in Cadence as drafts, and it begins making
their Reels. On a small server the first two weeks can take several hours. Those names are stand-ins; connecting replaces them with the real usernames.

## 3. Connect each account

1. In Meta's Graph API Explorer, choose your app and generate a token. Tick both new Pages, and keep your existing Page ticked.
   The permissions are listed in `docs/SETUP_GRAPH_API.md`.
2. In Cadence, select **@pick_one**, open Settings, then **Connection…**. Paste the token and type the account's real Instagram username.
3. Do the same for **@flag_fight** with its own username. The same token works if both Pages were ticked.

Use this Facebook token, not an "Instagram Login" one: Instagram only offers its trending songs through the Facebook connection.
Leave **trending audio** switched on in Settings if you want songs under the Reels.

If the username does not match an account the token can reach, or that account is already used by another brand,
Cadence refuses and changes nothing.

## 4. Go live

1. If Cadence is still in preview, press **Go live** before the first Reel's time. A preview run marks Reels as done without posting them.
2. Look at the first few Reels in Posts and approve them.
3. When you are happy, turn on autopilot. **It is one switch for the whole system, so your wellness account will publish by itself too.**
   To prevent that, first set the wellness account's Status to **paused** in Settings.

Reels more than 12 hours late are left out. If you connect mid-week, the league starts part-way through; a Monday start is cleanest.

## Renewing

A normal token lasts 60 days, then posting stops until you connect again. A System User token does not expire, so use one
if you want this to run all year untouched (`docs/SETUP_GRAPH_API.md`, "Renewal").
