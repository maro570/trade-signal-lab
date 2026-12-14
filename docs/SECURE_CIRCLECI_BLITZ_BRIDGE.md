# Secure Blitz + CircleCI bridge

This bridge is intentionally **read-only** in its first release.

## Required CircleCI project environment variables

Add these two variables in CircleCI Project Settings → Environment Variables:

- `TSL_CONTROL_TOKEN`: the dedicated read-only control token, identical to the value stored in Blitz and Cloudflare Worker Secrets.
- `CIRCLECI_TOKEN`: a CircleCI personal API token.

Do not commit either value, put it in pipeline parameters, or print it in a build log.

### Important: GitHub Secrets are not visible to CircleCI

GitHub Actions secrets are encrypted and can only be injected into GitHub Actions jobs. CircleCI cannot read their values through GitHub's API, and this repository must not try to export them through workflow parameters or commit them. If these keys currently exist only in GitHub Secrets, they must be entered separately into CircleCI's protected project environment variables before this bridge can authenticate.

Add the same TSL_CONTROL_TOKEN to Blitz Environment, Cloudflare Worker Secrets, GitHub Actions Secrets, and CircleCI Project Environment Variables. Keep CIRCLECI_TOKEN as a separate CircleCI API credential.

## Run the bridge

Start a CircleCI pipeline for branch `main` with pipeline parameter:

```json
{ "run_secure_bridge": true }
```

Normal CI runs leave this parameter false and do not execute the bridge.

## What it checks

1. Authenticates to the dedicated Cloudflare Worker read-only MCP endpoint.
2. Negotiates the MCP session and lists only the four approved read-only tool names.
3. Authenticates to CircleCI API v2 and reads recent main-branch pipeline summaries.
4. Stores a redacted report as a CircleCI artifact at `secure-bridge/report.md`.

It does **not** call `tools/call`, deploy an app, modify environment variables, change settings, or invoke any trading operation. Tool execution must be added later with a narrow allowlist and explicit approval for every mutating action.

## Security notes

- Secrets are read only from CircleCI's masked environment.
- Errors report HTTP status or safe error messages, never response bodies or credentials.
- The report contains tool names and pipeline metadata only.
- Real trading remains disabled; this bridge has no Exness integration.
