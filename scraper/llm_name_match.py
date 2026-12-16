#!/usr/bin/env python3
"""llm_name_match — Klassifiziert Report-Namen (Lifte/Pisten) gegen OSM-Namen via Grok.

ONE-SHOT-TOOL, kein Teil der Pipeline: laeuft ausschliesslich einmalig lokal auf dem
Mac und schreibt seine Ergebnisse als expand-Eintraege/Bereinigungen in die
rule-based scraper/sources/*.json. Der taegliche status.yml-Workflow bleibt
LLM-frei und braucht keinen API-Key — er liest danach nur die verbesserten Quellen.
Der Key (XAI_API_KEY) lebt ausschliesslich in der lokalen, gitignored .env.

Trockenlauf: .venv/bin/python scraper/llm_name_match.py --limit 20 --out /tmp/llm_match_dry.jsonl
Volllauf:    .venv/bin/python scraper/llm_name_match.py --out /tmp/llm_match_all.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = Path(__file__).resolve().parents[2] / "SkiExplorer/SkiExplorer/Resources/resorts-bundle.json"
MODEL = "grok-4.3"
API = "https://api.x.ai/v1/chat/completions"

try:
    import urllib.request
    import urllib.error
except ImportError:  # pragma: no cover
    sys.exit("urllib fehlt")


SYSTEM = """Du ordnest Lift- und Pistennamen aus Statusberichten den offiziellen
OSM-Namen eines Skigebiets zu. Deine Antwort ist striktes JSON.

Regeln:
1. Ordne einen Report-Namen NUR einem Namen aus der Kandidatenliste zu. Erfinde nie Namen.
2. Klassifiziere jeden Report-Namen in genau eine Klasse:
   - "alias": derselbe Lift / dieselbe Piste wie ein Kandidat, nur anders geschrieben
     (Rechtschreibung, Umlaut, Abkuerzung, Kosename, Zusatzwoerter wie "Skilift" oder
     "Bahn"). osm_names enthaelt genau diesen Kandidaten.
   - "group": eine Zeile, die MEHRERE Kandidaten zusammenfasst (z.B. "Heutal-Lifte").
     osm_names enthaelt die Kandidaten. Ist unklar, WELCHE Kandidaten die Gruppe meint
     oder deckt die Gruppe nur einen Teil ab: Klasse "ambiguous" verwenden.
   - "type": keine Anlagenbezeichnung, sondern Typ/Header (z.B. "Teleski", "Tapis
     roulant", "Sessellifte"). osm_names leer.
   - "unmatched": eine echte Anlage ohne Pendant in der Kandidatenliste. osm_names leer.
   - "ambiguous": passt auf mehrere Kandidaten gleich gut, oder Gruppe mit unklarem
     Umfang, oder nicht sicher entscheidbar. osm_names leer.
3. confidence in {high, medium, low}. high nur bei klarer, sicherer Zuordnung.
4. Umlaute, Akzente und Gross-/Kleinschreibung sind KEIN Grund fuer "unmatched".
5. note: hoechstens 5 Woerter, nur wenn die Zuordnung nicht offensichtlich ist. Halte die
   Antwort so kurz wie moeglich: keine Erklaerungen, nur die JSON-Eintraege.

Antworte als JSON-Objekt:
{"matches": [{"report_name": "...", "report_kind": "lift"|"piste",
              "class": "alias"|"group"|"type"|"unmatched"|"ambiguous",
              "osm_names": ["..."], "confidence": "high"|"medium"|"low",
              "note": "..."}]}
Jeder Report-Name bekommt genau einen Eintrag, in der Reihenfolge der Eingabe."""


def load_env() -> str | None:
    key = os.environ.get("XAI_API_KEY")
    if key:
        return key
    envf = ROOT / ".env"
    if envf.exists():
        for line in envf.read_text().splitlines():
            if line.startswith("XAI_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def load_bundle() -> dict[str, tuple[list[str], list[str]]]:
    b = json.load(open(BUNDLE, encoding="utf-8"))
    out = {}
    for r in b["r"]:
        if r.get("t") != "resort":
            continue
        out[r["i"]] = (
            [x[0] for x in (r.get("l") or []) if x and x[0]],
            [x[0] for x in (r.get("p") or []) if x and x[0]],
        )
    return out


def report_paths(limit: int = 0, only: list[str] | None = None) -> list[Path]:
    paths = sorted(
        p for p in (ROOT / "v1").glob("*.json")
        if p.name not in ("index.json", "bundle.json")
    )
    if only:
        want = set(only)
        paths = [p for p in paths if p.stem in want]
        missing = want - {p.stem for p in paths}
        if missing:
            print(f"Warnung, nicht gefunden: {sorted(missing)}", file=sys.stderr)
    return paths[:limit] if limit else paths


def candidates_for(doc: dict, bundle: dict) -> tuple[list[str], list[str]]:
    oids = set((doc.get("resort") or {}).get("osmIDs") or doc.get("osmIDs") or [])
    lifts, pistes = set(), set()
    for o in oids:
        l, p = bundle.get(o, ([], []))
        lifts.update(l)
        pistes.update(p)
    return sorted(lifts), sorted(pistes)


def call_grok(key: str, user_json: dict, model: str = MODEL, max_tokens: int = 16000) -> dict:
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(user_json, ensure_ascii=False)},
        ],
        "response_format": {"type": "json_object"},
        "reasoning_effort": "none",
        "max_tokens": max_tokens,
    }
    req = urllib.request.Request(
        API,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"API {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")
    content = data["choices"][0]["message"]["content"]
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        # manche Modelle wrappen JSON in Markdown
        stripped = content.strip()
        if stripped.startswith("```"):
            stripped = stripped.split("\n", 1)[-1].rsplit("```", 1)[0]
        return json.loads(stripped)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="nur die ersten N Berichte")
    ap.add_argument("--only", default="", help="nur diese Berichte (kommagetrennte Slugs)")
    ap.add_argument("--out", default="/tmp/llm_match_dry.jsonl")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--sleep", type=float, default=0.0, help="Pause zwischen Requests")
    ap.add_argument("--workers", type=int, default=1, help="parallele API-Requests")
    ap.add_argument("--max-tokens", type=int, default=16000, help="Output-Deckel")
    args = ap.parse_args()

    key = load_env()
    if not key:
        sys.exit("XAI_API_KEY fehlt — als Env-Variable oder in .env im Repo-Root ablegen")

    bundle = load_bundle()
    only = [s.strip() for s in args.only.split(",") if s.strip()] or None
    paths = report_paths(args.limit, only)
    out = Path(args.out)
    print(f"{len(paths)} Berichte, Modell {args.model}, Workers {args.workers}, Output {out}", flush=True)

    lock = threading.Lock()
    done = [0]

    def work(p: Path) -> tuple[str, dict | None, str | None]:
        try:
            doc = json.load(open(p, encoding="utf-8"))
            lifts, pistes = candidates_for(doc, bundle)
            user = {
                "resort_id": p.stem,
                "osm_lifts": lifts,
                "osm_pistes": pistes,
                "report_lifts": [x.get("name", "") for x in (doc.get("lifts") or []) if x.get("name")],
                "report_pistes": [x.get("name", "") for x in (doc.get("pistes") or []) if x.get("name")],
            }
            result = call_grok(key, user, args.model, args.max_tokens)
            with lock:
                done[0] += 1
                print(f"ok {p.stem} ({len(user['report_lifts'])}L/{len(user['report_pistes'])}P) "
                      f"[{done[0]}/{len(paths)}]", flush=True)
            return (p.stem, result, None)
        except Exception as e:
            with lock:
                done[0] += 1
                print(f"FAIL {p.stem}: {e} [{done[0]}/{len(paths)}]", flush=True)
            return (p.stem, None, str(e))

    if args.sleep:
        time.sleep(args.sleep)

    with open(out, "w", encoding="utf-8") as fh:
        write_lock = threading.Lock()
        if args.workers <= 1:
            for p in paths:
                sid, result, err = work(p)
                with write_lock:
                    fh.write(json.dumps({"id": sid, "result": result, "error": err},
                                        ensure_ascii=False) + "\n")
                    fh.flush()
        else:
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                for sid, result, err in pool.map(work, paths):
                    with write_lock:
                        fh.write(json.dumps({"id": sid, "result": result, "error": err},
                                            ensure_ascii=False) + "\n")
                        fh.flush()
    print(f"fertig: {done[0]}/{len(paths)}", flush=True)


if __name__ == "__main__":
    main()
