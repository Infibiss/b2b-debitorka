"""List interface strings that have no English translation yet.

Usage: python -m scripts.i18n_missing [--json]

Russian is the source language: every `t('…')` literal in web/src is a key of web/src/i18n/en.json.
Server texts that the interface shows through `t(value)` (statuses, actions, deadlines, document titles,
recognised document kinds) are collected from the server modules as well.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CALL = re.compile(r"""\bt\(\s*(['"`])((?:\\.|(?!\1).)*?)\1""", re.S)
ESCAPES = {"\\'": "'", '\\"': '"', '\\n': '\n', '\\\\': '\\'}


def unescape(text):
    return re.sub(r'\\.', lambda match: ESCAPES.get(match[0], match[0]), text)


def frontend_keys():
    keys = set()
    for path in (ROOT / 'web' / 'src').rglob('*.ts*'):
        for quote, text in CALL.findall(path.read_text(encoding='utf-8')):
            if quote == '`' and '${' in text:
                continue
            keys.add(unescape(text))
    return keys


def server_keys():
    sys.path.insert(0, str(ROOT))
    from server import recovery_recognition as recognition
    from server import recovery_rules as rules
    from server import recovery_templates as templates
    keys = {label for _, label in rules.STATUSES.values()}
    keys |= set(rules.ACTION_LABELS.values())
    keys |= {item['title'] for item in templates.DEFAULTS.values()}
    keys |= set(templates.VARIABLES.values())
    keys |= set(recognition.KIND_LABELS.values())
    for value in vars(rules).values():
        if isinstance(value, dict):
            for item in value.values():
                if isinstance(item, tuple) and len(item) == 3 and all(isinstance(part, str) for part in item):
                    keys.add(item[1])
    # Texts written in server code and shown through t(): history event titles, setup steps.
    for path in (ROOT / 'server').glob('*.py'):
        source = path.read_text(encoding='utf-8')
        keys |= set(re.findall(r"""\bemit\([^,]+,[^,]+,[^,]+,\s*['"][a-z_]+['"],\s*'([^'{}]+)'""", source))
        for label, hint in re.findall(r"""label='([^']+)', hint='([^']+)'""", source):
            keys |= {label, hint}
        # Error texts of the API: the interface passes them through t() as well.
        keys |= set(re.findall(r"""\b(?:fail|problem)\(\s*\d{3}\s*,\s*['"]([^'"{}]+)['"]\s*\)""", source))
    keys |= {'Ожидание', 'Из реестра'}
    return {key for key in keys if re.search('[А-Яа-яЁё]', key)}


def main():
    english = json.loads((ROOT / 'web' / 'src' / 'i18n' / 'en.json').read_text(encoding='utf-8'))
    missing = sorted(key for key in frontend_keys() | server_keys() if key and key not in english)
    if '--json' in sys.argv:
        print(json.dumps(missing, ensure_ascii=False, indent=1))
    else:
        print('\n'.join(missing))
    print(f'{len(missing)} missing, {len(english)} translated', file=sys.stderr)


if __name__ == '__main__':
    main()
