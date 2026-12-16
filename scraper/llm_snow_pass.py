#!/usr/bin/env python3
"""llm_snow_pass.py — One-shot Grok-Pass: Schneehoehen-Konfiguration fuer Quellen.

Architektur wie llm_name_match.py: laeuft ausschliesslich einmalig lokal, nie in der
Pipeline. Grok entscheidet pro Quelle, ob/wie die Betreiberseite Schneehoehen zeigt,
und liefert eine `extract.snow`-Spec oder eine `snow_url` — Grounding und Verifikation
bleiben rule-based (llm_apply_snow.py + build.py --only).

Input: Quelle (url, kind, headers) + sichtbarer Seitentext + Rohtext-Zeilen mit 'cm'.
Pre-Gate: kein 'cm' + Schneewort in Text oder Rohtext -> verdict none ohne LLM-Call.

Usage:
  .venv/bin/python scraper/llm_snow_pass.py --limit 30 --out /tmp/snow_pass.jsonl
  .venv/bin/python scraper/llm_snow_pass.py --only slug1,slug2 --out /tmp/snow_retry.jsonl
  Volllauf: --workers 8
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scraper"))

import build  # noqa: E402

API = "https://api.x.ai/v1/chat/completions"
MODEL = "grok-4.3"

SNOW_WORDS = re.compile(
    r"schneeh|schneelage|schneedecke|schneebericht|neuschnee|snow\s*depth|snow\s*height|"
    r"snow\s*base|fresh\s*snow|new\s*snow|snowfall|hauteur\s*de\s*neige|enneigement|"
    r"neige\s*fraîche|altezza\s*neve|neve\s*in\s*pista|snød|snödjup|snöhöjd|nysnö|"
    r"stanie\s*śniegu|śnieg|sne\s*|снег", re.I,
)

KINDS_OK = {"html", "text", "json_html", "json", "parts"}

SYSTEM = """Du bist ein Schneebericht-Analyst fuer Skigebiete. Ich gebe dir den sichtbaren Text
der Lift-/Pistenstatus-Seite eines Skigebiets sowie Zeilen des Seiten-Rohtexts, die 'cm'
enthalten. Entscheide, wie die Seite Schneehoehen zeigt, und antworte NUR mit JSON.

Schema:
{"verdict": "spec" | "snow_url" | "none",
 "spec": {"valley": "regex", "mountain": "regex", "new": "regex", "depth": "regex"} (nur bei verdict spec, nur Felder die es gibt),
 "snow_url": "url" (nur bei verdict snow_url, absolut),
 "note": "<=5 Woerter"}

Regeln:
- valley/mountain/depth = Schneehoehe (cm), new = Neuschnee (cm).
- Nur echte, aktuelle cm-Werte. Keine Jahres- oder Saison-Summen (z.B. 'Year 159 cm' ist KEIN new), keine Hoehenmeter (z.B. '2240 m').
- 'Bottom 0 cm' / Wochenschnee-Zeilen sind keine Tal-Schneehoehe, wenn die Seite sie so beschreibt.
- Spannen '5-40 cm' sind eine Spanne; gibt es Tal/Berg-Labels, bestimmen sie die Zuordnung.
- 'En haut/En bas', 'Berg/Tal', 'top/bottom', 'Ort/Skigebiet' Labels: valley=unterer, mountain=oberer Wert.
- Regex fuer extract.snow laeuft auf dem Seitentext ohne Tags und spaeter auf dem Rohtext: einfache, robuste Muster mit GENAU EINER Capture-Gruppe, z.B. (\\d{1,3})\\s*cm\\s*Schneehoehe\\s*Tal. In JSON-Strings normale Backslashes. Keine zweite Gruppe (keine /-Paare in einer Regex).
- Derselbe Regex darf NICHT fuer zwei verschiedene Felder stehen.
- Paare '5/40 cm' oder 'x / y cm': zwei getrennte Regexe fuer valley und mountain, oder depth, nie ein Regex mit zwei Gruppen.
- Vermutet die Seite die Werte nur auf einer verlinkten Schneebericht-Seite (Linktext wie Schneebericht/Snow report/Neige): verdict snow_url mit der vollen URL.
- Keine Werte erkennbar: verdict none, nichts erfinden.
- Nur Zahlen 0-999 cm."""

SNOW_WORDS_RUN = re.compile(
    r"schneeh|schneelage|schneedecke|schneebericht|neuschnee|snow\s*depth|snow\s*height|"
    r"snow\s*base|fresh\s*snow|new\s*snow|snowfall|hauteur\s*de\s*neige|enneigement|"
    r"neige\s*fraîche|altezza\s*neve|neve\s*in\s*pista|nieve|grosor|espesor|snød|snödjup|"
    r"snöhöjd|nysnö|stanie\s*śniegu|śnieg|снег|積雪|降雪", re.I,
)


def load_sources():
    out = []
    for p in sorted((ROOT / "scraper" / "sources").glob("*.json")):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        if d.get("kind") not in KINDS_OK or not d.get("url"):
            continue
        ex = d.get("extract") or {}
        if ex.get("snow") or d.get("snow_url"):
            continue
        # v1-Report mit Schneewert -> laeuft schon
        try:
            r = json.load(open(ROOT / "v1" / f"{p.stem}.json", encoding="utf-8"))
            s = r.get("snow") or {}
            if any(v not in (None, 0) for v in s.values()):
                continue
        except Exception:
            pass
        out.append((p.stem, d))
    return out


def fetch_page(d):
    return build.fetch(d["url"], headers=d.get("headers"))


def page_parts(html):
    text = build.page_text(html) or ""
    cm_lines = [ln.strip() for ln in (html or "").splitlines()
                if "cm" in ln.lower() and len(ln.strip()) < 300]
    cm_blob = "\n".join(cm_lines)[:4000]
    # Schnee-Links aus dem Roh-HTML (fuer snow_url-Verdikte)
    links = []
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html or "", re.I | re.S):
        href, label = m.group(1), re.sub(r"<[^>]+>", "", m.group(2)).strip()
        if SNOW_WORDS_RUN.search(href) or SNOW_WORDS_RUN.search(label):
            links.append(f"{label} -> {href}")
    link_blob = "\n".join(dict.fromkeys(links))[:1500]
    return text[:9000], cm_blob, link_blob


def has_signal(text, cm_blob, link_blob):
    # cm-Werte irgendwo ODER verlinkter Schneebericht -> Modell entscheidet.
    blob = (text or "") + "\n" + (cm_blob or "")
    return bool(re.search(r"\d{1,3}\s*cm", blob, re.I) or link_blob)


def ask_grok(key, text, cm_blob, link_blob=""):
    body = {
        "model": MODEL,
        "reasoning_effort": "none",
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"SICHTBARER TEXT:\n{text}\n\nROHTEXT-ZEILEN MIT CM:\n{cm_blob}\n\nSCHNEE-LINKS:\n{link_blob}"},
        ],
        "max_tokens": 1000,
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(
        API,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode())
    return data["choices"][0]["message"]["content"]


def clean(content):
    content = content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S)
    return json.loads(content)


def process(entry):
    slug, d = entry
    try:
        html = fetch_page(d)
        text, cm_blob, link_blob = page_parts(html)
        if not has_signal(text, cm_blob, link_blob):
            return slug, {"verdict": "none", "note": "gate"}, None
        raw = ask_grok(key, text, cm_blob, link_blob)
        res = clean(raw)
        res.setdefault("note", "")
        return slug, res, None
    except Exception as e:
        return slug, None, str(e)[:200]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    ap.add_argument("--only", default="")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    global key
    key = os.environ.get("XAI_API_KEY") or ""
    if not key:
        sys.exit("XAI_API_KEY fehlt")

    sources = load_sources()
    if args.only:
        wanted = set(args.only.split(","))
        sources = [(s, d) for s, d in sources if s in wanted]
    if args.limit:
        sources = sources[: args.limit]
    print(f"Pool: {len(sources)} Quellen", file=sys.stderr)

    done = {}
    if Path(args.out).exists():
        for ln in Path(args.out).read_text(encoding="utf-8").splitlines():
            try:
                j = json.loads(ln)
                done[j["id"]] = j
            except Exception:
                pass
    todo = [(s, d) for s, d in sources if s not in done]
    print(f"offen: {len(todo)}", file=sys.stderr)

    import threading
    lock = threading.Lock()
    with open(args.out, "a", encoding="utf-8") as fh:

        def run(entry):
            slug, res, err = process(entry)
            line = json.dumps({"id": slug, "result": res, "error": err}, ensure_ascii=False)
            with lock:
                fh.write(line + "\n")
                fh.flush()
            return slug, res, err

        with cf.ThreadPoolExecutor(max_workers=args.workers) as ex:
            futures = [ex.submit(run, e) for e in todo]
            for fut in cf.as_completed(futures):
                slug, res, err = fut.result()
                verdict = (res or {}).get("verdict") if isinstance(res, dict) else "ERR"
                print(f"{slug}: {verdict} {err or ''}", file=sys.stderr)

    n = {}
    for ln in Path(args.out).read_text(encoding="utf-8").splitlines():
        j = json.loads(ln)
        if j["error"]:
            n["err"] = n.get("err", 0) + 1
        else:
            v = j["result"]["verdict"]
            n[v] = n.get(v, 0) + 1
    print(f"FERTIG: {n}", file=sys.stderr)


if __name__ == "__main__":
    main()
