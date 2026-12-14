"""Shared backend and Android version metadata."""
from pathlib import Path

_PROPERTIES = {}
for _line in Path(__file__).with_name("version.properties").read_text(encoding="utf-8").splitlines():
    _line = _line.strip()
    if _line and not _line.startswith("#") and "=" in _line:
        _key, _value = _line.split("=", 1)
        _PROPERTIES[_key.strip()] = _value.strip()

API_VERSION = _PROPERTIES["API_VERSION"]
ANDROID_VERSION_NAME = _PROPERTIES["ANDROID_VERSION_NAME"]
ANDROID_VERSION_CODE = int(_PROPERTIES["ANDROID_VERSION_CODE"])
