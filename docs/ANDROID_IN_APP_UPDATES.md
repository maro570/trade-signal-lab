# Android in-app update setup

The updater intentionally fails closed until these secrets are configured.

## GitHub repository secrets

- `ANDROID_KEYSTORE_BASE64`: base64 of the persistent JKS/PKCS12 signing keystore.
- `ANDROID_KEYSTORE_PASSWORD`
- `ANDROID_KEY_ALIAS`
- `ANDROID_KEY_PASSWORD`

The signing key MUST be the same certificate used for the APK currently installed on devices. A new key cannot update existing installs in place. Never commit the keystore or passwords.

## Blitz backend environment

- `APP_UPDATE_GITHUB_TOKEN`: fine-grained GitHub token with read-only Contents access to this private repository (releases).
- `APP_UPDATE_REPOSITORY=maro570/trade-signal-lab`
- Existing `APP_CONFIG_TOKEN` must remain configured; the Android app sends it only in the authenticated update request.

After secrets are configured, each successful push to main publishes a signed APK release. Settings > Update checks the latest release and downloads it through the authenticated backend proxy. Android still asks the user to confirm installation.

**Important:** before replacing the signing key, confirm that it matches the certificate of the APK already installed on target phones. If it does not, an in-place update is impossible; the user must uninstall/reinstall, which can erase local app data.
