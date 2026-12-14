#!/usr/bin/env python3
"""Sammelt Alias-Kandidaten: je Resort die ungematchten Berichtsnamen gegen die
OSM-Namen, die selbst noch keinem Berichtseintrag zugeordnet sind.

Ausgabe: JSONL, eine Zeile je Kandidat (oder je Quelle, wenn nichts Aehnliches da ist).
    {"resort": "way/…", "kind": "lift", "source": "…", "candidate": "…", "score": 0.83}
Quelle ohne Kandidaten: candidate = null.
"""
from __future__ import annotations

import difflib
import json
import re
from collections import defaultdict
from pathlib import Path

from alias_audit_app import (
    V1, BUNDLE, normalised_name, lift_without_capacity, lift_without_prefix,
    normalised_piste_name, piste_without_number, piste_tokens, token_score, fold,
)


def load_bundle():
    bundle = json.load(open(BUNDLE, encoding="utf-8"))
    resorts = bundle["r"] if isinstance(bundle, dict) else bundle
    return {r["i"]: r for r in resorts if isinstance(r, dict) and r.get("i")}


def lift_key_set(names):
    out = defaultdict(int)
    for n in names:
        out[normalised_name(n)] += 1
        out[normalised_name(lift_without_capacity(n))] += 1
        out[normalised_name(lift_without_prefix(n))] += 1
    return out


def main() -> None:
    by_osm = load_bundle()
    rows = []
    for f in sorted(V1.glob("*.json")):
        if f.name in ("index.json", "bundle.json"):
            continue
        doc = json.load(open(f, encoding="utf-8"))
        target = None
        osm_id = None
        for osm in (doc.get("resort") or {}).get("osmIDs") or []:
            if osm in by_osm:
                target, osm_id = by_osm[osm], osm
                break
        if target is None:
            continue

        # ---- Lifte ----
        bnames = [w[0] for w in (target.get("l") or []) if w and w[0]]
        keys = lift_key_set(bnames)
        used = set()
        unmatched_lifts = []
        for row in doc.get("lifts") or []:
            n = row.get("name") or ""
            hit = any(keys.get(k) for k in (
                normalised_name(n), normalised_name(lift_without_capacity(n)),
                normalised_name(lift_without_prefix(n))))
            if not hit:
                unmatched_lifts.append(n)
        # freie Kandidaten: OSM-Namen, deren Keys kein Berichtsname trifft
        report_keys = set()
        for row in doc.get("lifts") or []:
            n = row.get("name") or ""
            report_keys.update((normalised_name(n), normalised_name(lift_without_capacity(n)),
                                normalised_name(lift_without_prefix(n))))
        free = [n for n in bnames if not any(k in report_keys for k in (
            normalised_name(n), normalised_name(lift_without_capacity(n)),
            normalised_name(lift_without_prefix(n))))]

        for src in unmatched_lifts:
            best, best_score = None, 0.0
            for cand in free:
                score = difflib.SequenceMatcher(None, fold(src), fold(cand)).ratio()
                if score > best_score:
                    best, best_score = cand, score
            rows.append({"resort": osm_id, "kind": "lift", "source": src,
                         "candidate": best, "score": round(best_score, 3)})

        # ---- Pisten ----
        bp = [w[0] for w in (target.get("p") or []) if w and w[0]]
        pkeys = defaultdict(int)
        ptokens = []
        for n in bp:
            pkeys[normalised_piste_name(n)] += 1
            pkeys[normalised_piste_name(piste_without_number(n))] += 1
            ptokens.append((piste_tokens(n), n))

        unmatched_p, matched_candidates = [], set()
        for row in doc.get("pistes") or []:
            n = row.get("name") or ""
            if normalised_piste_name(n) in pkeys or normalised_piste_name(piste_without_number(n)) in pkeys:
                matched_candidates.add(n)
                continue
            toks = piste_tokens(n)
            best, runner = 0.0, 0.0
            for other, cand in ptokens:
                sc = token_score(toks, other)
                if sc > best:
                    runner, best = best, sc
                elif sc > runner:
                    runner = sc
            if best >= 0.5 and best - runner >= 0.1:
                continue
            unmatched_p.append(n)

        for src in unmatched_p:
            best, best_score = None, 0.0
            for cand in bp:
                score = difflib.SequenceMatcher(None, fold(src), fold(cand)).ratio()
                if score > best_score:
                    best, best_score = cand, score
            rows.append({"resort": osm_id, "kind": "piste", "source": src,
                         "candidate": best, "score": round(best_score, 3)})

    out = Path("/Users/jo/.hermes/cache/scratch/alias_candidates.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("Kandidaten:", len(rows), "->", out)
    for r in rows[:15]:
        print(r)


if __name__ == "__main__":
    main()
