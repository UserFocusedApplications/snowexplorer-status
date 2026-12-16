#!/usr/bin/env python3
"""auto_table_scan — Status-Sniffer fuer Betreiberseiten kleiner Gebiete (1-9 Lifte).

Extraktoren:
  * HTML-Tabellen (Statusspalte ueber Text, Icons, alt/title, Klassen)
  * CSS-Klassen-/Icon-Zeilen (is-closed, --open, Farbpunkte, camelCase-Tokens)
  * data-*-Attribute (data-status, data-state, data-isopen ...)
  * Aggregat-Zaehler (x / y) als Plausibilitaetsgate

Discovery: Startseite, gescorte Links (mehrsprachig), sitemap.xml.
Keine Provider-Registry fuer Dritt-Widgets (Entscheidung Jo, 16.12.2026).

Lauf:  .venv/bin/python scraper/auto_table_scan.py --write
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import socket
import sys
import threading
import datetime
import unicodedata
import urllib.parse
import urllib.request
import urllib.error
import gzip
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = Path(__file__).resolve().parents[2] / "SkiExplorer/SkiExplorer/Resources/resorts-bundle.json"
SCRATCH = Path.home() / ".hermes/cache/scratch"
HITS = SCRATCH / "auto_table_scan_v3_hits.jsonl"
sys.path.insert(0, str(ROOT / "scraper"))
import build  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402

# ---------------------------------------------------------------- Wortschatz

OPEN_WORDS = [
    "open", "opened", "geoffnet", "offen", "in betrieb", "in operation", "in funktion",
    "ouvert", "ouverte", "ouverts", "ouvertes",
    "aperto", "aperta", "aperti", "aperte",
    "abierto", "abierta", "abiertos", "abiertas",
    "otvorene", "otvoreno", "otvorena", "otevreno", "otevreny",
    "v provozu", "v prevadzke", "v prevádzke",
    "czynne", "czynny", "czynna", "otwarte", "otwarta", "otwarty",
    "apen", "apent", "oppen", "oppet", "oppna",
    "avoinna", "avoin", "auki", "i drift",
    "deschis", "deschisa",
    "営業中", "営業", "運転中", "運行中", "運行", "滑走可能", "滑走可", "オープン", "開催",
]

CLOSED_WORDS = [
    "closed", "close", "geschlossen", "zu", "nicht in betrieb", "ausser betrieb",
    "ferme", "fermee", "fermes", "fermees",
    "chiuso", "chiusa", "chiusi", "chiuse",
    "cerrado", "cerrada", "cerrados", "cerradas",
    "zatvorene", "zatvoreno", "zatvorena", "uzavreno", "uzavreny",
    "nieczynne", "nieczynny", "zamknieta", "zamkniety", "zamkniete",
    "stengt", "stangt", "stangd", "suljettu", "kiinni",
    "mimo provoz", "mimo prevadzky", "nepremava", "netrava",
    "nein", "non", "nie", "nej", "ei", "ne",
    "gesperrt", "out of service", "not open", "nicht geoffnet", "nicht offen", "kein betrieb",
    "not in operation", "not operating", "ferme temporairement",
    "休業", "営業終了", "クローズ", "運休", "運転休止", "滑走不可", "閉鎖", "中止", "休止", "営業中止",
]

UNKNOWN_WORDS = [
    "in vorbereitung", "vorbereitung", "preparing", "preparation",
    "準備中", "点検中", "調整中",
    "geplant", "planned", "expected", "erwartet", "voraussichtlich", "prévu", "prevu", "previsto",
    "予定", "teilweise", "partial", "partially", "一部", "on hold", "standby",
    "wartung", "maintenance", "in revision", "revision",
]

# Klassen-/Farbtokens
CLASS_OPEN = ("open", "opened", "offen", "geoffnet", "aperto", "aperta", "ouvert", "ouverte",
              "abierto", "abierta", "otvorene", "oppet", "oppen", "apen", "avoin", "green",
              "gruen", "verde", "zielony")
CLASS_CLOSED = ("closed", "close", "geschlossen", "chiuso", "chiusa", "ferme", "fermee", "cerrado",
                "cerrada", "zatvorene", "stangd", "stangt", "stengt", "suljettu", "kiinni",
                "red", "rot", "rosso", "rojo", "czerwony")
# UI-Rauschen, das nie ein Liftstatus ist
UI_BLOCK = ("menu", "toggle", "accordion", "cookie", "cmplz", "modal", "search", "nav", "collapse",
            "expand", "reopen", "preloader", "skeleton", "drawer", "offcanvas", "header", "footer",
            "popup", "dialog", "tabs", "swiper", "carousel", "dropdown", "hamburger", "burger",
            "snowflake", "credit", "filter", "sort")

STRONG_KW = re.compile(
    r"status|offen|geoeffnet|geoffnet|betrieb|snow.?report|schneebericht|pistenbericht|bergbericht|"
    r"trail.?report|condition|/live|aktuell|infos?-live|etat.?des|ouverture|enneigement|"
    r"bollettino|impianti.?aperti|stato.?impianti|prevadzk|provoz|aukiolo|nedfarter|liftar|"
    r"pister.?liftar|lift.?status|wintersportbericht|schnee|snow.?conditions|mountain.?status|"
    r"geoeffnete|offene|liftstatus|pistenstatus|/live-?info|opening|report", re.I)
MEDIUM_KW = re.compile(r"lift|piste|pist|slope|trail|snow|schnee|anlage|heis|hiss|vlek|lanov|remonte|"
                       r"wyciag|stok|trasa|コース|リフト|ゲレンデ|営業|運行|etat|ouverture", re.I)
NEG_KW = re.compile(r"newsletter|agb|impressum|datenschutz|kontakt|contact|preis|ticket|kasse|shop|"
                    r"webcam(?!.*status)|galerie|foto|job|karriere|anfahrt|unterkun|hotel|restaurant|"
                    r"gutschein|veranstaltung|/event|facebook|instagram|youtube|tiktok", re.I)

AGG_RE = re.compile(
    r"(Lifte?|Pisten?|Anlagen|Bahnen|Trails?|Lifts?|Slopes?|Runs?|Heiser|Nedfarter|Rinteet|Rinteitä|"
    r"Vleky|Sjezdovky|Remontées?|Remontees?|Pistes?|コース|リフト)\D{0,20}?(\d{1,3})\s*(?:/|von|of|van|av)\s*(\d{1,3})", re.I)


DATE_RE = re.compile(r"(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{2,4})")
ISO_DATE_RE = re.compile(r"(20\d{2})-(\d{1,2})-(\d{1,2})")
FRESH_WORDS = re.compile(
    r"(?<![a-z])(stand|aktualisiert|letzte aktualisierung|aktualizov\w*|last update|updated|update|"
    r"as of|seit|per)(?![a-z])|最終更新|更新日|現在地|現在", re.I)
FUTURE_SEASON = re.compile(
    r"(saisonstart|saisonbeginn|start der (winter)?saison|opening day|opening date|opening|ouverture|"
    r"reopen|reopens|ab(?=\s*\d{1,2}\.\s?\d{1,2}\.)|営業開始|営業期間|オープン予定|"
    r"open\s+(?:on|from)|starts?\s+(?:on|from)|dès le|à partir du)", re.I)


def _parse_date(d, m, y):
    try:
        y = int(y)
        if y < 100:
            y += 2000
        return datetime.date(y, int(m), int(d))
    except Exception:
        return None


def _first_date(win: str):
    """Erstes Datum im Fenster (TT.MM.JJJJ oder ISO) – nur das unmittelbar folgende zaehlt."""
    cands = []
    dm = DATE_RE.search(win)
    if dm:
        cands.append((dm.start(), _parse_date(dm.group(1), dm.group(2), dm.group(3))))
    im = ISO_DATE_RE.search(win)
    if im:
        cands.append((im.start(), _parse_date(im.group(3), im.group(2), im.group(1))))
    cands = [(pos, dt) for pos, dt in cands if dt]
    if not cands:
        return None
    return min(cands)[1]


def page_freshness(text: str):
    """(stale, future_season): Stand-Datum > 10 Tage alt, Saisonstart liegt in der Zukunft."""
    t = unicodedata.normalize("NFKC", text or "")
    today = datetime.date.today()
    newest = None
    for m in FRESH_WORDS.finditer(t):
        dt = _first_date(t[m.end(): m.end() + 50])
        if dt and dt <= today and (newest is None or dt > newest):
            newest = dt
    stale = bool(newest and (today - newest).days > 10)
    future = False
    for m in FUTURE_SEASON.finditer(t):
        dt = _first_date(t[m.end(): m.end() + 60])
        if dt and dt > today:
            future = True
            break
    return stale, future


LOCK = threading.Lock()
WRITE_FLAG = [False]


# ---------------------------------------------------------------- Hilfsfunktionen

def folded(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = unicodedata.normalize("NFKD", s).casefold()
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def norm(s: str) -> str:
    s = folded(s)
    return "".join(ch for ch in s if ch.isalnum())


def _has(low: str, w: str) -> bool:
    if not w:
        return False
    if len(w) <= 4 and w.isascii():
        return re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", low) is not None
    return w in low


def _vocab(words):
    return [folded(w) for w in words if folded(w)]


_OPEN_F, _CLOSED_F, _UNKNOWN_F = _vocab(OPEN_WORDS), _vocab(CLOSED_WORDS), _vocab(UNKNOWN_WORDS)


def _matched(low: str, words) -> int:
    best = 0
    for w in words:
        if _has(low, w) and len(w) > best:
            best = len(w)
    return best


def classify(value: str) -> str:
    """Text/Signal -> open|closed|unknown. Laengster Treffer gewinnt wie in build.interpret."""
    if not value:
        return "unknown"
    low = folded(value)
    if _matched(low, _UNKNOWN_F):
        return "unknown"
    c, o = _matched(low, _CLOSED_F), _matched(low, _OPEN_F)
    if c and o:
        return "closed" if c > o else ("open" if o > c else "unknown")
    if c:
        return "closed"
    if o:
        return "open"
    return "unknown"


try:
    import soupsieve as _ss

    def css_escape(x: str) -> str:
        return _ss.escape(x)
except Exception:
    def css_escape(x: str) -> str:
        return re.sub(r"([^a-zA-Z0-9_-])", r"\\\1", x)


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


def status_of_class(cls: str) -> str:
    """Statustoken in einer Klasse: open/closed oder Endung -open/-closed, Farbwoerter, camelCase."""
    for tok in (cls or "").split():
        low = tok.lower()
        if any(b in low for b in UI_BLOCK):
            continue
        parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", tok)
        segs = [p.lower() for p in parts] + low.replace("_", "-").split("-")
        for w in CLASS_CLOSED:
            if low == w or low.endswith("-" + w) or low.endswith("--" + w) or w in segs:
                return "closed"
        for w in CLASS_OPEN:
            if low == w or low.endswith("-" + w) or low.endswith("--" + w) or w in segs:
                return "open"
    return "unknown"


def cell_signal(cell) -> str:
    """Alles, was eine Tabellenzelle an Status verraten kann, als ein Text."""
    parts = [cell.get_text(" ", strip=True)]
    for img in cell.find_all("img", limit=3):
        parts.append(img.get("alt", "") or "")
        parts.append(img.get("title", "") or "")
        src = img.get("src", "") or ""
        if src:
            parts.append(src.rsplit("/", 1)[-1])
    for attr in ("title", "aria-label"):
        if cell.get(attr):
            parts.append(cell.get(attr))
    parts.append(" ".join(cell.get("class") or []))
    for el in cell.find_all(["span", "i", "div", "svg", "use"], limit=8):
        parts.append(" ".join(el.get("class") or []))
        for attr in ("title", "aria-label", "alt"):
            if el.get(attr):
                parts.append(el.get(attr))
        if el.name == "use" and el.get("href"):
            parts.append(el.get("href"))
    return " ".join(p for p in parts if p)


# ---------------------------------------------------------------- Tabellen

def scan_table(table, names: set[str]):
    rows = table.find_all("tr")
    if not rows or len(rows) > 400:
        return None
    cells = [[c for c in r.find_all(["td", "th"])] for r in rows]
    ncol = max((len(c) for c in cells), default=0)
    if ncol < 2:
        return None
    sig = [[cell_signal(c) for c in r] for r in cells]
    st_col, st_best = None, 0
    for j in range(ncol):
        hits = sum(1 for r in sig if j < len(r) and classify(r[j]) != "unknown")
        if hits > st_best:
            st_col, st_best = j, hits
    if st_best < 1:
        return None
    nm_col, nm_best = None, 0
    for j in range(ncol):
        if j == st_col:
            continue
        hits = 0
        for c, s in zip(cells, sig):
            if j < len(c):
                if looks_like(c[j].get_text(" ", strip=True), names):
                    hits += 1
        if hits > nm_best:
            nm_col, nm_best = j, hits
    if nm_best < 1:
        return None
    return {"table": table, "st": st_col, "nm": nm_col, "rows": len(rows)}


# ---------------------------------------------------------------- Klassen

def scan_classes(soup, names: set[str]):
    pairs = []
    for el in soup.find_all(["li", "div", "tr", "span", "p", "a", "td", "dl", "dd", "dt"]):
        cls = " ".join(el.get("class") or [])
        if not cls:
            continue
        st = status_of_class(cls)
        if st == "unknown":
            continue
        if el.find_parent(["nav", "header", "footer", "button"]) is not None:
            continue
        row = el
        for _ in range(4):
            txt = row.get_text(" ", strip=True)
            if txt and len(txt) <= 180 and looks_like(txt, names):
                low = txt.casefold()
                if low in ("open menu", "close menu", "open search", "close search", "menu", "menu oeffnen",
                           "menu schliessen", "zum inhalt springen", "skip to content"):
                    break
                # Widerspruch Klasse <-> Text: der Text gewinnt (class="open bad" + "closed" kommt vor)
                ts = classify(txt)
                if ts != "unknown" and ts != st:
                    break
                pairs.append((row, el, st))
                break
            if row.parent is None:
                break
            row = row.parent
    if not pairs:
        return []
    byrow = {}
    for row, el, st in pairs:
        key = id(row)
        if key not in byrow:
            byrow[key] = (row, el, st)
    vals = list(byrow.values())
    rows = [r for r, _, _ in vals]
    sts = [e for _, e, _ in vals]
    tags = collections.Counter(e.name for e in sts).most_common(1)[0][0]
    common = set.intersection(*[set(e.get("class") or []) for e in sts]) if sts else set()
    common = {c for c in common if status_of_class(c) == "unknown" and not any(b in c.lower() for b in UI_BLOCK)}
    if common:
        st_sel = tags + "." + ".".join(css_escape(c) for c in sorted(common)[:2])
    else:
        st_sel = tags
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
            if status_of_class(t) != "unknown":
                toks.append(t.lower())
    for best, _ in collections.Counter(toks).most_common(4):
        word = next((w for w in CLASS_CLOSED + CLASS_OPEN if best.endswith(w) and best != w), "")
        if word and len(best) - len(word) >= 4:
            add(f"{rows[0].name}[class*='{css_escape(best[:-len(word)])}']")
        else:
            add(f"{rows[0].name}." + css_escape(best))
    rc = [c for c in (rows[0].get("class") or []) if not any(b in c.lower() for b in UI_BLOCK)]
    if rc:
        add(rows[0].name + "." + ".".join(css_escape(c) for c in sorted(rc)[:3]))
    parent = rows[0].parent
    if parent is not None:
        add(css_path(parent) + " > " + rows[0].name)
    return rules


# ---------------------------------------------------------------- data-Attribute

DATA_ATTRS = ("data-status", "data-state", "data-isopen", "data-is-open", "data-open", "data-closed",
              "data-condition", "data-operational")


def scan_data_attrs(soup, names: set[str]):
    found = collections.defaultdict(list)
    for el in soup.find_all(True):
        for attr in DATA_ATTRS:
            v = el.get(attr)
            if v is None:
                continue
            if isinstance(v, list):
                v = " ".join(v)
            if classify(v) == "unknown":
                continue
            node = el
            name_txt = ""
            for _ in range(3):
                t = node.get_text(" ", strip=True)
                if t and len(t) <= 180:
                    name_txt = t
                    break
                node = node.parent
                if node is None:
                    break
            if name_txt and looks_like(name_txt, names):
                found[(attr, el.name)].append(el)
    rules = []
    for (attr, tag), els in found.items():
        base = {"rows": f"{tag}[{attr}]", "name": ["", "text"], "status": ["", "@" + attr],
                "open": list(CLASS_OPEN), "closed": list(CLASS_CLOSED), "unknown": ["unknown"]}
        rules.append(base)
        if all(not e.get_text(" ", strip=True) for e in els):
            alt = dict(base)
            alt["name"] = ["", "@title"]
            rules.append(alt)
    return rules


# ---------------------------------------------------------------- Aggregat-Gate

def aggregate_hint(text: str):
    m = AGG_RE.search(text)
    if not m:
        return None
    try:
        return int(m.group(2)), int(m.group(3))
    except (ValueError, IndexError):
        return None


# ---------------------------------------------------------------- Kandidaten-Seite pruefen

def validate(page: str, rule: dict, names: set[str]):
    try:
        out = build.extract_html(page, rule)
    except Exception:
        return None
    good = [r for r in out if r["name"] and r["status"] in ("open", "closed")]
    ov = sum(1 for r in out if looks_like(r["name"], names))
    ov_good = sum(1 for r in good if looks_like(r["name"], names))
    if len(good) >= 1 and ov_good >= 1:
        return out, good, ov
    return None


def try_page(page: str, url: str, names: set[str]):
    """Ein HTML-Dokument durch alle Extraktoren schicken. Liefert (rule, good, ov) oder None."""
    try:
        soup = BeautifulSoup(page, "html.parser")
        page_text = soup.get_text(" ", strip=True)
    except Exception:
        return None
    agg = aggregate_hint(page_text)
    try:
        stale, future_season = page_freshness(page_text)
    except Exception:
        stale, future_season = False, False

    def accept(rule):
        res = validate(page, rule, names)
        if not res:
            return None
        out, good, ov = res
        opens = sum(1 for r in good if r["status"] == "open")
        if agg and agg[1] > 0:
            if agg[0] == 0 and opens > 0:
                return None
            if agg[0] > 0 and opens == 0 and len(good) >= 3:
                return None
        # Frische-/Saison-Gate: alter Stand oder Saisonstart in der Zukunft darf nie "offen" behaupten
        if opens > 0 and (stale or future_season):
            return None
        return rule, good, ov

    cands = []
    for t in soup.find_all("table"):
        c = scan_table(t, names)
        if c:
            cands.append(c)
    if cands:
        c = max(cands, key=lambda x: x["rows"])
        rule = {
            "rows": css_path(c["table"]) + " tr",
            "name": [f"td:nth-of-type({c['nm'] + 1})", "text"],
            "status": [f"td:nth-of-type({c['st'] + 1})", "html"],
            "open": OPEN_WORDS, "closed": CLOSED_WORDS, "unknown": UNKNOWN_WORDS,
        }
        hit = accept(rule)
        if hit:
            return hit

    for rule in scan_classes(soup, names):
        hit = accept(rule)
        if hit:
            return hit

    for rule in scan_data_attrs(soup, names):
        hit = accept(rule)
        if hit:
            return hit
    return None


# ---------------------------------------------------------------- Netz

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(u: str, timeout: int = 12):
    """Abruf mit Host-Bindung: Weiterleitungen nur auf denselben Host (ohne www.) folgen."""
    try:
        host = urllib.parse.urlparse(u).hostname or ""
    except Exception:
        return None
    opener = urllib.request.build_opener(_NoRedirect)
    cur = u
    try:
        for _ in range(4):
            req = urllib.request.Request(cur, headers={"User-Agent": build.USER_AGENT, "Accept-Language": "de,en;q=0.8"})
            try:
                with opener.open(req, timeout=timeout) as r:
                    payload = r.read(3_000_000)
                    if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
                        payload = gzip.decompress(payload)
                    return build.decode_payload(payload, r.headers.get_content_charset())
            except urllib.error.HTTPError as e:
                loc = e.headers.get("Location") if e.headers else None
                if e.code in (301, 302, 303, 307, 308) and loc:
                    nxt = urllib.parse.urljoin(cur, loc)
                    if not same_host(nxt, host):
                        return None
                    cur = nxt
                    continue
                return None
    except Exception:
        return None
    return None


def discover(html: str, url: str):
    """Links scoren, iframes und sitemap-Kandidaten sammeln."""
    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:
        return [], []
    host = urllib.parse.urlparse(url).netloc
    scored = {}
    for a in soup.find_all("a", href=True)[:600]:
        href = a["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        u = urllib.parse.urldefrag(urllib.parse.urljoin(url, href))[0]
        if urllib.parse.urlparse(u).netloc != host:
            continue
        anchor = a.get_text(" ", strip=True)[:120]
        if u in scored:
            continue
        sc = 6 if STRONG_KW.search(href + " " + anchor) else 0
        sc += 2 if MEDIUM_KW.search(href + " " + anchor) else 0
        if NEG_KW.search(href + " " + anchor):
            sc -= 5
        if sc > 0:
            scored[u] = sc
    links = [u for u, _ in sorted(scored.items(), key=lambda kv: -kv[1])][:6]

    # hreflang-Sprachvarianten: die EN-Fassung hat oft klarere Worte als die Landessprache
    for l in soup.find_all("link", attrs={"rel": "alternate"})[:8]:
        hl = (l.get("hreflang") or "").lower().split("-")[0]
        href = (l.get("href") or "").strip()
        if href and hl in ("en", "de", "fr", "it"):
            u = urllib.parse.urljoin(url, href)
            if same_host(u, host) and u not in links and u != url:
                links.append(u)

    # WordPress-REST-Suche: findet Statusseiten, die nicht im Menue stehen
    if "wp-json" in html or "/wp-content/" in html:
        p = urllib.parse.urlparse(url)
        origin = f"{p.scheme}://{p.netloc}"
        for term in ("status", "schnee", "snow", "piste"):
            data = fetch(f"{origin}/wp-json/wp/v2/search?search={term}&per_page=6", timeout=8)
            if not data or not data.lstrip().startswith("["):
                continue
            try:
                arr = json.loads(data)
            except Exception:
                continue
            for item in arr[:6]:
                if not isinstance(item, dict):
                    continue
                u = item.get("url") or ""
                if u and same_host(u, host) and u not in links and STRONG_KW.search(u + " " + (item.get("title") or "")):
                    links.append(u)
            if len(links) > 10:
                break
    links = links[:10]

    iframes = []

    sitemap_urls = []
    sm = None
    robots = fetch(urllib.parse.urljoin(url, "/robots.txt"), timeout=8)
    if robots:
        m = re.search(r"(?im)^sitemap:\s*(\S+)", robots)
        if m and same_host(m.group(1), host):
            sm = m.group(1)
    if not sm:
        sm = urllib.parse.urljoin(url, "/sitemap.xml")
    xml = fetch(sm, timeout=10)
    if not xml or ("<urlset" not in xml.lower() and "<sitemapindex" not in xml.lower()):
        xml = fetch(urllib.parse.urljoin(url, "/sitemap_index.xml"), timeout=10)
    if xml and ("<urlset" in xml.lower() or "<sitemapindex" in xml.lower()):
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml, re.I)
        if "<sitemapindex" in xml.lower():
            for child in locs[:2]:
                if not same_host(child, host):
                    continue
                cx = fetch(child, timeout=10)
                if cx:
                    locs += re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", cx, re.I)
        sitemap_urls = [l for l in locs if same_host(l, host) and STRONG_KW.search(l)][:3]
    return links, sitemap_urls


PORTAL_HOSTS = ("facebook.", "instagram.", "google.", "goo.gl", "youtube.", "youtu.be", "tiktok.", "twitter.",
                "x.com", "tripadvisor.", "wikipedia.", "booking.com", "bergfex.", "skiresort.", "snow-forecast.",
                "outdooractive.", "komoot.", "maps.apple.", "whatsapp.", "linktr.ee", "pinterest.")


def same_host(u: str, host: str) -> bool:
    """Nur http(s), gleicher Host (ohne www.), ohne Benutzerinfo."""
    try:
        p = urllib.parse.urlparse(u)
    except Exception:
        return False
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        return False
    want = host.lower().removeprefix("www.")
    return p.hostname.lower().removeprefix("www.") == want


def is_portal(u: str) -> bool:
    try:
        h = (urllib.parse.urlparse(u).hostname or "").lower()
    except Exception:
        return True
    return any(b in h for b in PORTAL_HOSTS)


# ---------------------------------------------------------------- Arbeitstier

def work(target):
    rid, name, slug, lifts, pistes, site = target
    # Pisten duerfen keine Liftquelle qualifizieren: erst Lifte, nur ohne Lifte die Pisten
    pool = lifts if lifts else pistes
    names = {norm(x) for x in pool if x and len(norm(x)) >= 4}
    names |= {"RAW:" + x.strip().casefold() for x in pool if x and len(norm(x)) < 4}
    if not names:
        return {"slug": slug, "id": rid, "name": name, "ok": False, "reason": "no-names"}
    if is_portal(site) or not same_host(site, urllib.parse.urlparse(site).netloc or ""):
        return {"slug": slug, "id": rid, "name": name, "ok": False, "reason": "portal"}

    html = fetch(site, timeout=15)
    if not html:
        return {"slug": slug, "id": rid, "name": name, "ok": False, "reason": "fetch"}

    try:
        links, sitemap_urls = discover(html, site)
    except Exception:
        links, sitemap_urls = [], []

    queue = [(site, html)] + [(u, None) for u in links + sitemap_urls]
    for u, page in queue:
        if page is None:
            page = fetch(u, timeout=12)
            if not page:
                continue
        try:
            hit = try_page(page, u, names)
        except Exception:
            hit = None
        if not hit:
            continue
        rule, good, ov = hit
        src = {
            "id": slug, "name": name, "osmIDs": [rid], "url": u, "kind": "html",
            "headers": {"Accept-Language": "de,en;q=0.8"},
            "extract": {"lifts": rule} if lifts else {"pistes": rule},
            "zero_open_ok": True,
            "license": f"{name} — Betreiberbericht (automatisch erkannt)",
            "notes": f"Automatisch erkannt aus {u}. {len(good)} Statuszeilen, {ov} Namensueberdeckung.",
        }
        if not lifts:
            src["allow_no_lifts"] = True
        return {"slug": slug, "id": rid, "name": name, "ok": True, "url": u, "good": len(good),
                "overlap": ov, "source": src}
    return {"slug": slug, "id": rid, "name": name, "ok": False, "reason": "no-source"}


def record(res, write: bool):
    with LOCK:
        with open(HITS, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({k: v for k, v in res.items() if k != "source"}, ensure_ascii=False) + "\n")
        if res.get("ok"):
            print("OK", res["slug"], res.get("good"), res.get("overlap"), res.get("url", "")[:90], flush=True)
            if write and WRITE_FLAG[0]:
                path = ROOT / "scraper/sources" / f"{res['slug']}.json"
                if path.exists():
                    print("SKIP existiert:", res["slug"], flush=True)
                    return
                path.write_text(json.dumps(res["source"], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    socket.setdefaulttimeout(20)
    WRITE_FLAG[0] = args.write
    SCRATCH.mkdir(parents=True, exist_ok=True)

    b = json.load(open(BUNDLE, encoding="utf-8"))
    covered = set()
    for p in (ROOT / "v1").glob("*.json"):
        if p.name in ("index.json", "bundle.json"):
            continue
        covered.update(json.load(open(p))["resort"].get("osmIDs", []))
    slugs = {p.stem for p in (ROOT / "scraper/sources").glob("*.json")}
    # osmIDs vorhandener Quellen zaehlen als gedeckt — sonst legt ein Neustart Doppelquellen an
    for p in (ROOT / "scraper/sources").glob("*.json"):
        try:
            for oid in json.load(open(p, encoding="utf-8")).get("osmIDs") or []:
                covered.add(oid)
        except Exception:
            pass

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
        suffix = r["i"].split("/")[-1][-6:]
        n = 0
        while slug in slugs:
            n += 1
            slug = f"{base[:48]}-{suffix}" if n == 1 else f"{base[:44]}-{suffix}-{n}"
        slugs.add(slug)
        targets.append((r["i"], r["n"], slug, [x[0] for x in r.get("l") or []],
                        [x[0] for x in r.get("p") or []], r["w"]))
    done = set()
    if HITS.exists():
        for line in open(HITS, encoding="utf-8"):
            try:
                d = json.loads(line)
                # Probelaeufe und Fehlzeilen sperren nicht: nur echte, vorhandene Quellen zaehlen
                if d.get("ok") and (ROOT / "scraper/sources" / f"{d['slug']}.json").exists():
                    done.add(d["slug"])
            except Exception:
                pass
    targets = [t for t in targets if t[2] not in done]
    if args.limit:
        targets = targets[:args.limit]
    print("offen:", len(targets), flush=True)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = [pool.submit(work, t) for t in targets]
        for fut in as_completed(futs):
            res = fut.result()
            record(res, args.write)


if __name__ == "__main__":
    main()
