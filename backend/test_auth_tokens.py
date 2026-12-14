from auth_tokens import admin_token_matches, live_confirmation_matches, admin_token_configured, live_confirmation_configured


def test_admin_and_live_tokens_are_independent_with_legacy_compatibility(monkeypatch):
    legacy = "legacy-app-config-token-" + "x" * 40
    admin = "new-admin-token-" + "a" * 40
    live = "new-live-confirmation-token-" + "b" * 40
    monkeypatch.setenv("APP_CONFIG_TOKEN", legacy)
    monkeypatch.setenv("TSL_ADMIN_TOKEN", admin)
    monkeypatch.setenv("TSL_LIVE_CONFIRMATION_TOKEN", live)

    assert admin_token_configured()
    assert live_confirmation_configured()
    assert admin_token_matches(admin)
    assert live_confirmation_matches(live)
    # The shared legacy token is accepted only until a dedicated token is configured.
    assert not admin_token_matches(legacy)
    assert not live_confirmation_matches(legacy)
    assert not admin_token_matches(live)
    assert not live_confirmation_matches(admin)


def test_legacy_app_config_token_remains_a_fallback(monkeypatch):
    legacy = "legacy-app-config-token-" + "z" * 40
    monkeypatch.delenv("TSL_ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("TSL_LIVE_CONFIRMATION_TOKEN", raising=False)
    monkeypatch.setenv("APP_CONFIG_TOKEN", legacy)
    assert admin_token_matches(legacy)
    assert live_confirmation_matches(legacy)


def test_short_tokens_are_rejected(monkeypatch):
    monkeypatch.setenv("APP_CONFIG_TOKEN", "short")
    monkeypatch.setenv("TSL_ADMIN_TOKEN", "also-short")
    monkeypatch.setenv("TSL_LIVE_CONFIRMATION_TOKEN", "short-too")
    assert not admin_token_configured()
    assert not live_confirmation_configured()
    assert not admin_token_matches("short")
    assert not live_confirmation_matches("short-too")
