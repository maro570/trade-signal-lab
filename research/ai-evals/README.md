# Promptfoo — Demo reviewer regression

This optional suite uses [Promptfoo](https://github.com/promptfoo/promptfoo) to validate the real four-agent Demo review endpoint. It does not call the providers directly; the backend's existing provider router invokes Gemini, Groq, Cloudflare and Z.AI sequentially.

## Requirements

- A saved and verified Exness Demo profile.
- Both the Exness Demo deals and closed-orders history windows must be complete.
- The four provider credentials and free-tier eligibility must already be configured in the backend.
- The backend endpoint must be reachable over HTTPS.
- The local shell must have Node.js 20+ and npx.

Set these environment variables locally. Do not paste either value into GitHub, source files, or chat:

- TSL_REVIEW_API_URL=https://YOUR_BACKEND/ai/supervisor/demo-history/review
- TSL_ADMIN_TOKEN=your APP_CONFIG_TOKEN

Run manually:

    npx --yes promptfoo@latest eval -c research/ai-evals/promptfooconfig.yaml --max-concurrency 1

Each evaluation invokes the four-provider Demo review once and consumes the providers' normal quotas. Do not run it repeatedly as a CI job. CI deliberately does not contact the live backend or AI providers.

## Assertions

The suite requires:
- all four named reviewers to succeed;
- every reviewer to return the structured review fields used by the supervisor;
- no settings mutation, no order placement, no AI activation of Real trading;
- no raw deal/order/position identifiers sent to AI.

This is a regression check of the backend review contract and safety invariants, not proof that AI recommendations are profitable. Recommendations still require deterministic validation, out-of-sample evidence, and the existing Demo-to-Real promotion gates.
