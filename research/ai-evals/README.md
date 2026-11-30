# Promptfoo — Demo reviewer regression

This optional suite validates the authenticated Demo review endpoint. The current free-tier policy allows Gemini and Groq only. Cloudflare and Z.AI must remain unused unless the user explicitly changes the provider allowlist and accepts any billing implications.

## Requirements

- A saved Exness Demo profile.
- Both Exness Demo deals and closed-orders history windows complete.
- Gemini and Groq configured and explicitly allowlisted as free-tier providers.
- Cloudflare and Z.AI not allowlisted.
- HTTPS backend endpoint and Node.js 20+.

Set locally; never paste these values into GitHub, source files, or chat:

- `TSL_REVIEW_API_URL=https://YOUR_BACKEND/ai/supervisor/demo-history/review`
- `TSL_ADMIN_TOKEN=your existing APP_CONFIG_TOKEN`

Run once manually:

```bash
npx --yes promptfoo@latest eval -c research/ai-evals/promptfooconfig.yaml --max-concurrency 1
```

Each run performs one complete Demo review and consumes normal Gemini/Groq quotas. CI uses mocked HTTP and never contacts the backend or providers.

## Assertions

- Gemini and Groq both return structured review findings.
- Cloudflare and Z.AI remain skipped.
- No settings changes, orders, Real-trading activation, or raw deal/order/position identifiers.
- This checks the review contract, not profitability. Recommendations still require deterministic validation and out-of-sample evidence.
