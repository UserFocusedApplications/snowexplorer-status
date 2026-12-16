#!/usr/bin/env python3
"""planned_open_rollout — Verschiebt geplante-Oeffnungs-Woerter in plannedOpen-Listen.

One-Shot-Werkzeug (wie llm_name_match.py): einmalig lokal, nie in der Pipeline.

Regeln:
- Kandidaten: Wort endet auf soon/scheduled/planned ODER enthaelt geplant/
  voraussichtlich/preparing/vorbereitung/preparation.
- Negativ: 'closing soon' (schliesst bald), 'unplanned' bleiben draussen.
- prévision/prevision/in_prevision werden NICHT angefasst (Val-Thorens-Falle:
  heisst oft 'Status noch nicht veroeffentlicht', nicht 'oeffnet morgen').
- Nur die lifts-Regel: das Report-Schema kennt plannedOpen bisher nur bei Liften.
- Woerter bleiben in der unknown-Liste (Anzeige bleibt ehrlich), plannedOpen ist
  ein Zusatzflag fuer den Tripplaner. Woerter in der open-Liste (scheduled als
  open gemappt) werden daraus entfernt.

Probelauf ohne --write, dann --write.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NEG = ("closing soon", "unplanned")


def is_planned(word: str) -> bool:
    w = word.strip().casefold()
    if not w or w in NEG:
        return False
    if w.endswith("soon") or w.endswith("scheduled") or w.endswith("planned"):
        return True
    return any(t in w for t in ("geplant", "voraussichtlich", "preparing",
                                "vorbereitung", "preparation"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    changed, total_planned = [], 0
    for p in sorted((ROOT / "scraper" / "sources").glob("*.json")):
        d = json.load(open(p, encoding="utf-8"))
        rule = ((d.get("extract") or {}).get("lifts") or {})
        moved, from_open = [], []
        for w in list(rule.get("unknown") or []):
            if is_planned(str(w)):
                moved.append(w)
        for w in list(rule.get("open") or []):
            if is_planned(str(w)):
                from_open.append(w)
        if not moved and not from_open:
            continue
        if moved:
            planned = list(rule.get("plannedOpen") or []) + moved
            rule["plannedOpen"] = sorted(set(planned))
        if from_open:
            rule["open"] = [w for w in rule["open"] if w not in from_open]
        if args.write:
            d.setdefault("extract", {})["lifts"] = rule
            p.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        changed.append((p.stem, moved, from_open))
        total_planned += len(moved) + len(from_open)

    print(f"Modus: {'WRITE' if args.write else 'DRY-RUN'}")
    print(f"Quellen geaendert: {len(changed)}, plannedOpen-Woerter: {total_planned}")
    for slug, moved, from_open in changed[:20]:
        print(f"  {slug}: +{moved[:3]}" + (f" (aus open entfernt: {from_open})" if from_open else ""))


if __name__ == "__main__":
    main()
