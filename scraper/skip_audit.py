#!/usr/bin/env python3
"""skip_audit — Prueft alle neu geschriebenen skip-Patterns auf falsche Typ-Klassifikation.

Problem: Das Modell hat teils echte Anlagen mit Typ-Wort im Namen ("Tappeto Aremogna")
als Kategorie-Zeile klassifiziert. Ein skip darauf entfernt einen echten Lift aus dem
Bericht, ohne dass der Build meckert (nur Totalausfaelle faengt der REJECT-Guard).

Regel: Typ-Wort ALLEIN (optional mit Doppelpunkt) = Header, skip ok.
Typ-Wort + weiterer Text = echte Anlage, skip entfernen.

Nur lesen + listen:   python3 scraper/skip_audit.py /tmp/changed_slugs.txt
Korrigieren:          python3 scraper/skip_audit.py /tmp/changed_slugs.txt --fix
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

TYPE_WORDS = (r'tappeto', r'tapis', r't[eé]l[eé]skis?', r't[eé]l[eé]si[eè]ges?', r't[eé]l[eé]cabines?',
              r'f[oö]rderband', r'magic\s*carpets?', r'skilifts?', r'schlepplifts?', r'sessellifts?',
              r'chair\s*lifts?', r'chairlifts?', r't[\-\s]?bars?', r'drag\s*lifts?', r'surface\s*lifts?',
              r'rope\s*tows?', r'platters?', r'gondolas?', r'gondeln?', r'cabin\s*lifts?', r'funifors?',
              r'funivie', r'seggiovie', r'ovovie', r'anchors?', r'j[\- ]?bars?',
              r'remont[eé]es?', r'remontees?', r'wyci[ąa]gi?', r'vleky?', r'lanovky?', r'lifte?',
              r'bahnen?', r'carpets?', r'yürüyen\s*bant', r'リフト', r'ゴンドラ')

PREFIX_RE = re.compile(r'^(?:' + '|'.join(TYPE_WORDS) + r')\b', re.I)
PURE_RE = re.compile(r'^(?:' + '|'.join(TYPE_WORDS) + r')\s*[:\-–—]?\s*(?:[0-9]+)?\s*$', re.I)


def audit_one(slug: str) -> list[str]:
    """Verdaechtige skip-Namen einer Quelle; schreibt nur mit --fix."""
    p = ROOT / 'scraper' / 'sources' / f'{slug}.json'
    d = json.load(open(p, encoding='utf-8'))
    rule = ((d.get('extract') or {}).get('lifts') or {})
    skip = rule.get('skip')
    if not skip:
        return []
    m = re.search(r'\^\(\?:((?:[^|]|\\.)+)\)\$', skip, re.S)
    if not m:
        return []
    names = [n.replace(r'\ ', ' ').replace(r'\-', '-').replace(r'\.', '.')
             for n in re.split(r'(?<!\\)\|', m.group(1))]
    bad = [n for n in names if not PURE_RE.match(n) and PREFIX_RE.match(n)]
    return bad


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('slugs', help='Datei mit Slugs (eine pro Zeile)')
    ap.add_argument('--fix', action='store_true')
    args = ap.parse_args()

    slugs = [s.strip() for s in open(args.slugs, encoding='utf-8') if s.strip()]
    total = 0
    for slug in slugs:
        try:
            bad = audit_one(slug)
        except Exception as e:
            print(f'FEHLER {slug}: {e}', flush=True)
            continue
        if not bad:
            continue
        total += 1
        print(f'{slug}: {bad}', flush=True)
        if args.fix:
            p = ROOT / 'scraper' / 'sources' / f'{slug}.json'
            d = json.load(open(p, encoding='utf-8'))
            rule = ((d.get('extract') or {}).get('lifts') or {})
            skip = rule.get('skip') or ''
            m = re.search(r'\^\(\?:((?:[^|]|\\.)+)\)\$', skip, re.S)
            if not m:
                continue
            names = [n.replace(r'\ ', ' ').replace(r'\-', '-').replace(r'\.', '.')
                     for n in re.split(r'(?<!\\)\|', m.group(1))]
            keep = [n for n in names if not (not PURE_RE.match(n) and PREFIX_RE.match(n))]
            if keep:
                rule['skip'] = '^(?:' + '|'.join(re.escape(k) for k in keep) + ')$'
            else:
                del rule['skip']
            d.setdefault('extract', {})['lifts'] = rule
            p.write_text(json.dumps(d, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'Quellen mit verdaechtigen skips: {total} ({ "korrigiert" if args.fix else "nur gelistet" })')


if __name__ == '__main__':
    main()
