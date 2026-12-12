# Trade Signal Lab CI and Audit Evidence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make CircleCI expose actionable Desloppify findings and validate Android and Cloudflare code before accepting a project change.

**Architecture:** Keep the current three jobs and add a lightweight Node-based Cloudflare validation job. Extend the existing Desloppify job to persist status/findings/priority output as artifacts, and extend Android validation to run lint and unit tests before assembling the test-only APK.

**Tech Stack:** CircleCI 2.1, Python 3.12, Desloppify, Node 22, Wrangler 4, Gradle 8.9, Android API 35.

**Spec:** docs/superpowers/specs/2026-12-11-trade-signal-lab-reliability-design.md

## Global Constraints

- Use branch maintenance/reliability-audit-and-ci-hardening; do not modify main directly.
- Preserve exactly eight approved engines and six strategies.
- Exness only; Real disabled; manual approval ON; Demo and Real evidence remain separate.
- Preserve max 0.01 lot, one open trade, three opening requests per UTC day, 2% daily loss, and mandatory SL/TP.
- Do not modify secrets, credentials, APP_CONFIG_TOKEN, or signing keys.
- Debug APK remains test-only; do not present it as an in-place update.
- Do not enable paid Cloudflare tracing.

## Review Focus

- Desloppify returns nonzero or empty output when no open findings exist: artifact creation must still be robust.
- Android has no unit tests yet: Gradle test task must not be mistaken for proof of UI correctness.
- Android lint may reveal existing errors: keep the failure visible rather than suppressing all checks.
- Wrangler dry-run may need npm network access but must not require Cloudflare credentials or deploy.
- Desloppify output can be large: keep artifacts in a dedicated directory and do not print secrets.

---

### Task 1: Export Desloppify audit evidence

**Files:**
- Modify: `.circleci/config.yml`

**Interfaces:**
- Produces: CircleCI artifact directory `reports/desloppify/` containing `status.json`, `open-findings.txt`, and `priority-queue.txt`.

- [x] **Step 1: Add the artifact directory and capture status**
  - Create `reports/desloppify`.
  - Write `desloppify status --json` to `reports/desloppify/status.json`.
- [x] **Step 2: Capture open findings and next priority**
  - Write `desloppify show --status open` to `reports/desloppify/open-findings.txt`.
  - Write `desloppify next --count 30` to `reports/desloppify/priority-queue.txt`; preserve output even if the queue command returns nonzero.
- [x] **Step 3: Store artifacts**
  - Add `store_artifacts` for `reports/desloppify` with destination `desloppify-audit`.
- [ ] **Step 4: Verify**
  - Run the CircleCI workflow and confirm all three files are downloadable.

### Task 2: Add Android lint and unit-test execution

**Files:**
- Modify: `.circleci/config.yml`

**Interfaces:**
- Uses existing Gradle wrapper in `android/`; no new Android dependencies.

- [x] **Step 1: Run Gradle unit tests and lint before APK assembly**
  - Add a separate run step in `android-debug-apk` for `testDebugUnitTest lintDebug`.
- [x] **Step 2: Keep the test-only APK build and artifact unchanged**
  - Retain `assembleDebug` and destination `trade-signal-lab-debug-test-only.apk`.
- [ ] **Step 3: Verify**
  - Run CircleCI; fix actual lint failures in a separate tested batch rather than disabling lint.

### Task 3: Validate Cloudflare Worker in CircleCI

**Files:**
- Modify: `.circleci/config.yml`

**Interfaces:**
- New job: `cloudflare-worker-check`.
- Inputs: `cloudflare/worker.js`, `wrangler.jsonc`.
- Output: successful syntax check and Wrangler dry-run; no deployment.

- [x] **Step 1: Add Node 22 job**
  - Use a maintained CircleCI Node 22 image.
- [x] **Step 2: Add syntax and Wrangler dry-run checks**
  - Run `node --input-type=module --check < cloudflare/worker.js`.
  - Run `npx --yes wrangler@4 deploy cloudflare/worker.js --name trade-signal-lab --compatibility-date 2026-12-06 --dry-run`.
- [x] **Step 3: Add job to workflow**
  - Run it independently alongside backend checks and Desloppify.
- [x] **Step 4: Verify**
  - Confirmed CircleCI cloudflare-worker-check succeeds using syntax validation and Wrangler dry-run; no deployment step is invoked.

### Task 4: Correct the engine contract documentation

**Files:**
- Modify: `docs/STRATEGY_ENGINE_CONTROL_AND_RESEARCH.md`

- [x] **Step 1: Replace stale subset policy**
  - Document that all eight engines must remain enabled and eligible for the selected timeframe.
  - Document `minimum_active_engines=8`.
  - Document WAIT if any required engine fails, data is incomplete, or dispersion exceeds the cap.
- [x] **Step 2: Verify**
  - Documentation and the existing eight-engine runtime contract were reviewed; the mandatory count remains eight and failures fail closed to WAIT.


**Current verification note (2026-12-12):** CircleCI backend and Cloudflare checks have passed on the Cloudflare routing PR; the Android job is still pending. The Desloppify job passed, but its exported findings have not yet been downloaded/reviewed. Do not interpret a successful scan command as zero open findings.

### Task 5: Final verification

- [ ] **Step 1:** Run CircleCI pipeline on this branch.
- [ ] **Step 2:** Inspect all job outputs and download Desloppify artifacts.
- [ ] **Step 3:** Confirm no credentials, secrets, trading limits, or signing settings changed.
- [ ] **Step 4:** Open a pull request with the audit findings and validation evidence.
