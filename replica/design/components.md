# Design component and state specification

## Global shell
- Dark navy background, raised navy surfaces, emerald accent.
- Compact header; avoid oversized page titles.
- Five primary bottom destinations: Home, Trades, Performance, AI, Notifications.
- Settings and account/trading controls remain secondary surfaces.

## Status tile
- Variants: healthy, warning, unavailable, stale, not checked.
- Always show a readable label, latest check time and source.
- Green alone never means all dependencies are healthy.
- Do not collapse Exness, backend, local AI, provider and internet status into one status.

## Metric card
- Label, value, account mode, sample count, freshness, detail.
- If sample is insufficient, show insufficient evidence instead of 0% or fabricated confidence.
- If account is Real, never aggregate Demo evidence into the metric.

## Signal card
- Instrument, direction or WAIT, timeframe, data timestamp, expiry, account mode.
- Expandable sections: engine results, strategy-family votes, regime, higher-timeframe context, risk blockers, source provenance.
- Confidence is shown only if calibrated; otherwise not calibrated.
- No BUY/SELL card if a required engine is missing, stale or inconsistent.

## Approval card
- Proposed action/change, account mode, exact revision, reason, evidence, risk impact, expiry.
- Approve/reject are separate explicit actions.
- A stale proposal or changed base revision cannot be approved.
- UI never bypasses server-side approval.

## History list
- Empty Demo history is an informative empty state, not a critical error.
- Distinguish no history yet, history without closed trades, history available, sync in progress, API unavailable.
- Preserve partial pagination progress and show last successful sync.
- 502/429 remain visible as connectivity/rate-limit errors, not empty history.

## Progress
- Stage names: account check → market data → candle validation → engines → strategy families → fusion → risk → signal saved.
- Show completed/current/blocked stage and last update.
- Progress is not a promise of execution; analysis and order lifecycle are separate.

## Accessibility
- All icon-only controls have meaningful content descriptions.
- Status uses text and icon as well as color.
- Interactive controls need visible focus and disabled/loading labels.
- Long text wraps; metrics must not truncate account mode or sample sufficiency.
- Contrast target: WCAG AA (4.5:1 body, 3:1 large text/focus boundary).
