# Android signing and in-app update setup

## One-time signing key bootstrap

If you do not already have the exact signing key used by the installed APK, run **Actions → Initialize persistent Android signing key → Run workflow** and enter `CREATE`. The workflow creates a permanent keystore and uploads a private Actions artifact named `trade-signal-lab-signing-bootstrap` for one day only.

Download that artifact immediately. It contains the keystore and its credentials. Treat it like a password vault: do not share it, do not commit it, and delete the downloaded copy from shared devices after adding the secrets.

Add these repository Actions secrets:
- `ANDROID_KEYSTORE_BASE64`: full contents of `ANDROID_KEYSTORE_BASE64.txt`
- `ANDROID_KEYSTORE_PASSWORD`: value from `ANDROID_SIGNING_SECRETS.txt`
- `ANDROID_KEY_ALIAS`: value from `ANDROID_SIGNING_SECRETS.txt`
- `ANDROID_KEY_PASSWORD`: value from `ANDROID_SIGNING_SECRETS.txt`

**Run bootstrap only once.** Losing this keystore means future APKs cannot update installations signed with it.

## Blitz backend environment

Set:
- `APP_UPDATE_GITHUB_TOKEN`: a fine-grained GitHub token with read-only Contents access to this private repository.
- `APP_UPDATE_REPOSITORY=maro570/trade-signal-lab`
- Keep the existing `APP_CONFIG_TOKEN` unchanged.

Do not paste any password, keystore, base64 value, or GitHub token into ChatGPT or source code.

## Existing installed APK warning

Android permits in-place updates only when the new APK has the same application ID, a compatible version code, and the same signing certificate. Previous CI debug APKs may have been signed with an ephemeral runner key. If the installed APK certificate differs from the new permanent key, Android will refuse the update; the first move to the permanent key then requires a one-time uninstall/reinstall, which can erase app-local data. Do not uninstall until any local-only data has been exported or confirmed recoverable. Subsequent updates signed with the permanent key can be installed in place.

## How the updater works

After the secrets and Blitz environment values are configured, pushes to `main` publish a signed release APK and checksum. Settings → Update checks the private release through the authenticated backend proxy, downloads the APK, verifies SHA-256 on both server and device, then opens Android's installer. Android still requires the user to approve installation.
