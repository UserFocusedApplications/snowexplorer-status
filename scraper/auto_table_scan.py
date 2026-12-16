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
    if len(n) < 4:
        return False
    for x in names:
        if n == x or (len(x) >= 4 and (x in n or n in x)):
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


def work(target):
    rid, name, slug, lifts, pistes, site = target
    names = {norm(x) for x in lifts + pistes if x and len(norm(x)) >= 4}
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
        if not cands:
            continue
        c = max(cands, key=lambda x: x["rows"])
        sel = css_path(c["table"])
        rule = {
            "rows": sel + " tr",
            "name": [f"td:nth-of-type({c['nm_col'] + 1})", "text"],
            "status": [f"td:nth-of-type({c['st_col'] + 1})", "text"],
        }
        try:
            out = build.extract_html(page, rule)
        except Exception:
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
