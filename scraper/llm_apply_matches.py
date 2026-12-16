#!/usr/bin/env python3
"""llm_apply_matches — Schreibt LLM-Klassifikation als expand/skip in die Quellen.

ONE-SHOT-TOOL, kein Teil der Pipeline (wie llm_name_match.py).

Input: JSONL aus llm_name_match.py ({"id": slug, "result": {"matches": [...]}}).

Regeln:
- alias (confidence high, genau 1 osm_name, report != osm): expand {report: [osm]}.
  Der osm_name muss per Normalisierung eindeutig einem Kandidaten aus dem Bundle
  entsprechen; geschrieben wird immer der exakte Kandidaten-String (Grounding).
- group (high, >=2 osm_names): expand {report: [osm, ...]}, gleiche Guardrails.
- type (high, nur report_kind lift): Ganznamen-Regex in skip der lifts-Regel.
  kind "text" unterstuetzt kein skip -> nur Durchsichtliste, keine Aenderung.
- Doppelbelegung: zeigt ein expand-Ziel zweimal auf denselben Kandidaten (z.B.
  4A und 4B -> 第4ペアリフト), werden beide Eintraege verworfen (Status-Konflikt).
- alles andere: Durchsichtliste.

Default ist --dry: nur Anzeige. Mit --write wird geschrieben.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = Path(__file__).resolve().parents[2] / "SkiExplorer/SkiExplorer/Resources/resorts-bundle.json"
V1 = ROOT / "v1"
SOURCES = ROOT / "scraper" / "sources"


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s).strip().casefold()


def load_bundle() -> dict[str, tuple[list[str], list[str]]]:
    b = json.load(open(BUNDLE, encoding="utf-8"))
    out = {}
    for r in b["r"]:
        if r.get("t") == "resort":
            out[r["i"]] = (
                [x[0] for x in (r.get("l") or []) if x and x[0]],
                [x[0] for x in (r.get("p") or []) if x and x[0]],
            )
    return out


def candidates_for(doc: dict, bundle: dict) -> tuple[set[str], set[str]]:
    oids = set((doc.get("resort") or {}).get("osmIDs") or doc.get("osmIDs") or [])
    lifts, pistes = set(), set()
    for o in oids:
        l, p = bundle.get(o, ([], []))
        lifts.update(l)
        pistes.update(p)
    return lifts, pistes


def load_results(jsonl: Path) -> dict[str, dict]:
    """Letzte gueltige Zeile pro ID gewinnt (Fehlversuche ueberschreiben)."""
    rows: dict[str, dict] = {}
    for line in open(jsonl, encoding="utf-8"):
        d = json.loads(line)
        if "result" in d:
            rows[d["id"]] = d["result"]
        else:
            rows.pop(d["id"], None)
    return rows


def source_for(doc: dict, source_index: dict[str, str]) -> str | None:
    """Bericht -> Quelldatei ueber osmID-Schnitt, Fallback Dateiname."""
    oids = set((doc.get("resort") or {}).get("osmIDs") or doc.get("osmIDs") or [])
    for o in oids:
        if o in source_index:
            return source_index[o]
    return None


def fuzzy_targets(osm_names: list[str], cands: set[str]) -> list[str]:
    """Ersetzt Modell-Strings durch exakte Kandidaten-Strings; None wenn nicht eindeutig."""
    by_norm: dict[str, list[str]] = defaultdict(list)
    for c in cands:
        by_norm[norm(c)].append(c)
    targets: list[str] = []
    for name in osm_names:
        hits = by_norm.get(norm(name))
        if hits is None or len(hits) != 1:
            return []
        targets.append(hits[0])
    return targets


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", help="JSONL aus llm_name_match.py")
    ap.add_argument("--write", action="store_true", help="Aenderungen wirklich schreiben")
    ap.add_argument("--review", default="/tmp/llm_match_review.jsonl",
                    help="Durchsichtliste (unmatched/ambiguous/medium/low)")
    args = ap.parse_args()

    bundle = load_bundle()
    results = load_results(Path(args.results))
    print(f"Klassifikationen: {len(results)} Berichte")

    source_index: dict[str, str] = {}
    for p in SOURCES.glob("*.json"):
        try:
            for oid in json.load(open(p, encoding="utf-8")).get("osmIDs") or []:
                source_index.setdefault(oid, p.stem)
        except Exception:
            pass

    written, skipped_dup, skipped_ground, skipped_conf = 0, 0, 0, 0
    type_count, type_skipped_text = 0, 0
    review_rows: list[dict] = []
    plans: dict[str, dict] = {}

    for sid, result in sorted(results.items()):
        doc_path = V1 / f"{sid}.json"
        if not doc_path.exists():
            continue
        doc = json.load(open(doc_path, encoding="utf-8"))
        src_slug = source_for(doc, source_index)
        if not src_slug:
            print(f"  {sid}: keine Quelle zuordenbar, uebersprungen")
            continue
        src_path = SOURCES / f"{src_slug}.json"
        if not src_path.exists():
            print(f"  {sid}: Quelle {src_slug} fehlt, uebersprungen")
            continue
        source = json.load(open(src_path, encoding="utf-8"))
        lifts_cand, pistes_cand = candidates_for(doc, bundle)

        # expand-Ziele ueber beide Regeln zaehlen (Doppelbelegung)
        used: Counter = Counter()
        new_expand_l: dict[str, list[str]] = {}
        new_expand_p: dict[str, list[str]] = {}
        skips: set[str] = set()
        pending: list[dict] = []

        for m in result.get("matches", []):
            cls, kind = m.get("class"), m.get("report_kind")
            conf = m.get("confidence")
            osm = m.get("osm_names") or []
            rname = m.get("report_name", "")

            if cls in ("unmatched", "ambiguous") or conf != "high":
                if cls in ("unmatched", "ambiguous") or conf in ("medium", "low"):
                    review_rows.append({"id": sid, "slug": src_slug, **m})
                continue

            if cls == "alias" and len(osm) == 1:
                cands = lifts_cand if kind == "lift" else pistes_cand
                targets = fuzzy_targets(osm, cands)
                if not targets:
                    skipped_ground += 1
                    pending.append({"reason": "grounding", "match": m})
                    continue
                if norm(rname) == norm(targets[0]):
                    continue  # Exakt-Match, App findet das schon
                target_map = new_expand_l if kind == "lift" else new_expand_p
                target_map[rname] = targets

            elif cls == "group" and len(osm) >= 2:
                cands = lifts_cand if kind == "lift" else pistes_cand
                targets = fuzzy_targets(osm, cands)
                if not targets:
                    skipped_ground += 1
                    pending.append({"reason": "grounding", "match": m})
                    continue
                target_map = new_expand_l if kind == "lift" else new_expand_p
                target_map[rname] = targets

            elif cls == "type" and kind == "lift":
                skips.add(rname)
                type_count += 1

            elif cls == "type" and kind == "piste":
                review_rows.append({"id": sid, "slug": src_slug, **m})

        # Doppelbelegung pruefen (eine expand-Zielzeile pro Kandidat)
        final_expand_l, final_expand_p = {}, {}
        for target_map, out in ((new_expand_l, final_expand_l), (new_expand_p, final_expand_p)):
            for rname, targets in target_map.items():
                if any(used[t] for t in targets):
                    skipped_dup += 1
                    pending.append({"reason": "dup", "match": {"report_name": rname, "osm_names": targets}})
                    continue
                out[rname] = targets
                for t in targets:
                    used[t] += 1

        changes = {}
        if final_expand_l or final_expand_p:
            ext = source.setdefault("extract", {})
            if final_expand_l:
                l_rule = ext.setdefault("lifts", {})
                l_rule["expand"] = {**(l_rule.get("expand") or {}), **final_expand_l}
                changes["expand_lifts"] = final_expand_l
            if final_expand_p:
                p_rule = ext.setdefault("pistes", {})
                p_rule["expand"] = {**(p_rule.get("expand") or {}), **final_expand_p}
                changes["expand_pistes"] = final_expand_p

        if skips:
            ext = source.get("extract") or {}
            lifts_rule = ext.get("lifts") or {}
            kind = source.get("kind")
            if kind == "text" or (not lifts_rule and kind not in (None, "html", "browser", "json", "json_script", "parts")):
                type_skipped_text += len(skips)
                for s in skips:
                    review_rows.append({"id": sid, "slug": src_slug,
                                        "class": "type", "report_kind": "lift",
                                        "report_name": s, "note": f"skip nicht moeglich (kind={kind})"})
            else:
                pattern = "^(?:" + "|".join(re.escape(s) for s in sorted(skips)) + ")$"
                old_skip = lifts_rule.get("skip")
                lifts_rule["skip"] = f"(?:{old_skip})|{pattern}" if old_skip else pattern
                ext["lifts"] = lifts_rule
                source["extract"] = ext
                changes["skip"] = sorted(skips)

        if changes:
            plans[sid] = {"slug": src_slug, "changes": changes, "pending": pending}
            if args.write:
                src_path.write_text(json.dumps(source, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8")
                written += 1
            else:
                written += 1

    print(f"\nModus: {'WRITE' if args.write else 'DRY-RUN (nichts geschrieben)'}")
    print(f"Quellen mit Aenderungen: {written}")
    print(f"expand-Eintraege: {sum(len(p['changes'].get('expand_lifts', {})) for p in plans.values())} lifts, "
          f"{sum(len(p['changes'].get('expand_pistes', {})) for p in plans.values())} pistes")
    print(f"skip-Zeilen (type): {type_count} (davon kind-text, nur Durchsicht: {type_skipped_text})")
    print(f"verworfen: {skipped_ground} Grounding, {skipped_dup} Doppelbelegung, {skipped_conf} Confidence")
    print(f"Durchsichtliste: {len(review_rows)} Eintraege -> {args.review}")

    with open(args.review, "w", encoding="utf-8") as fh:
        for row in review_rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    # Anzeige der Plaene
    for sid, plan in sorted(plans.items())[:15]:
        print(f"\n{sid} ({plan['slug']}):")
        for name, val in plan["changes"].items():
            if isinstance(val, dict):
                for k, v in list(val.items())[:4]:
                    print(f"  expand {k!r} -> {v}")
            else:
                print(f"  skip: {val[:6]}{' ...' if len(val) > 6 else ''}")
        if plan["pending"]:
            print(f"  verworfen: {[p['reason'] for p in plan['pending']]}")


if __name__ == "__main__":
    main()
