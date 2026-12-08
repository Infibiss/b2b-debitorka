"""Arbitration courts of first instance: which court hears a claim against a company at this address.

A claim goes to the court where the defendant is registered (art. 35 APK) unless the contract names another
court (art. 37). The directory is taken from the КонсультантПлюс reference «Арбитражные суды» (December 2026):
name, address, phone, e-mail and site of each court. The region is looked for at the start of the address first,
then anywhere in it; only one matching court is an answer, two or none mean «choose yourself».
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

SOURCE = Path(__file__).with_name('arbitration_courts.json')


@lru_cache(maxsize=1)
def courts():
    rows = json.loads(SOURCE.read_text(encoding='utf-8'))
    return [row | dict(_patterns=[re.compile(pattern) for pattern in row['regions']]) for row in rows]


def public(row):
    return {key: row[key] for key in ('name', 'address', 'phone', 'email', 'site')}


def court_for(address):
    text = ' '.join((address or '').casefold().replace('ё', 'е').split())
    if not text:
        return None
    head = ', '.join(part for part in text.split(',')[:3] if not part.strip().isdigit())
    for part in (head, text):
        found = [row for row in courts() if any(pattern.search(part) for pattern in row['_patterns'])]
        if len(found) == 1:
            return public(found[0])
        if len(found) > 1:
            return None
    return None


def directory():
    return [public(row) for row in courts()]
