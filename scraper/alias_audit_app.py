#!/usr/bin/env python3
"""Bildet die Match-Regeln der App (LiftStatusStore) in Python nach und zaehlt, wie
viele Zeilen der v1/*.json-Berichte so einen Namenstraeger im Bundle finden.

Das Ergebnis ist die Basis fuer Alias-Nachtraege: was hier nicht matcht, findet die
App auch nicht.
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

V1 = Path("/Users/jo/CodingProjects/snowexplorer-status/v1")
BUNDLE = Path("/Users/jo/CodingProjects/SkiExplorer/SkiExplorer/Resources/resorts-compact.json")
ALIASES = Path("/Users/jo/CodingProjects/SkiExplorer/SkiExplorer/Resources/status-aliases.json")

STOP = {"abfahrt", "piste", "skiroute", "skiweg", "route", "the", "and", "und"}
LIFT_WORDS = ["gondelbahn", "sesselbahn", "schlepplift", "sessellift", "kabinenbahn",
              "seilbahn", "panoramabahn", "lift", "bahn"]


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.lower()


def alnum(s: str) -> str:
    return "".join(c for c in s if c.isalnum())


def normalised_name(s: str) -> str:
    return alnum(fold(s))


def lift_without_capacity(s: str) -> str:
    return re.sub(r"^\s*\d+\s*er\s*", "", s, flags=re.IGNORECASE)


def lift_without_prefix(s: str) -> str:
    text = re.sub(r"^\s*\d+\s*er\s*", "", s, flags=re.IGNORECASE)
    for _ in range(2):
        text = re.sub(r"^\s*\d+[a-zA-Z]?\s+", "", text)
        text = re.sub(r"^\s*[A-Z]\d+\s+", "", text)
    for w in LIFT_WORDS:
        text = re.sub(w, " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+\d+[a-zA-Z]?$", "", text)
    for code in ["tk", "tsd", "tsf", "ts", "tc", "sl", "tapis", "seggiovia", "sciovia",
                 "rullband", "förderband", "skilift", "übungsband", "chairlift", "chair",
                 "magic carpet"]:
        text = re.sub(r"^\s*" + re.escape(code) + r"\s+", "", text, flags=re.IGNORECASE)
    return text


def normalised_piste_name(s: str) -> str:
    f = fold(s)
    for w in ("abfahrt", "skiroute", "piste", "skiweg"):
        f = f.replace(w, " ")
    return alnum(f)


def piste_without_number(s: str) -> str:
    return re.sub(r"^\s*\d+[a-zA-Z]?\s*[-–·]?\s*", "", s)


def piste_tokens(s: str) -> frozenset[str]:
    f = fold(s)
    cleaned = "".join(c if c.isalnum() else " " for c in f)
    return frozenset(w for w in cleaned.split() if w not in STOP)


def token_score(lhs, rhs) -> float:
    if not lhs or not rhs:
        return 0.0
    common = lhs & rhs
    if not any(len(w) >= 4 for w in common):
        return 0.0
    return len(common) / min(len(lhs), len(rhs))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", help="nur dieses Report-Jahr: eine Datei angeben (stem)")
    ap.add_argument("--examples", type=int, default=0, help="so viele ungematchte Lifte zeigen")
    args = ap.parse_args()

    bundle = json.load(open(BUNDLE, encoding="utf-8"))
    aliases = json.load(open(ALIASES, encoding="utf-8")) if ALIASES.exists() else {}
    alias_hits = 0
    resorts = bundle["r"] if isinstance(bundle, dict) else bundle
    by_osm = {r["i"]: r for r in resorts if isinstance(r, dict) and r.get("i")}

    stats = Counter()
    leftover: dict[str, Counter] = {"lift": Counter(), "piste": Counter()}

    files = sorted(V1.glob("*.json"))
    files = [f for f in files if f.name not in ("index.json", "bundle.json")]
    if args.report:
        files = [f for f in files if f.stem == args.report]

    for f in files:
        doc = json.load(open(f, encoding="utf-8"))
        target = None
        for osm in (doc.get("resort") or {}).get("osmIDs") or []:
            if osm in by_osm:
                target = by_osm[osm]
                break
        if target is None:
            continue
        stats["reports"] += 1

        # ---------- Lifte: strict -> capacity-stripped -> loose ----------
        bl = [w[0] for w in (target.get("l") or []) if w and w[0]]
        strict = {}
        cap = {}
        loose = {}
        amb, capamb, looseamb = set(), set(), set()
        for n in bl:
            k = normalised_name(n)
            if k in strict:
                amb.add(k)
            strict[k] = n
            c = normalised_name(lift_without_capacity(n))
            if c in cap:
                capamb.add(c)
            cap[c] = n
            l = normalised_name(lift_without_prefix(n))
            if l in loose:
                looseamb.add(l)
            loose[l] = n
        for k in amb:
            strict.pop(k, None)
        for k in capamb:
            cap.pop(k, None)
        for k in looseamb:
            loose.pop(k, None)

        report_osms = (doc.get("resort") or {}).get("osmIDs") or []
        for osm in report_osms:
            for src, tgt in ((aliases.get(osm) or {}).get("lifts") or {}).items():
                strict[normalised_name(src)] = tgt
        lift_tokens = [(piste_tokens(n), n) for n in bl]
        for row in doc.get("lifts") or []:
            n = row.get("name") or ""
            stats["lift_total"] += 1
            hit = (normalised_name(n) in strict
                   or normalised_name(lift_without_capacity(n)) in cap
                   or normalised_name(lift_without_prefix(n)) in loose)
            if not hit:
                toks = piste_tokens(n)
                best = runner = 0.0
                for other, _ in lift_tokens:
                    sc = token_score(toks, other)
                    if sc > best:
                        runner, best = best, sc
                    elif sc > runner:
                        runner = sc
                hit = best >= 0.5 and best - runner >= 0.1
            if hit:
                stats["lift_match"] += 1
            else:
                leftover["lift"][n] += 1

        # ---------- Pisten: withNumber -> withoutNumber -> token overlap ----------
        bp = [w[0] for w in (target.get("p") or []) if w and w[0]]
        by_key = {}
        by_name = {}
        by_name_cancel = set()
        token_index = []
        for n in bp:
            by_key[normalised_piste_name(n)] = n
            k = normalised_piste_name(piste_without_number(n))
            if k in by_name:
                by_name_cancel.add(k)
            by_name[k] = n
            token_index.append((piste_tokens(n), n))
        for k in by_name_cancel:
            by_name.pop(k, None)
        for osm in report_osms:
            for src, tgt in ((aliases.get(osm) or {}).get("pistes") or {}).items():
                by_key[normalised_piste_name(src)] = tgt

        for row in doc.get("pistes") or []:
            n = row.get("name") or ""
            stats["piste_total"] += 1
            with_number = normalised_piste_name(n)
            without = normalised_piste_name(piste_without_number(n))
            ok = with_number in by_key or without in by_name
            if not ok:
                toks = piste_tokens(n)
                best = 0.0
                runner = 0.0
                for other, _ in token_index:
                    sc = token_score(toks, other)
                    if sc > best:
                        runner, best = best, sc
                    elif sc > runner:
                        runner = sc
                ok = best >= 0.5 and best - runner >= 0.1
            if ok:
                stats["piste_match"] += 1
            else:
                leftover["piste"][n] += 1

    print(json.dumps(stats, indent=1, ensure_ascii=False))
    print("lift unmatched:", stats["lift_total"] - stats["lift_match"],
          " piste unmatched:", stats["piste_total"] - stats["piste_match"])
    if args.examples:
        print(leftover["lift"].most_common(args.examples))


if __name__ == "__main__":
    main()
