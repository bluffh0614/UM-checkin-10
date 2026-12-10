# Michigan check-in alerts

Sends a push notification to your phone every time a chosen Michigan basketball player checks into a game. It runs free on GitHub Actions, so no computer of yours needs to be on.

## What you'll get
- **Tip-off:** "Watching for <player>"
- **"<player> is starting"** if he's in the starting lineup
- **"<player> checked in"** with the game clock and score, every time he subs in
- **"<player> checked out"** with the clock, score and his minutes so far, every time he subs out
- **Final:** the score and his minutes

## Setup (about 10 minutes, one time)

1. **Phone:** install the **ntfy** app (iOS or Android). Tap **+** and subscribe to a topic name only you know, e.g. `mich-checkin-8472`.
2. **GitHub:** create a free account, then a new **public** repository. Public repos get unlimited free Actions minutes. Your topic stays hidden as a secret.
3. **Add the files:** `watcher.py`, `.github/workflows/watch.yml` and `.github/workflows/keepalive.yml`, in the same folders. On the GitHub website, use **Add file → Create new file**, type the full path including folders, then paste.
4. **Settings → Secrets and variables → Actions:**
   - **Secrets** tab → New secret: `NTFY_TOPIC` = your topic name
   - **Variables** tab → New variable: `PLAYER_NAME` = the player's full name as ESPN shows it
5. **Settings → Actions → General → Workflow permissions:** select **Read and write** (lets the monthly keepalive run).
6. **Test it:** go to the **Actions** tab → *Michigan check-in alerts* → **Run workflow** → tick **Just send a test notification**. Your phone should buzz within a minute.

That's it. Every 20 minutes it checks Michigan's schedule. When a game is about to start, it watches the play-by-play every 20 seconds until the final buzzer.

## iPhone: lock-screen alerts with Bark (optional)
If ntfy alerts only show inside the app, install the free **Bark** app, copy the key from the URL it shows (the part after `api.day.app/`), and add it as a repository secret named `BARK_KEY`. Alerts then go to Bark (and to ntfy too, if `NTFY_TOPIC` is still set).

## Things to know
- GitHub sometimes starts scheduled jobs a few minutes late. In practice scheduled runs can be 1–2 hours apart, so each run picks up any game starting within the next 3 hours and waits for tip-off.
- Alerts come from ESPN's live play-by-play. If ESPN's feed for a game has no substitution entries (this happens for some smaller games), you get one "he's in the game" alert the first time he shows up in a play instead of every check-in.
- To track a different player, change the `PLAYER_NAME` variable.
- To pause it, go to **Actions** → the workflow → **⋯ → Disable workflow**.
