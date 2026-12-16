#!/usr/bin/env python3
"""Tabellen-Sniffer fuer offene Gebiete mit 1-9 Liften (auto_table_scan).

Sucht auf der Betreiber-Webseite (Startseite + Status-Links) nach HTML-Tabellen, die
Liftnamen und Statuswoerter (offen/geschlossen/open/closed/...) fuehren, und schreibt
daraus Quellen-JSONs. Probelauf: ohne --write wird nur berichtet.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import unicodedata
import collections
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = Path(__file__).resolve().parents[2] / "SkiExplorer/SkiExplorer/Resources/resorts-bundle.json"
SCRATCH = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scraper"))
import build  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402

import threading
LOCK = threading.Lock()
WRITE_FLAG = [False]


def record(res, out_path):
    with LOCK:
        with open(out_path, "a") as fh:
            fh.write(json.dumps({k: v for k, v in res.items() if k != "source"}, ensure_ascii=False) + "\n")
        if res.get("ok"):
            print("OK", res["slug"], res.get("good"), res.get("overlap"), res.get("url", "")[:90], flush=True)
            if WRITE_FLAG[0]:
                (ROOT / "scraper/sources" / f"{res['slug']}.json").write_text(
                    json.dumps(res["source"], ensure_ascii=False, indent=1) + "\n")


KW = re.compile(r"status|lift|piste|snow|condition|trail|offen|geöffnet|anlagen|report|live|schnee|betrieb|langlauf", re.I)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def css_path(el) -> str:
    parts = []
    while el is not None and getattr(el, "name", None) not in (None, "[document]"):
        parent = el.parent
        if parent is None:
            break
        sibs = [c for c in parent.find_all(el.name, recursive=False)]
        parts.append(f"{el.name}:nth-of-type({sibs.index(el) + 1})")
        el = parent
    return " > ".join(reversed(parts))


def looks_like(name: str, names: set[str]) -> bool:
    n = norm(name)
    low = (name or "").strip().casefold()
    for x in names:
        if x.startswith("RAW:"):
            r = x[4:]
            if len(r) >= 2 and (r in low or low in r):
                return True
            continue
        if len(n) >= 4 and (n == x or (len(x) >= 4 and (x in n or n in x))):
            return True
    return False


def scan_table(table, names: set[str]):
    rows = table.find_all("tr")
    if not rows or len(rows) > 250:
        return None
    cells = [[c.get_text(" ", strip=True) for c in r.find_all(["td", "th"])] for r in rows]
    ncol = max(len(c) for c in cells)
    if ncol < 2:
        return None
    st_col, st_best = None, 0
    for j in range(ncol):
        hits = sum(1 for c in cells if j < len(c) and build.interpret(c[j], [], []) in ("open", "closed"))
        if hits > st_best:
            st_col, st_best = j, hits
    if st_best < 1:
        return None
    nm_col, nm_best = None, 0
    for j in range(ncol):
        if j == st_col:
            continue
        hits = sum(1 for c in cells if j < len(c) and looks_like(c[j], names))
        if hits > nm_best:
            nm_col, nm_best = j, hits
    if nm_best < 1:
        return None
    return {"table": table, "st_col": st_col, "nm_col": nm_col, "rows": len(rows)}



STATUS_STRIP_RE = re.compile(
    r"(?i)^(.*?)[\s\-–:|]*(?:open|opened|closed|offen|geöffnet|geschlossen|aperto|aperta|chiuso|chiusa|"
    r"ouvert|ouverte|ferme|fermee|abierto|abierta|cerrado|cerrada|otvorene|zatvorene|stangd|stangt|stengt|"
    r"oppet|oppen|apen)\s*$"
)
CLASS_OPEN = ("open", "opened", "offen", "geoffnet", "aperto", "aperta", "ouvert", "ouverte", "abierto",
              "abierta", "otvorene", "oppet", "oppen", "apen", "avoin", "green", "gruen")
CLASS_CLOSED = ("closed", "close", "geschlossen", "chiuso", "chiusa", "ferme", "fermee", "cerrado", "cerrada",
                "zatvorene", "stangd", "stangt", "stengt", "suljettu", "kiinni", "red", "rot")


def class_status(cls: str) -> str:
    """Nur echte Statustokens: open/closed oder ein Klassenname, der damit endet (-open, --closed)."""
    for tok in (cls or "").split():
        tl = tok.lower()
        parts = tl.split("-")
        for w in CLASS_CLOSED:
            if tl == w or tl.endswith("-" + w) or w in parts:
                return "closed"
        for w in CLASS_OPEN:
            if tl == w or tl.endswith("-" + w) or w in parts:
                return "open"
    return ""


def scan_classes(soup, names: set[str]):
    """CSS-Klassen statt Zelltext: Zeilen, deren Status als Klasse am Element oder Kind haengt."""
    pairs = []
    for el in soup.find_all(["li", "div", "tr", "span", "p", "a", "td"]):
        cls = " ".join(el.get("class") or [])
        if not cls or not class_status(cls):
            continue
        row = el
        for _ in range(3):
            txt = row.get_text(" ", strip=True)
            if txt and len(txt) <= 140:
                m = STATUS_STRIP_RE.match(txt)
                cand = m.group(1) if m else txt
                if looks_like(cand, names) or looks_like(txt, names):
                    pairs.append((row, el))
                    break
            if row.parent is None:
                break
            row = row.parent
    if not pairs:
        return []
    byrow = {}
    for row, el in pairs:
        byrow.setdefault(id(row), (row, el))
    vals = list(byrow.values())
    rows = [r for r, _ in vals]
    sts = [e for _, e in vals]
    tagc = collections.Counter(e.name for e in sts).most_common(1)[0][0]
    common = set.intersection(*[set(e.get("class") or []) for e in sts]) if sts else set()
    common = {c for c in common if not class_status(c)}
    if common:
        st_sel = tagc + "." + ".".join(sorted(common)[:2])
    elif all(e.name == tagc for e in sts):
        st_sel = tagc
    else:
        st_sel = ""
    alt = "|".join(CLASS_OPEN + CLASS_CLOSED)
    base = {"name": ["", "text"], "status": [st_sel, "@class"],
            "open": list(CLASS_OPEN), "closed": list(CLASS_CLOSED)}
    rules, seen = [], set()

    def add(sel):
        if sel and sel not in seen:
            seen.add(sel)
            rules.append(dict(base, rows=sel))

    toks = []
    for e in sts:
        for t in (e.get("class") or []):
            if class_status(t):
                toks.append(t.lower())
    for best, _ in collections.Counter(toks).most_common(4):
        word = next((w for w in CLASS_CLOSED + CLASS_OPEN if best.endswith(w) and best != w), "")
        if word and len(best) - len(word) >= 4:
            add(f"{rows[0].name}[class*='{best[:-len(word)]}']")
        else:
            add(f"{rows[0].name}." + best)
    rc = rows[0].get("class") or []
    if rc:
        add(rows[0].name + "." + ".".join(sorted(rc)[:3]))
    parent = rows[0].parent
    if parent is not None:
        add(css_path(parent) + " > " + rows[0].name)
    return rules


def work(target):
    rid, name, slug, lifts, pistes, site = target
    names = {norm(x) for x in lifts + pistes if x and len(norm(x)) >= 4}
    names |= {"RAW:" + x.strip().casefold() for x in lifts + pistes if x and len(norm(x)) < 4}
    urls = []
    try:
        html = build.fetch(site, timeout=12)
    except Exception:
        return {"slug": slug, "id": rid, "name": name, "ok": False, "reason": "fetch"}
    if not html:
        return {"slug": slug, "id": rid, "name": name, "ok": False, "reason": "empty"}
    urls.append((site, html))
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True)[:400]:
        if KW.search(a["href"] + " " + a.get_text(" ", strip=True)):
            u = urllib.parse.urljoin(site, a["href"])
            if u not in [x[0] for x in urls]:
                urls.append((u, None))
    urls = urls[:4]
    for u, page in urls:
        if page is None:
            try:
                page = build.fetch(u, timeout=12)
            except Exception:
                continue
            if not page:
                continue
        try:
            s = BeautifulSoup(page, "html.parser")
            cands = []
            for t in s.find_all("table"):
                c = scan_table(t, names)
                if c:
                    c["score"] = c["rows"]
                    cands.append(c)
        except Exception:
            continue
        rule = None
        if cands:
            c = max(cands, key=lambda x: x["rows"])
            sel = css_path(c["table"])
            rule = {
                "rows": sel + " tr",
                "name": [f"td:nth-of-type({c['nm_col'] + 1})", "text"],
                "status": [f"td:nth-of-type({c['st_col'] + 1})", "text"],
            }
            rules = [rule]
        else:
            try:
                rules = scan_classes(s, names)
            except Exception:
                rules = []
        rule = None
        out = None
        for cand in rules:
            try:
                o = build.extract_html(page, cand)
            except Exception:
                continue
            g = [r for r in o if r["name"] and r["status"] in ("open", "closed")]
            ov = sum(1 for r in o if looks_like(r["name"], names))
            if len(g) >= 1 and ov >= 1:
                rule, out = cand, o
                break
        if rule is None or out is None:
            continue
        good = [r for r in out if r["name"] and r["status"] in ("open", "closed")]
        overlap = sum(1 for r in out if looks_like(r["name"], names))
        if len(good) >= 1 and overlap >= 1:
            src = {
                "id": slug, "name": name, "osmIDs": [rid], "url": u, "kind": "html",
                "headers": {"Accept-Language": "de,en;q=0.8"},
                "extract": {"lifts": rule} if lifts else {"pistes": rule},
                "zero_open_ok": True,
                "license": f"{name} — Betreiberbericht (automatisch erkannte Tabelle)",
                "notes": f"Automatisch erkannt aus {u}. {len(good)} Statuszeilen, {overlap} Namensueberdeckung.",
            }
            if not lifts:
                src["allow_no_lifts"] = True
            return {"slug": slug, "id": rid, "name": name, "ok": True, "url": u, "good": len(good),
                    "overlap": overlap, "source": src}
    return {"slug": slug, "id": rid, "name": name, "ok": False, "reason": "no-table"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    socket.setdefaulttimeout(20)
    b = json.load(open(BUNDLE, encoding="utf-8"))
    covered = set()
    for p in (ROOT / "v1").glob("*.json"):
        if p.name in ("index.json", "bundle.json"):
            continue
        covered.update(json.load(open(p))["resort"].get("osmIDs", []))
    slugs = {p.stem for p in (ROOT / "scraper/sources").glob("*.json")}
    targets = []
    for r in b["r"]:
        if r.get("t") != "resort" or r.get("d") or r.get("x"):
            continue
        ln = len(r.get("l") or [])
        if not (1 <= ln <= 9) or r["i"] in covered or not r.get("w"):
            continue
        if str(r.get("n", "")).startswith("Ski features near"):
            continue
        base = re.sub(r"[^a-z0-9]+", "-", str(r["n"]).lower()).strip("-") or r["i"].replace("/", "-")
        slug = base[:48]
        if slug in slugs:
            slug = slug + "-" + r["i"].split("/")[-1][-6:]
        slugs.add(slug)
        targets.append((r["i"], r["n"], slug, [x[0] for x in r.get("l") or []],
                        [x[0] for x in r.get("p") or []], r["w"]))
    if args.limit:
        targets = targets[:args.limit]
    print("ziele:", len(targets), flush=True)
    out = open(SCRATCH / "auto_table_scan_hits.jsonl", "a")
    done = set()
    if (SCRATCH / "auto_table_scan_hits.jsonl").exists():
        for line in open(SCRATCH / "auto_table_scan_hits.jsonl"):
            try:
                done.add(json.loads(line)["slug"])
            except Exception:
                pass
    targets = [t for t in targets if t[2] not in done]
    print("offen:", len(targets), flush=True)
    WRITE_FLAG[0] = args.write
    outpath = SCRATCH / "auto_table_scan_hits.jsonl"
    ok = 0

    def wrapped(t):
        res = work(t)
        record(res, outpath)
        return res["ok"]

    from concurrent.futures import as_completed
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(wrapped, t) for t in targets]
        for fut in as_completed(futures):
            ok += bool(fut.result())
    print("treffer gesamt:", ok, flush=True)


if __name__ == "__main__":
    main()
