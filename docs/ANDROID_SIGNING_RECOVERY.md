# Android signing-key recovery

## Do not generate a replacement key for an existing installation

Trade Signal Lab is already installed on a device. An in-place Android update must be signed by the same signing certificate as the installed app. The repository's former signing-bootstrap workflow generated a new keystore; that key cannot replace the original signing key. The workflow is now disabled.

Do not re-enable or run the bootstrap workflow for an existing installation.

## Recover the original signing key

Recover the original .jks/.keystore and its passwords from the machine, CI provider, or secure backup used for the previously installed release. Never commit the keystore or passwords to Git.

The manual GitHub release workflow expects these repository Actions secrets:

- ANDROID_KEYSTORE_BASE64: base64-encoded original keystore.
- ANDROID_KEYSTORE_PASSWORD: original store password.
- ANDROID_KEY_ALIAS: original key alias.
- ANDROID_KEY_PASSWORD: original key password.

The release workflow must use that original key. A newly generated key is not a substitute.

## Verify before publishing

1. Obtain the signing certificate fingerprint from the installed/released APK or original keystore.
2. Compare the SHA-256 certificate fingerprint from the recovered keystore with the existing release certificate.
3. Run backend regression tests and Android unit tests/lint.
4. Only then manually dispatch the signed-release workflow.
5. Keep debug APKs test-only; they use a debug key and cannot update the installed release.

If the original signing key is permanently lost, an in-place update under the same package cannot be signed with a replacement key. A fresh install under a different package/signing identity is a separate migration and can lose local app data; do not attempt it without an explicit migration and backup plan.

The current Android application ID and version are defined in android/app/build.gradle.kts. Do not change the application ID merely to bypass a signature conflict.
