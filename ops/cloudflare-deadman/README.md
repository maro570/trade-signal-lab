# Dead-man watchdog on a Cloudflare Worker

Watches the trading app from outside it and fails loudly when something breaks. The GitHub
Actions version in `ops/deadman.workflow.yml` does the same job and stays as the fallback; this
one exists because a Worker needs no repository permissions and no workflow scope.

## What it checks

0. **It keeps the app awake**, every three minutes. The app slept after five minutes without inbound traffic (measured 2026-12-18), so anything slower than that loses the race. Every cron tick it requests the app's root. The app sleeps after
   its idle window without inbound HTTP traffic, and the loop that used to supply that traffic ran
   inside the container it was keeping alive, so it died with it. This request comes from outside
   and needs no credential; a 401 is the normal answer and still counts as traffic. This is a
   keep-awake, not a health signal: only a connection failure or a 5xx alarms here.
1. **The app answers.** No credential needed: `/health` is the one path the edge serves without
   authentication. A refusal (401/403) is itself an alarm, because it means the edge changed.
2. **An armed session is still working.** If the session reports armed and has produced no cycle
   for 30 minutes, that is an alarm.
3. **The daily loss guard.** Tripped, or unable to verify the account, is an alarm.

Checks 2 and 3 need the app's bearer token, because the status routes sit behind the edge's
authentication. **The token is optional.** Without it the Worker runs check 1, the one that needs
no credential, and reports checks 2 and 3 as `skipped` - never as passed. A healthy result with
two checks quietly ignored would be the same failure as a heartbeat that dies with the app, so
the Worker says exactly which checks ran.

When a check fails the handler **throws**. That is the alarm: a failed invocation is what
Cloudflare's own notification reports, so no webhook, bot or alerting credential is involved.

## Deploy from the dashboard only

No wrangler, no local machine.

1. Cloudflare dashboard → **Workers & Pages** → **Create** → **Workers** → **Connect to Git**.
2. Pick the repository `maro570/trade-signal-lab` and the branch that carries this directory.
3. Set the **root directory** to `ops/cloudflare-deadman`. Cloudflare reads `wrangler.toml` from
   there, which already declares the entry point and the `*/10 * * * *` Cron Trigger.
4. Deploy. The first build takes a couple of minutes.
5. **Notifications**: Cloudflare dashboard → **Notifications** → **Add** → the Workers alert type
   that reports failed invocations / errors, delivered by email. That is the delivery path; there
   is nothing else to configure.

That is the whole setup, and it needs no secret: connect, deploy, tick one notification box.

### Optional: the token, and what it buys

`BASE_URL` is already set in `wrangler.toml`. The only optional value is `TSL_API_TOKEN`, added in
**Settings → Variables and Secrets** as a secret (never in the repository):

| without the token | with the token |
| --- | --- |
| the app is answering `/health` | the same, plus |
| armed-session and daily-loss checks reported as `skipped` | an armed session quiet for 30 minutes is an alarm |
| | a tripped or unverifiable daily loss guard is an alarm |

Add it when convenient. The Worker starts working, and starts catching the two trading-specific
failures, the moment it is set - no redeploy.

## Prove it fires before trusting it

- Open the Worker's URL in a browser. It runs the same three checks and returns
  `{"ok": true, "authenticated": true}` when everything is healthy, or a 500 with the alarm text.
- To see a real alarm, temporarily set `BASE_URL` to a host that does not exist. The next run (or
  a refresh of the Worker URL) returns the "did not answer" alarm, and the scheduled run throws,
  which is what the notification reports. Set `BASE_URL` back afterwards.

## Appendix: deploying with wrangler

Only needed if the dashboard route is unavailable. From this directory:

```sh
npx wrangler deploy
npx wrangler secret put TSL_API_TOKEN
```

## Calling /veto from the app

Cloudflare's bot management in front of `*.workers.dev` answers a request whose User-Agent looks
like a script with **403 and error code 1010**, before the Worker runs at all. The replay hit this
on the first attempt. Any caller - the app included - must send an ordinary browser User-Agent
header, or it will be refused and the refusal will look like a Worker fault.

The route also refuses to run without `VETO_KV` bound, caps calls per UTC day (500 by default,
`VETO_DAILY_CAP` to change it), and returns the pinned model id, the per-option probabilities and
the latency on every call.

## Behaviour worth knowing

- One alarm per failed run while something stays broken: loud, never silent. A KV namespace bound
  as `DEADMAN_KV` would make it transition-only; the code supports it and the config has it
  commented out.
- The Worker never talks to the broker. It reads the app's own routes, so it cannot disturb a
  running session.
- A ten-minute cron can tell him something is wrong; it cannot fix it. If the app has slept, the
  alarm fires and the wake-up is still a separate step.
