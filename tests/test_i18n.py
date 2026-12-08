"""Every interface string, and every server text the interface shows through t(), has an English translation."""
from scripts.i18n_missing import frontend_keys, server_keys
import json
from pathlib import Path


def test_every_interface_string_is_translated():
    english = json.loads((Path(__file__).resolve().parents[1] / 'web' / 'src' / 'i18n' / 'en.json').read_text(encoding='utf-8'))
    missing = sorted(key for key in frontend_keys() | server_keys() if key and key not in english)
    assert not missing, 'Add to web/src/i18n/en.json (python -m scripts.i18n_missing lists them): ' + '; '.join(missing[:20])
