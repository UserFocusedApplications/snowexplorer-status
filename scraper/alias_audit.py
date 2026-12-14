#!/usr/bin/env python3
"""Vergleicht die Namen in v1/*.json (Lifte, Pisten) mit den Namen im App-Bundle.

Der Zweck: sehen, wie viele Zeilen ueberhaupt ueber den Namen zusammenfinden, und
welche Namen uebrig bleiben. Kein Schreiben, nur lesen.
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

V1 = Path("/Users/jo/CodingProjects/snowexplorer-status/v1")
BUNDLE = Path("/Users/jo/CodingProjects/SkiExplorer/SkiExplorer/Resources/resorts-compact.json")


def norm(s: str) -> str:
    s = s.strip().lower()
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def no_capacity(s: str) -> str:
    """'6er Laermstange 1' -> 'laermstange 1' (Zahl bleibt)."""
    return re.sub(r"^\s*\d+\s*er\s*", "", s)


def loose(s: str) -> str:
    """Zahl am Ende weg, wie liftNameWithoutPrefix in der App."""
    s = re.sub(r"\d+\s*er\s*", "", s)
    return re.sub(r"\s+\d+[a-z]?$", "", s).strip()


def key_variants(name: str) -> list[str]:
    n = norm(name)
    out = [n]
    c = norm(no_capacity(name))
    if c not in out:
        out.append(c)
    l = norm(loose(name))
    if l not in out:
        out.append(l)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--details", type=int, default=0, help="so viele ungematchte Namen ausgeben")
    args = ap.parse_args()

    bundle = json.load(open(BUNDLE, encoding="utf-8"))
    resorts = bundle["r"] if isinstance(bundle, dict) else bundle
    by_osm = {r["i"]: r for r in resorts if isinstance(r, dict) and r.get("i")}

    files = sorted(V1.glob("*.json"))
    files = [f for f in files if f.name not in ("index.json", "bundle.json")]

    stats = Counter()
    unmatched_lifts: Counter = Counter()
    unmatched_pistes: Counter = Counter()
    matched_resorts = 0
    no_bundle = []

    for f in files:
        doc = json.load(open(f, encoding="utf-8"))
        osm_ids = (doc.get("resort") or {}).get("osmIDs") or []
        target = None
        for osm in osm_ids:
            if osm in by_osm:
                target = by_osm[osm]
                break
        if target is None:
            no_bundle.append(f.stem)
            stats["reports_without_bundle_resort"] += 1
            continue
        matched_resorts += 1
        stats["reports"] += 1

        for kind, bkey, skey in (("lift", "l", "lifts"), ("piste", "p", "pistes")):
            bnames = [w[0] for w in (target.get(bkey) or []) if w and w[0]]
            bkeys = set()
            for bn in bnames:
                bkeys.update(key_variants(bn))
            for row in doc.get(skey) or []:
                name = row.get("name") or ""
                k = norm(name)
                stats[f"{kind}_total"] += 1
                if k in bkeys:
                    stats[f"{kind}_match"] += 1
                else:
                    stats[f"{kind}_nomatch"] += 1
                    unmatched_lifts[name] += 1 if kind == "lift" else 0
                    if kind == "piste":
                        unmatched_pistes[name] += 1

    print(json.dumps(stats, indent=1, ensure_ascii=False))
    print("resorts matched:", matched_resorts, "without bundle resort:", len(no_bundle))
    print("top unmatched lifts:", unmatched_lifts.most_common(25))
    print("top unmatched pistes:", unmatched_pistes.most_common(25))
    if args.details:
        for d in (unmatched_lifts, unmatched_pistes):
            print([n for n, c in d.most_common(args.details)])


if __name__ == "__main__":
    main()
