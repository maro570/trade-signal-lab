# Trade Signal Lab v1.34.8 — Local source update (Arabic)

## Changes in this local source package

- Main Start/Stop control now targets the Exness Real auto-trading engine; the legacy Paper background monitor is disabled on app launch and is no longer started by the main button.
- Exness Demo and legacy execution are blocked for new orders. The Demo profile can still be queried read-only for account display.
- Added a dashboard summary for saved Exness Real and Demo profiles, including balance, equity, used margin, currency and account label when the API profile is configured and reachable.
- Added a settings switch: **التنفيذ الآلي دون تأكيد لكل صفقة**. ON means new eligible trades can be sent automatically; OFF means each candidate waits for user approval. The setting can be changed while the engine is armed. Switching modes clears any pending candidate and never executes that stale candidate.
- The initial explicit activation confirmation remains required. Per-trade confirmation is a separate setting.
- Replaced the auto-live lot input with a target notional amount in account currency. Backend converts it using Exness `contract_size`, instrument quote currency, current candle close and broker volume steps. It fails closed if currency conversion metadata is unavailable, the minimum lot exceeds the target, or the existing 0.01-lot hard cap would be exceeded. Leverage is not multiplied into notional value.
- Added read-only account snapshot endpoint for the dashboard.
- Added tests for approval mode, real-only execution, account snapshot and notional sizing.

## Verification

- Backend: `python -m py_compile backend/main.py backend/auto_live.py` passed.
- Backend tests: **261 passed, 2 warnings**.
- Android APK was **not built**, by request. Kotlin/Android compilation has not yet been verified.
- GitHub was **not modified**.
- Hosting/server environment settings were **not modified**. In particular, real trading stays blocked unless the backend's existing explicit real-trading environment gates are enabled later.

## Important constraints

- This source update does not activate live trading on the deployed server and does not prove broker execution readiness.
- The current encrypted profile store supports one Demo profile and one Real profile, not an arbitrary number of multiple accounts of the same type.
- Notional conversion currently proceeds only when the instrument quote currency matches the Exness account currency; otherwise it safely blocks the candidate rather than guessing an FX conversion.
- The hard 0.01-lot limit, one-open-position rule, daily order cap, daily equity-loss lock, mandatory SL/TP and backend kill switch remain in place.
- A broker ACK is not final fill confirmation; final transaction reconciliation remains necessary before declaring a trade executed.
