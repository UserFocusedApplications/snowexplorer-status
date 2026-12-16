#!/usr/bin/env python3
"""llm_apply_snow.py — Schreibt gepruefte Schneehöhen-Verdikte aus llm_snow_pass.py.

Grounding rule-based: ein spec-Regex zaehlt nur, wenn er GENAU eine Capture-Gruppe
hat, auf dem frisch geholten Seitentext ODER Rohtext matcht und 1..999 cm liefert;
identische Regexe fuer zwei Felder werden verworfen. snow_url zaehlt nur, wenn die
Unterseite ein Schnee-Signal zeigt. Geschrieben wird nur, was die Seite belegt.

Usage: .venv/bin/python scraper/llm_apply_snow.py <jsonl> [--write]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scraper"))

import build  # noqa: E402

FIELDS = ("valley", "mountain", "new", "depth")


def group_count(rx: str) -> int:
    try:
        return re.compile(rx).groups
    except re.error:
        return -1


def first_match(rx: str, text: str, raw: str):
    for hay in (text, raw):
        m = re.search(rx, hay)
        if m:
            return m.group(1)
    return None


def has_snow_context(rx: str) -> bool:
    """True, wenn das Muster mehr als die nackte Zahl+cm-Einheit enthaelt (Label/Kontext)."""
    bare = re.sub(r"\(\?.*?\)|\([^)]*\)|\\d\{[^}]*\}|\\[sdw]|[\s*+?|^$(){}\[\].\-,/]", "", rx)
    bare = bare.replace("cm", "").replace("㎝", "")
    return len(bare) >= 2


def verify_spec(spec: dict, text: str, raw: str):
    out, seen = {}, {}
    for field in FIELDS:
        rx = (spec or {}).get(field)
        if not rx:
            continue
        if group_count(rx) != 1:
            print(f"  skip {field}: Gruppen != 1 ({rx!r})", file=sys.stderr)
            continue
        if rx in seen:
            print(f"  skip {field}: Regex doppelt genutzt ({rx!r})", file=sys.stderr)
            continue
        val = first_match(rx, text, raw)
        if val is None or not val.isdigit() or int(val) > 999:
            print(f"  skip {field}: kein Match ({rx!r} -> {val!r})", file=sys.stderr)
            continue
        n = int(val)
        if n == 0 and not has_snow_context(rx):
            # nacktes (\d+)\s*cm ohne Label: zu generisch, nie schreiben
            print(f"  skip {field}: Wert 0 und Muster ohne Schneekontext ({rx!r})", file=sys.stderr)
            continue
        out[field] = rx
        seen[rx] = field
    return out


def verify_snow_url(url: str, source: dict):
    if not url.startswith("http"):
        return False
    try:
        html = build.fetch(url, headers=source.get("headers"))
    except Exception as e:
        print(f"  snow_url-Fetch fehlgeschlagen: {e}", file=sys.stderr)
        return False
    text = build.page_text(html) or ""
    snow = build.snow_from_text(text)
    if snow and any(v not in (None, 0) for v in snow.values()):
        return True
    if re.search(r"\d{1,3}\s*cm", html, re.I):
        return True
    print("  snow_url ohne Schnee-Signal — verworfen", file=sys.stderr)
    return False


def indent_of(path: Path) -> int:
    lines = path.read_text(encoding="utf-8").splitlines()
    if len(lines) < 2:
        return 2
    return len(lines[1]) - len(lines[1].lstrip(" "))


def main():
    write = "--write" in sys.argv
    jsonl = next(a for a in sys.argv[1:] if a.endswith(".jsonl"))
    print(f"Modus: {'WRITE' if write else 'DRY-RUN'}")

    stats = {"spec": 0, "snow_url": 0, "verworfen": 0, "fehler": 0}
    for ln in Path(jsonl).read_text(encoding="utf-8").splitlines():
        row = json.loads(ln)
        slug, res = row["id"], row.get("result")
        if row.get("error") or not isinstance(res, dict):
            stats["fehler"] += 1
            continue
        verdict = res.get("verdict")
        if verdict == "none":
            continue
        src_path = ROOT / "scraper" / "sources" / f"{slug}.json"
        if not src_path.exists():
            print(f"{slug}: Quelle fehlt", file=sys.stderr)
            stats["verworfen"] += 1
            continue
        d = json.load(open(src_path, encoding="utf-8"))
        try:
            html = build.fetch(d["url"], headers=d.get("headers"))
            text = build.page_text(html) or ""
        except Exception as e:
            print(f"{slug}: Fetch fehlgeschlagen ({e})", file=sys.stderr)
            stats["fehler"] += 1
            continue

        if verdict == "spec":
            ok = verify_spec(res.get("spec"), text, html)
            if not ok:
                stats["verworfen"] += 1
                print(f"{slug}: spec komplett verworfen", file=sys.stderr)
                continue
            if write:
                d.setdefault("extract", {})["snow"] = ok
                ind = indent_of(src_path)
                src_path.write_text(
                    json.dumps(d, ensure_ascii=False, indent=ind) + "\n", encoding="utf-8"
                )
            stats["spec"] += 1
            print(f"{slug}: spec {list(ok)} {res.get('note', '')}")
        elif verdict == "snow_url":
            url = res.get("snow_url") or ""
            if not verify_snow_url(url, d):
                stats["verworfen"] += 1
                print(f"{slug}: snow_url verworfen ({url[:60]})", file=sys.stderr)
                continue
            if write:
                d["snow_url"] = url
                ind = indent_of(src_path)
                src_path.write_text(
                    json.dumps(d, ensure_ascii=False, indent=ind) + "\n", encoding="utf-8"
                )
            stats["snow_url"] += 1
            print(f"{slug}: snow_url {url[:80]}")
        else:
            stats["verworfen"] += 1

    print(f"FERTIG: {stats}")


if __name__ == "__main__":
    main()
