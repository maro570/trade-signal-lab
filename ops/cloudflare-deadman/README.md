# Dead-man watchdog on a Cloudflare Worker

Watches the trading app from outside it and alerts on a real event. The GitHub Actions version
in `ops/deadman.workflow.yml` does the same job and stays as the fallback; this one exists
because a Worker is cheaper, has no repository permissions, and does not depend on the repo's
token having the workflow scope.

## What it checks

1. The app answers `/exness/live/auto/status`. No answer, no silence: that is an alarm.
2. If the session is armed, its `last_run_at` is not older than 30 minutes.
3. `/exness/live/status` reports the daily loss guard not tripped and not failed.

It alerts only when one of those is true, and says nothing otherwise.

## What is needed to deploy it

1. **A Cloudflare account** with Workers enabled. The free plan covers a ten-minute cron.
2. **An API token for deployment**, scoped to Workers Scripts:Edit on that account (and
   Workers KV Storage:Edit only if the optional KV namespace is used). Not a global API key.
   The account ID is on the Workers dashboard.
3. **The app's token as a Worker secret**: `TSL_API_TOKEN`, the same bearer token the app's own
   routes use. Set with `wrangler secret put TSL_API_TOKEN`.
4. **An alert destination.** Either:
   - a Telegram bot: create one with @BotFather, send it one message, then set
     `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` as secrets. This is the cheapest route that
     reaches a phone; or
   - any webhook that accepts a JSON POST: set `ALERT_WEBHOOK`. Slack, Discord and most
     automation services work; a webhook that ignores the body is still useful as a ping.

## Deploy

```sh
cd ops/cloudflare-deadman
npx wrangler deploy                      # needs CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID
npx wrangler secret put TSL_API_TOKEN
npx wrangler secret put TELEGRAM_BOT_TOKEN   # or ALERT_WEBHOOK
npx wrangler secret put TELEGRAM_CHAT_ID
```

Test without waiting for the cron: open the Worker's URL in a browser. It runs the same checks
and returns `{alarming, alarms, delivered}` as JSON, so the wiring can be proven before the first
real event.

## Behaviour worth knowing

- Without the optional KV namespace it alerts on every run while something stays broken: loud,
  but never silent. With `DEADMAN_KV` bound, it alerts once on the transition into a problem.
- The Worker never talks to the broker. It reads the app's own status routes, so it cannot
  disturb a running session.
