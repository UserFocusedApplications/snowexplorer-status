#!/usr/bin/env python3
"""Read lift and piste status from resorts' own pages, driven by declarative rules.

Every resort is a JSON file under `sources/`: where to fetch, how to find the rows, and which
words mean open and closed. The engine knows nothing about any individual resort — adding one is
a new file, not a new parser, which is what keeps 30 of them maintainable.

The output is the same document the app already reads from its bundle, so a resort only has to be
switched from the bundled file to the published one.

    python3 build.py                    # every source into ../v1
    python3 build.py --only jay-peak    # one source, printed to the terminal
    python3 build.py --check            # fetch and report, write nothing
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
import gzip
import http.client
import zlib
import threading
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from bs4 import BeautifulSoup
    import soupsieve
except ImportError:  # the workflow installs it; a bare checkout still runs the JSON sources
    BeautifulSoup = None
    soupsieve = None

ROOT = Path(__file__).resolve().parent
SOURCES = ROOT / "sources"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Safari/605.1.15"
)
STALE_AFTER_DAYS = 7
# A report claiming "everything closed" for a resort that had open lifts yesterday is more likely
# a broken extraction than a real closing. The engine keeps the previous file in that case.
MIN_PLAUSIBLE_OPEN_RATIO = 0.0

STATUS_WORDS = {
    "open": "open",
    "opened": "open",
    "geöffnet": "open",
    "offen": "open",
    "yes": "open",
    "1": "open",
    "true": "open",
    "closed": "closed",
    "close": "closed",
    "geschlossen": "closed",
    "zu": "closed",
    "no": "closed",
    "0": "closed",
    "false": "closed",
    "preparation": "unknown",
    "preparing": "unknown",
    "in preparation": "unknown",
    "unknown": "unknown",
    "n/a": "unknown",
    "-": "unknown",
    "in betrieb": "open", "in operation": "open", "開業": "open",
    "営業中": "open", "営業": "open", "運行中": "open", "運行": "open", "滑走可": "open", "滑走可能": "open",
    "オープン": "open", "運転中": "open",
    "運休": "closed", "休業": "closed", "休業中": "closed", "クローズ": "closed", "営業終了": "closed",
    "滑走不可": "closed", "閉鎖": "closed", "運転休止": "closed", "営業中止": "closed",
    "準備中": "unknown", "調整中": "unknown", "点検中": "unknown", "予定": "unknown",
    # weitere Sprachen, ganze Zelle (folded vergleicht akzentfrei)
    "ouvert": "open", "ouverte": "open", "ouverts": "open", "ouvertes": "open",
    "aperto": "open", "aperta": "open", "aperti": "open", "aperte": "open",
    "abierto": "open", "abierta": "open", "abiertos": "open", "abiertas": "open",
    "otvorene": "open", "otvoreno": "open", "otvorena": "open", "otevreno": "open", "otevreny": "open",
    "czynne": "open", "czynny": "open", "czynna": "open",
    "apen": "open", "apent": "open", "oppen": "open", "oppet": "open", "oppna": "open",
    "avoinna": "open", "avoin": "open", "v provozu": "open", "v prevadzke": "open", "i drift": "open",
    "ferme": "closed", "fermee": "closed", "fermes": "closed", "fermees": "closed",
    "chiuso": "closed", "chiusa": "closed", "chiusi": "closed", "chiuse": "closed",
    "cerrado": "closed", "cerrada": "closed", "cerrados": "closed", "cerradas": "closed",
    "zatvorene": "closed", "zatvoreno": "closed", "zatvorena": "closed", "uzavreno": "closed", "uzavreny": "closed",
    "nieczynne": "closed", "nieczynny": "closed", "zamknieta": "closed", "zamkniety": "closed",
    "stengt": "closed", "stangt": "closed", "stangd": "closed", "suljettu": "closed", "kiinni": "closed",
    "mimo provoz": "closed", "nepremava": "closed", "netrava": "closed",
    "ja": "open", "oui": "open", "si": "open", "ano": "open", "tak": "open",
    "nein": "closed", "non": "closed", "nie": "closed", "nej": "closed", "ei": "closed",
    # Symbole
    "○": "open", "◯": "open", "◎": "open", "✓": "open", "✔": "open", "🟢": "open", "✅": "open",
    "×": "closed", "✕": "closed", "✗": "closed", "✖": "closed", "❌": "closed", "⛔": "closed", "🔴": "closed",
}


def fetch(
    url: str,
    headers: dict | None = None,
    timeout: int = 30,
    method: str = "GET",
    body=None,
    insecure: bool = False,
) -> str:
    """Fetch one URL.

    A few operators only answer a POST with a JSON body (Serre-Chevalier's Websenso widget); the
    method and body come from the rule so the source file says what it sends.

    A handful of small operator sites serve an incomplete TLS chain; insecure=True turns certificate
    verification off for that one source (source field "insecure_tls") instead of dropping the board.
    """
    data = None
    merged = {"User-Agent": USER_AGENT, "Accept-Language": "en,de;q=0.8", **(headers or {})}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        merged.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(
        url,
        headers=merged,
        data=data,
        method=method,
    )
    # The GitHub runner times out on two or three Italian sites almost every run while the same
    # pages answer in two seconds from here — a transient stall, not a block. One retry turns a
    # missed report into a loaded one; a permanent 403 still fails after it.
    last = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=ssl._create_unverified_context() if insecure else None) as response:
                charset = response.headers.get_content_charset()
                payload = response.read()
                # One API sends gzip even to a client that never asked for it, and the JSON parse
                # then fails on binary noise. Cheap to handle here instead of per source.
                if (response.headers.get("Content-Encoding") or "").lower() == "gzip":
                    payload = gzip.decompress(payload)
                return decode_payload(payload, charset)
        except (TimeoutError, urllib.error.URLError) as error:
            last = error
        except (ConnectionError, http.client.HTTPException, ssl.SSLError,
                gzip.BadGzipFile, EOFError, zlib.error) as error:
            # urlopen/read can fail outside URLError, e.g. RemoteDisconnected.
            # Normalize at the transport boundary so nested sources also recover.
            last = urllib.error.URLError(error)
        if attempt == 0:
            time.sleep(3)
    raise last


def decode_payload(payload: bytes, charset: str | None = None) -> str:
    """Decode a response body when the server sends no charset.

    Many older club sites answer without a Content-Type charset and write ISO-8859-1 or
    windows-1252 in a <meta> tag only; urllib's get_content_charset() is then None and a
    blind utf-8 decode turns "Übungsgelände" into "�bungsgelände", which survives every
    structural check and ships a mangled name. Try utf-8 strictly first, then the charset
    announced in the document's head, then windows-1252 (the superset of ISO-8859-1).
    """
    if charset:
        try:
            return payload.decode(charset)
        except (LookupError, UnicodeDecodeError):
            pass  # falsches/kaputtes Charset deklariert -> Fallback-Kette unten
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError:
        pass
    head = payload[:4096].decode("ascii", "ignore")
    match = re.search(r"""charset\s*=\s*["']?\s*([A-Za-z0-9_-]+)""", head, re.I)
    candidates = [match.group(1)] if match else []
    for candidate in candidates + ["windows-1252", "latin-1"]:
        try:
            return payload.decode(candidate)
        except (UnicodeDecodeError, LookupError):
            continue
    return payload.decode("utf-8", errors="replace")


def folded(text: str) -> str:
    # NFKC first so fullwidth forms (２０２６, －) collapse; NFKD then drops accents for comparison.
    text = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text or "")).casefold()
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def interpret(
    value: str,
    open_words: list[str],
    closed_words: list[str],
    unknown_words: list[str] | None = None,
) -> str:
    """Map whatever the page says onto open/closed/unknown.

    The resort's own words win; the general vocabulary is only a fallback, so a page writing
    "Betrieb" for open does not have to teach the engine German.

    `unknown_words` exists because "in Vorbereitung", "Prévision" and "準備中" are neither open nor
    closed — a planned opening is not an open lift — and a source must be able to say so explicitly
    instead of leaving it to the fallback.
    """
    text = folded(value)
    if not text:
        return "unknown"

    def matched(words):
        # Laengster Treffer gewinnt: "nicht in betrieb" (closed) schlaegt "in betrieb" (open),
        # "nieczynne" schlaegt "czynne", "営業終了" schlaegt "営業". Kurze ASCII-Woerter nur als
        # ganze Tokens ("zu" darf nicht in "geoeffnet" treffen).
        best = 0
        for word in words or []:
            w = folded(word)
            if not w:
                continue
            if len(w) <= 4 and w.isascii():
                ok = re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", text) is not None
            else:
                ok = w in text
            if ok and len(w) > best:
                best = len(w)
        return best

    if matched(unknown_words):
        return "unknown"
    closed_hit = matched(closed_words)
    open_hit = matched(open_words)
    if closed_hit and open_hit:
        if closed_hit > open_hit:
            return "closed"
        if open_hit > closed_hit:
            return "open"
        return "unknown"
    if closed_hit:
        return "closed"
    if open_hit:
        return "open"
    # The fallback compares whole values. A substring match here read "thy_openingIcon-pending" as
    # open because "opening" contains "open".
    for word, status in STATUS_WORDS.items():
        if folded(word) == text:
            return status
    return "unknown"


def pick(node, spec) -> str:
    """Resolve one field spec: a selector, a list of selectors, or an attribute read."""
    if node is None:
        return ""
    if spec is None:
        return node.get_text(" ", strip=True)
    if isinstance(spec, str):
        found = node.select_one(spec)
        return found.get_text(" ", strip=True) if found else ""
    if isinstance(spec, list):
        if not spec:
            return ""
        # ["td:nth-child(2)", "text"] — the second element names the part to read.
        selector, *rest = spec
        found = node.select_one(selector) if selector else node
        if found is None:
            return ""
        mode = rest[0] if rest else "text"
        # A third element turns the read into a regex extraction. Lumiplan boards carry the lift
        # type and the piste colour only in the icon filename (image/type/CHAIRLIFT.svg,
        # image/type/DOWNHILL_SKIING_RED.svg), so the value has to be cut out of an attribute.
        extract = rest[1] if len(rest) > 1 else None
        if mode == "html":
            value = str(found)
        elif mode == "text":
            value = found.get_text(" ", strip=True)
        elif mode.startswith("@"):
            value = found.get(mode[1:], "")
            # BeautifulSoup hands back `class` as a list; the rule compares words, so join it.
            if isinstance(value, list):
                value = " ".join(value)
            value = value or ""
        else:
            value = found.get_text(" ", strip=True)
        if extract:
            match = re.search(extract, value)
            if not match:
                return ""
            # group(1) blows up when the pattern has no group, so fall back to the whole match.
            # A defined-but-not-participating optional group gives None -> treat as empty.
            if match.re.groups:
                return (match.group(1) or "").strip()
            return match.group(0).strip()
        return value
    return ""


def in_section(node, spec) -> bool:
    """Tell whether a row belongs to the block its heading announces.

    Tignes and Les Gets put lifts and pistes in one container and separate them only by a heading
    ("remontées mécaniques" / "pistes"). CSS cannot express "rows after this heading", so the row
    looks back for the nearest matching heading and is kept when it carries the expected word.
    """
    if not spec:
        return True

    if spec.get("within") and not spec.get("selector"):
        # The heading is inside the block container itself (Les Gets prints it as the first line of
        # each card), so the container's own text decides.
        try:
            box = next((p for p in node.parents if soupsieve.match(spec["within"], p)), None)
        except Exception:
            box = None
        if box is None:
            return False
        return folded(spec.get("contains", "")) in folded(box.get_text(" ", strip=True))

    anchor = None
    if spec.get("within"):
        # The heading is the sibling of the block container, not of the row: climb to the container
        # first (Tignes' div.datas__details, Les Gets' piste-wrapper). BeautifulSoup's find_parent
        # treats its argument as a tag name, not as CSS, so the climb is done by hand.
        try:
            container = next((p for p in node.parents if soupsieve.match(spec["within"], p)), None)
        except Exception:
            container = None
        if container is not None:
            for sibling in container.previous_siblings:
                if getattr(sibling, "name", None) and soupsieve.match(spec["selector"], sibling):
                    anchor = sibling
                    break
    if anchor is None and spec.get("selector"):
        for sibling in node.previous_elements:
            if getattr(sibling, "name", None) and soupsieve.match(spec["selector"], sibling):
                anchor = sibling
                break
    if anchor is None:
        return False
    text = folded(anchor.get_text(" ", strip=True))
    if "contains" in spec:
        return folded(spec["contains"]) in text
    if "equals" in spec:
        return text == folded(spec["equals"])
    return True


def decode_escaped_html(page: str) -> str:
    """Turn a page that ships its list as an escaped HTML string inside a script into markup.

    Matterhorn Paradise renders the lift table as markup but the slope table only as
    `\\u003Cli class=\\u0022facilities-pist-item...` inside the page's JavaScript. Unescaping the
    sequences first turns those rows into ordinary elements that the same rule can read.
    """
    page = re.sub(r"\\u([0-9a-fA-F]{4})", lambda match: chr(int(match.group(1), 16)), page)
    return page.replace("\\/", "/")


def from_ancestor(node, spec):
    """Read a value off the nearest ancestor that matches a selector.

    Some boards state the status only in a container: Abetone puts it in the tab heading
    (div.jwts_tabbertab[title="Aperti"] / [title="Chiusi"]) and the rows underneath carry no
    status cell at all. That forced a 44-part source with one fetch per tab; one ancestor rule
    reads the same two pages in four parts. Gunstock has the same shape for piste difficulty,
    where the section heading names it and the row never does.
    """
    if not spec:
        return ""
    selector = spec.get("selector")
    attribute = spec.get("attr", "title")
    if not selector:
        return ""
    # bs4 4.15 has no Tag.matches; soupsieve.match is the engine .select() runs on.
    import soupsieve

    for parent in node.parents:
        try:
            if soupsieve.match(selector, parent):
                return parent.get(attribute, "") or ""
        except Exception:
            continue
    return ""


def extract_html(html: str, rule: dict) -> list[dict]:
    if BeautifulSoup is None:
        raise RuntimeError("beautifulsoup4 is not installed")
    soup = BeautifulSoup(html, "lxml" if "lxml" in sys.modules else "html.parser")
    scope = soup.select(rule["rows"]) if rule.get("rows") else [soup]
    rows = []
    for node in scope:
        name = pick(node, rule.get("name"))
        if not name and rule.get("name_attr"):
            name = node.get(rule["name_attr"], "")
        if not name:
            continue
        if rule.get("skip") and re.search(rule["skip"], name, re.I):
            continue
        if not in_section(node, rule.get("context")):
            continue
        # pick(node, None) falls back to the whole node text, so a rule without a status
        # selector would read the name as its status.
        raw_status = pick(node, rule["status"]) if rule.get("status") else ""
        if rule.get("status_attr"):
            value = node.get(rule["status_attr"], "")
            # bs4 returns a list for class and any multi-valued attribute. Handing that to
            # interpret() crashed with AttributeValueList — two agents hit it and worked around
            # it with ["", "@class"] instead. Join it here so both spellings behave the same.
            if isinstance(value, list):
                value = " ".join(str(part) for part in value)
            raw_status = value or raw_status
        if rule.get("status_from_ancestor"):
            raw_status = from_ancestor(node, rule["status_from_ancestor"]) or raw_status
        kind = None
        if rule.get("kind"):
            kind = pick(node, rule["kind"]) or None
        if not kind and rule.get("kind_from_ancestor"):
            kind = from_ancestor(node, rule["kind_from_ancestor"]) or None
        rows.append(
            {
                "name": re.sub(r"\s+", " ", name).strip(),
                "rawStatus": raw_status,
                "status": interpret(raw_status, rule.get("open") or [], rule.get("closed") or [], rule.get("unknown")),
                "kind": kind,
                **({"plannedOpen": True} if raw_status in (rule.get("plannedOpen") or []) else {}),
            }
        )
    return rows


def split_path(path: str) -> list[str]:
    """Split a dotted path, keeping a trailing [*] as its own segment.

    A plain split leaves "MountainAreas[*]" glued together, which no lookup ever matches.
    """
    return [part for part in str(path or "").replace("[*]", ".[*].").split(".") if part]


def dig_one(node, path: str):
    """Follow a dotted path to a single value, returning None the moment it leaves the document."""
    for part in split_path(path):
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            return None
    return node


def dig_many(node, parts: list[str]) -> list:
    """Follow a path that may flatten, collecting every value the rest of the path reaches.

    `[*]` means "for each item here, apply the rest and concatenate". That is what a feed split into
    per-area arrays needs: `Resorts.0.MountainAreas[*].Lifts` reaches a list per mountain area, and
    without the wildcard the engine could only read one of them.
    """
    if not parts:
        return list(node) if isinstance(node, list) else [node]
    head, rest = parts[0], parts[1:]
    if head == "[*]":
        items = list(node.values()) if isinstance(node, dict) else (node if isinstance(node, list) else [])
        collected: list = []
        for item in items:
            collected.extend(dig_many(item, rest))
        return collected
    if isinstance(node, dict):
        if head not in node:
            return []
        return dig_many(node[head], rest)
    if isinstance(node, list) and head.isdigit() and int(head) < len(node):
        return dig_many(node[int(head)], rest)
    return []


def extract_json(payload, rule: dict) -> list[dict]:
    parts = split_path(rule.get("root"))
    found = dig_many(payload, parts)
    node = found[0] if len(found) == 1 and isinstance(found[0], list) else found
    if not isinstance(node, list):
        return []
    rows = []
    for item in node:
        if not isinstance(item, dict):
            continue
        name = dig_one(item, rule.get("name", "name"))
        name = "" if name is None else str(name).strip()
        if not name:
            continue
        skip = rule.get("skip")
        if skip and re.search(skip, name, re.I):
            continue
        # Some feeds mark a non-piste with a field instead of the name — Blue Mountain tags its
        # snowshoe and cross-country routes with Touring/Nordic = Yes, Sunday River keeps uphill
        # routes in the same array. A whitelist on another field would lose rows whenever the
        # operator adds a difficulty word; dropping by the marker is exact.
        drop = rule.get("skip_filter")
        if drop and any(dig_one(item, field) in values for field, values in drop.items()):
            continue
        keep = rule.get("filter")
        # Every named field has to match; one field's value list is an OR. An OR across fields
        # could not say "type is lift AND season is winter", which a feed repeating each lift
        # per season needs.
        if keep and not all(
            dig_one(item, field) in values for field, values in keep.items()
        ):
            continue
        raw = dig_one(item, rule.get("status", "status"))
        if isinstance(raw, bool):
            raw = "1" if raw else "0"
        raw_s = "" if raw is None else str(raw)
        rows.append(
            {
                "name": name,
                "rawStatus": raw_s,
                "status": interpret(
                    raw_s,
                    rule.get("open") or [],
                    rule.get("closed") or [],
                    rule.get("unknown"),
                ),
                "kind": (str(dig_one(item, rule["kind"])) if rule.get("kind") else None),
                "region": (dig_one(item, rule["region"]) if rule.get("region") else None),
                **({"plannedOpen": True} if raw_s in (rule.get("plannedOpen") or []) else {}),
            }
        )
    return rows


def extract_text(text: str, rule: dict) -> list[dict]:
    flags = re.MULTILINE if "m" in (rule.get("flags") or "") else 0
    if "s" in (rule.get("flags") or ""):
        flags |= re.DOTALL
    rows = []
    for match in re.finditer(rule["pattern"], text, flags):
        group = match.groupdict()
        name = (group.get("name") or "").strip()
        if not name:
            continue
        raw = group.get("status") or ""
        rows.append(
            {
                "name": name,
                "rawStatus": raw,
                "status": interpret(raw, rule.get("open") or [], rule.get("closed") or [], rule.get("unknown")),
                "kind": group.get("kind"),
                **({"plannedOpen": True} if raw in (rule.get("plannedOpen") or []) else {}),
            }
        )
    return rows


def extract_join(source: dict) -> list[dict]:
    """Merge two documents over a shared id.

    Espace Diamant's map API splits a lift into two answers: staticPoiData carries the name and the
    type, dynamicPoiData carries the opening status. Neither alone is a status report, and the two
    lists are not in the same order, so they are joined on the id rather than zipped by position.
    """
    spec = source.get("join") or {}
    headers = source.get("headers")

    def by_id(part: dict) -> dict:
        if not part.get("url"):
            return {}
        payload = json.loads(fetch(part["url"], headers, method=source.get("method", "GET"), body=source.get("body"), insecure=source.get("insecure_tls", False)))
        node = dig_many(payload, split_path(part.get("root")))
        node = node[0] if len(node) == 1 and isinstance(node[0], list) else node
        if not isinstance(node, list):
            return {}
        out: dict = {}
        for item in node:
            if not isinstance(item, dict):
                continue
            key = dig_one(item, part.get("id", "id"))
            if key is None:
                continue
            out[str(key)] = item
        return out

    left = by_id(spec.get("left") or {})
    right = by_id(spec.get("right") or {})
    left_spec = spec.get("left") or {}
    right_spec = spec.get("right") or {}
    rows = []
    for key, item in left.items():
        other = right.get(key) or {}
        name = dig_one(item, left_spec.get("name") or right_spec.get("name") or "name")
        if name is None:
            name = dig_one(other, right_spec.get("name") or "name")
        raw = dig_one(other, right_spec.get("status") or "status")
        kind = dig_one(item, left_spec.get("kind") or "type")
        if kind is None:
            kind = dig_one(other, right_spec.get("kind") or "type")
        note = dig_one(other, right_spec.get("note")) if right_spec.get("note") else None
        rows.append(
            {
                "name": "" if name is None else str(name).strip(),
                "rawStatus": "" if raw is None else str(raw),
                "status": "unknown",
                "kind": None if kind is None else str(kind),
                "note": note if isinstance(note, str) and note.strip() else None,
            }
        )
    return rows


def expand_rows(rows: list[dict], rule: dict | None) -> list[dict]:
    """Turn one board row into several report rows when it covers a whole lift group.

    A board often has a single row for its lift group ("Heutal-Lifte" for Heutal I and II,
    "Salach-Lifte (für Skifahrer)" for Salach I and II). The app matches one report name
    against one OSM lift, and the alias table maps one board name to exactly one OSM name, so
    a group row has to be split where the operator's grouping is known:

        "expand": {"Heutal-Lifte": ["Heutal I", "Heutal II"]}

    Unmatched rows pass through unchanged.
    """
    mapping = (rule or {}).get("expand") or {}
    if not mapping:
        return rows
    out: list[dict] = []
    for row in rows:
        targets = mapping.get(row.get("name"))
        if isinstance(targets, str):
            targets = [targets]
        if targets:
            out.extend({**row, "name": target} for target in targets)
        else:
            out.append(row)
    return out


def select_rows(rows: list[dict], spec: dict) -> list[dict]:
    """Apply a kind filter and the status words to joined rows."""
    if not spec:
        # A part that declares no lifts (or no pistes) contributes none. Without this the same
        # joined rows landed in both lists, because an empty rule means "keep everything".
        return []
    wanted = spec.get("kind")
    selected = []
    for row in rows:
        if wanted and row.get("kind") not in wanted:
            continue
        if not row.get("name"):
            continue
        row = dict(row)
        row["status"] = interpret(
            row.get("rawStatus") or "",
            spec.get("open") or [],
            spec.get("closed") or [],
            spec.get("unknown"),
        )
        # "soon" (öffnet morgen) ist jetzt geschlossen, aber der Tripplaner zaehlt
        # geplante Oeffnungen als verfuegbar — plannedOpen markiert genau das.
        if spec.get("plannedOpen") and row.get("rawStatus") in spec["plannedOpen"]:
            row["plannedOpen"] = True
        selected.append(row)
    return selected


def mqtt_fetch(source: dict) -> dict:
    """Read one retained DigiSnow topic and return its JSON document.

    DigiSnow publishes the whole lift and piste board only over MQTT-over-WebSocket; its REST
    surface carries styling and map pins, and the rendered widgets live in a shadow root that
    `page.content()` cannot see. Five French resorts are on this stack (Ax 3 Domaines, Châtel,
    Chamrousse, Pra Loup, La Norma) and several agents hit the same wall independently.

    The credentials are the widget's own, printed in every visitor's browser bundle — not a
    secret, but they stay in the source file so the engine holds no account of its own.
    """
    import paho.mqtt.client as mqtt

    topic = source["topic"]
    auth = source.get("auth") or {}
    received: dict[str, bytes] = {}
    done = threading.Event()

    def on_message(client, userdata, message):
        received[message.topic] = message.payload
        done.set()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, transport="websockets")
    client.ws_set_options(path=source.get("path", "/mqtt"))
    if auth.get("user"):
        client.username_pw_set(auth["user"], auth.get("password"))
    client.tls_set()
    client.on_message = on_message
    client.connect(source.get("host", "wss.mqtt.digibox.app"), int(source.get("port", 443)), 30)
    client.subscribe(topic, qos=1)
    client.loop_start()
    try:
        if not done.wait(int(source.get("timeout", 30))):
            raise RuntimeError(f"no message on {topic} within the timeout")
    finally:
        client.loop_stop()
        client.disconnect()
    return json.loads(received[topic])


def page_text(body: str) -> str:
    """The visible text of a page: no scripts, no styles, single spaces."""
    if BeautifulSoup is not None:
        soup = BeautifulSoup(body, "lxml" if "lxml" in sys.modules else "html.parser")
        for tag in soup(["script", "style"]):
            tag.decompose()
        text = soup.get_text(" ", strip=True)
    else:
        text = re.sub(r"<[^>]+>", " ", body)
    return re.sub(r"\s+", " ", text)


# Words with which operators label their snow depths. German, English, French, Italian and a few
# Nordic ones; the value only counts when it stands right next to one of them.
SNOW_DEPTH_WORD = (
    r"(?:schneehöhe|schneehöhen|schneehoehe|schneelage|schneedecke|gesamtschnee|"
    r"snow\s*(?:depth|base|height)|base\s*depth|"
    r"hauteur\s+de\s+neige|enneigement|"
    r"altezza\s+(?:della\s+)?neve|spessore\s+neve|"
    r"sneeuwdikte|snødybde|snodybde|snødjup|snödjup|snodjup|śnieżność|wysokość\s+śniegu|"
    r"neve\s+in\s+pista)"
)
SNOW_FRESH_WORD = (
    r"(?:neuschnee|neuer\s+schnee|fresh\s+snow|new\s+snow|"
    r"neige\s+(?:fraîche|fraiche)|neve\s+fresca|nysnö|nysno|snø\s+siste\s+døgn|"
    r"świeży\s+śnieg|snowfall|letzter\s+schneefall|last\s+snowfall)"
)
SNOW_VALLEY_WORD = r"\b(?:tal|ort|valley|village|base|bottom|dorf|station\s+de\s+base)\b"
SNOW_MOUNTAIN_WORD = r"\b(?:berg|gipfel|mountain|summit|top|peak|haut|montagne|cima|vetta|topp|fjell)\b"


SNOW_LABELS = (
    ("fresh", SNOW_FRESH_WORD),
    ("valley", SNOW_VALLEY_WORD),
    ("mountain", SNOW_MOUNTAIN_WORD),
    ("depth", SNOW_DEPTH_WORD),
)
SNOW_PAIR_PLACES = re.compile(
    r"(?:tal|ort|berg|valley|base|bottom|village|mountain|summit)"
    r"\s*/\s*"
    r"(?:tal|ort|berg|valley|base|bottom|village|mountain|summit)",
    re.I,
)


SNOW_SPEC_FIELDS = ("valley", "mountain", "new", "depth")


def snow_from_spec(text: str, spec: dict) -> dict | None:
    """Snow depths from explicitly written patterns, for pages the general reader misreads."""
    result: dict[str, int] = {}
    for field in SNOW_SPEC_FIELDS:
        pattern = spec.get(field)
        if not isinstance(pattern, str):
            continue
        found = re.search(pattern, text, re.I | re.S)
        if not found:
            continue
        try:
            number = int(re.sub(r"\D", "", found.group(1) if found.re.groups else found.group(0)))
        except (IndexError, ValueError):
            continue
        if 0 <= number <= 900:
            result[f"{field}Cm"] = number
    return result or None


def snow_from_text(text: str) -> dict | None:
    """Snow depths on a page: a number only counts right next to a snow word with its unit.

    A bare number somewhere on the page is not a depth. The label closest to the number decides
    the field ("Schneehöhe Berg", "Valley", "Tal"); "Ort/Berg" pairs are split by size (the valley
    floor is never the deeper side), a pair without a place label likewise, and a single
    unqualified value is just "depth".
    """
    snow: dict[str, int] = {}
    depths: list[int] = []

    def save(field: str, value: int) -> None:
        if 0 <= value <= 900 and field not in snow:
            snow[field] = value

    for match in re.finditer(r"(\d{1,3})\s*cms?\b", text, re.I):
        value = int(match.group(1))
        window = text[max(0, match.start() - 60):match.start()]
        # "5-40 cm" is a range from the valley to the mountain figure.
        low = None
        span = re.search(r"(\d{1,3})\s*[-–]\s*$", window)
        if span:
            low = int(span.group(1))
            window = window[:span.start()]
        # Only what stands after the previous number belongs to this one; the label of an
        # earlier value must not decide this value's field.
        last_digit = max(window.rfind(digit) for digit in "0123456789")
        window = window[last_digit + 1:]
        best: tuple[int, str] | None = None
        for field, pattern in SNOW_LABELS:
            for found in re.finditer(pattern, window, re.I):
                if best is None or found.end() > best[0]:
                    best = (found.end(), field)
        if best is None:
            # Some boards print the label after the number ("50–65 cm Schneehöhe").
            tail = text[match.end():match.end() + 30]
            for name, pattern in SNOW_LABELS:
                # No digit between the number and its label: otherwise the label of the next
                # value ("10 cm Nysnö: 0 cm") would be taken for this one's.
                found = re.match(r"[^\d]{0,20}?" + pattern, tail, re.I)
                # A label that is followed by its own number ("Nysnö: 0 cm") belongs to that
                # value, not to the one before it.
                if found and not re.match(r"\s*[:：]?\s*\d{1,3}\s*cms?\b", tail[found.end():], re.I):
                    best = (0, name)
                    break
        if best is None:
            continue
        field = best[1]
        if low is not None and field in ("depth", "both"):
            save("valley", min(low, value))
            save("mountain", max(low, value))
            continue
        pair = re.match(r"\s*(?:[/–-]|bis|und|to)?\s*(\d{1,3})\s*cm\b",
                        text[match.end():match.end() + 40], re.I)
        other = int(pair.group(1)) if pair else None

        if field == "fresh":
            save("new", max(value, other) if other is not None else value)
            continue
        if field in ("valley", "mountain") and SNOW_PAIR_PLACES.search(window[-24:]):
            field = "both"
        if field == "both":
            if other is not None:
                save("valley", min(value, other))
                save("mountain", max(value, other))
            else:
                depths.append(value)
        elif field == "valley":
            save("valley", value)
        elif field == "mountain":
            save("mountain", value)
        elif other is not None:
            depths.extend([min(value, other), max(value, other)])
        else:
            depths.append(value)

    if depths:
        if "valley" not in snow and "mountain" not in snow:
            if len(depths) >= 2:
                save("valley", min(depths))
                save("mountain", max(depths))
            else:
                save("depth", depths[0])
        elif "valley" not in snow:
            save("valley", min(depths))
        elif "mountain" not in snow:
            save("mountain", max(depths))


    if not snow:
        return None
    result: dict[str, int] = {}
    if "valley" in snow:
        result["valleyCm"] = snow["valley"]
    if "mountain" in snow:
        result["mountainCm"] = snow["mountain"]
    if "new" in snow:
        result["newCm"] = snow["new"]
    if "depth" in snow and "valleyCm" not in result and "mountainCm" not in result:
        result["depthCm"] = snow["depth"]
    return result or None


def read_source(source: dict) -> tuple[list[dict], list[dict], str | None, dict | None]:
    """Fetch one source and return its lifts, its pistes and the operator's timestamp.

    `lifts_urls` reads lifts and pistes from several pages with the same rule — Zermatt publishes
    five area tabs that each answer with their own document, and reading one would understate the
    resort. Without it the single `url` is used. `pistes_url` names a second page for the piste
    rule only (Big White, Mount Washington, Nozawa Onsen).
    """
    rule = source.get("extract") or {}
    kind = source.get("kind", "html")
    if kind == "mqtt":
        # DigiSnow keys its board by sector (sector_recoin, sector_nordique, ...). Flattening them
        # into two lists lets one rule reach every sector without a wildcard on object keys.
        document = mqtt_fetch(source)
        flattened = {"lifts": [], "slopes": []}
        stamp = None
        for key, sector in document.items():
            if not isinstance(sector, dict):
                continue
            stamp = stamp or sector.get("lastUpdated")
            for bucket, name in (("lifts", "lifts"), ("slopes", "slopes")):
                for item in sector.get(bucket) or []:
                    if isinstance(item, dict):
                        flattened[name].append({**item, "sector": sector.get("name")})
        return (
            extract_json(flattened, rule["lifts"]) if rule.get("lifts") else [],
            extract_json(flattened, rule["pistes"]) if rule.get("pistes") else [],
            stamp,
            None,
        )
    if kind == "browser":
        # A page behind a web application firewall or filled only by JavaScript. The renderer is
        # imported here so a plain HTML/JSON run needs neither Playwright nor a browser.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from browser import render

        html = render(
            source["url"],
            wait_for=source.get("wait_for"),
            scroll=bool(source.get("scroll")),
        )
        if kind in ("html", "text", "join") and source.get("decode_escaped_html"):
            html = decode_escaped_html(html)
        snow = None
        if rule.get("snow") is not False:
            snow = snow_from_text(page_text(html))
        return (
            extract_html(html, rule["lifts"]) if rule.get("lifts") else [],
            extract_html(html, rule["pistes"]) if rule.get("pistes") else [],
            None,
            snow,
        )
    if kind == "parts":
        # One resort, several operators with unrelated sources: Paradiski is Les Arcs (HTML) and
        # La Plagne (two joined JSON documents). Each part is read by the same engine, recursively.
        lifts_all: list[dict] = []
        pistes_all: list[dict] = []
        snow_found = None
        for part in source.get("parts") or []:
            sub = {**source, **part}
            sub.pop("parts", None)
            got_lifts, got_pistes, _, got_snow = read_source(sub)
            lifts_all.extend(got_lifts)
            pistes_all.extend(got_pistes)
            # The first part that prints snow depths answers for the joined resort.
            if snow_found is None:
                snow_found = got_snow
        if snow_found is None and rule.get("snow") is not False and source.get("url"):
            # Whole-resort snow depths often sit on the overview page rather than on the part pages.
            try:
                call = {"headers": source.get("headers"), "method": source.get("method", "GET"),
                        "body": source.get("body"), "insecure": source.get("insecure_tls", False)}
                page = fetch(source["url"], **call)
                spec = rule.get("snow")
                if isinstance(spec, dict):
                    snow_found = snow_from_spec(page_text(page), spec) or snow_from_spec(page, spec)
                else:
                    snow_found = snow_from_text(page_text(page))
            except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError):
                snow_found = None
        return lifts_all, pistes_all, None, snow_found
    if kind == "join":
        # The joined list is built once and filtered twice, so each selection works on its own copy.
        joined = extract_join(source)
        return (
            select_rows(joined, rule.get("lifts") or {}),
            select_rows(joined, rule.get("pistes") or {}),
            None,
            None,
        )
    lift_urls = source.get("lifts_urls") or [source["url"]]
    call = {"headers": source.get("headers"), "method": source.get("method", "GET"), "body": source.get("body"), "insecure": source.get("insecure_tls", False)}
    bodies = [fetch(url, **call) for url in lift_urls]
    piste_bodies = [bodies[-1]]
    if source.get("pistes_urls"):
        piste_bodies = [fetch(url, **call) for url in source["pistes_urls"]]
    elif source.get("pistes_url"):
        piste_bodies = [fetch(source["pistes_url"], **call)]

    def rows_for(body: str, spec) -> list[dict]:
        if not spec:
            return []
        # A page may ship its list as an escaped HTML string inside a script; decoding has to
        # happen here so every kind that parses markup gets the same body, not just the browser.
        if source.get("decode_escaped_html"):
            body = decode_escaped_html(body)
        if kind == "json":
            return extract_json(json.loads(body), spec)
        if kind == "json_script":
            # Next.js and friends ship the whole page data tree as JSON inside a <script> block
            # (__NEXT_DATA__ or type="application/json"). The page is HTML, the data is JSON:
            # read the script node, parse it, then reuse the JSON extractor on it. A source can
            # pick another block with "json_selector"; the default is Next.js's own.
            if BeautifulSoup is None:
                raise RuntimeError("beautifulsoup4 is not installed")
            soup = BeautifulSoup(body, "lxml" if "lxml" in sys.modules else "html.parser")
            node = soup.select_one(source.get("json_selector") or "script#__NEXT_DATA__")
            if node is None:
                return []
            try:
                payload = json.loads(node.string or node.get_text() or "")
            except ValueError:
                return []
            return extract_json(payload, spec)
        if kind == "json_html":
            # Some operators answer with JSON whose payload is an HTML fragment, escaped into a
            # string (Zermatt's tab endpoint, Tignes' admin-ajax). Unwrap it, then read it as HTML.
            fragment = dig_one(json.loads(body), source.get("html_root") or "html")
            if not isinstance(fragment, str) or not fragment.strip():
                return []
            return extract_html(fragment, spec)
        if kind == "text":
            return extract_text(body, spec)
        return extract_html(body, spec)

    lifts: list[dict] = []
    for body in bodies:
        lifts.extend(rows_for(body, rule.get("lifts")))
    pistes: list[dict] = []
    for body in piste_bodies:
        pistes.extend(rows_for(body, rule.get("pistes")))

    stamp = None
    updated = rule.get("updated")
    if updated:
        if isinstance(updated, str):
            stamp = dig_one(json.loads(bodies[0]), updated)
        elif isinstance(updated, dict) and BeautifulSoup is not None:
            # HTML sources carry their timestamp as prose ("Letzte Aktualisierung 13.12.2026 19:05").
            soup = BeautifulSoup(bodies[0], "lxml" if "lxml" in sys.modules else "html.parser")
            node = soup.select_one(updated["selector"])
            if node is not None:
                text = node.get_text(" ", strip=True)
                match = re.search(updated.get("pattern", "(.+)"), text)
                if match:
                    # group(1) blows up when the pattern has no group — the README's own example
                    # was one. Take the whole match in that case.
                    stamp = (match.group(1) if match.re.groups else match.group(0)).strip()
                else:
                    stamp = text
        if not isinstance(stamp, str):
            stamp = None

    snow = None
    snow_spec = rule.get("snow")
    if isinstance(snow_spec, dict) and bodies:
        # A source whose page lays the numbers out its own way writes the patterns itself; they
        # run over the visible page text and take the first number the pattern names.
        snow = snow_from_spec(page_text(bodies[0]), snow_spec)
        if snow is None:
            # Some boards only carry the figure in an attribute (aria-label) the text lacks.
            snow = snow_from_spec(bodies[0], snow_spec)
        if snow is None:
            # Andermatt prints the snow block on the piste page only.
            for extra in piste_bodies:
                if extra is bodies[0]:
                    continue
                snow = snow_from_spec(page_text(extra), snow_spec)
                if snow:
                    break
    elif snow_spec is not False and bodies and kind not in ("json", "json_html"):
        # The same page carrying the lift board usually carries the snow depths too. `"snow": false`
        # in a source switches a resort off where a page prints something that only looks like one.
        body = bodies[0]
        if source.get("decode_escaped_html"):
            body = decode_escaped_html(body)
        snow = snow_from_text(page_text(body))
        if snow is None:
            for extra in piste_bodies:
                if extra is bodies[0]:
                    continue
                snow = snow_from_text(page_text(extra))
                if snow:
                    break

    if snow is None and source.get("snow_url"):
        # A separate snow report page linked from the board, for boards whose main page hides
        # the depths.
        try:
            page = fetch(source["snow_url"], headers=source.get("headers"), timeout=20, insecure=source.get("insecure_tls", False))
            spec = rule.get("snow")
            if isinstance(spec, dict):
                snow = snow_from_spec(page_text(page), spec) or snow_from_spec(page, spec)
            else:
                snow = snow_from_text(page_text(page))
        except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError):
            snow = None

    return lifts, pistes, stamp, snow


def counted(entries: list[dict]) -> dict:
    counts = {"open": 0, "closed": 0, "unknown": 0}
    for entry in entries:
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    counts["total"] = len(entries)
    return counts


DATE_FORMATS = (
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y %H:%M Uhr",
    "%d.%m.%Y",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d-%m-%Y",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y à %H:%M",
    "%d/%m/%Y",
    "%d/%m/%y %H:%M",
    "%d/%m/%y %Hh%M",
    "%d %B %Y %H:%M",
    "%d. %B %Y %H:%M",
    "%d. %B %Y %H.%M",
    "%d. %B %Y",
    "%d %B %Y",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    # Month-first boards. The German and French ones above win only because they are tried
    # first: "13/12/2026" parses both ways, and day-first is the European reading every one of
    # those operators means.
    "%B %d, %Y %I:%M %p",
    "%B %d, %Y %H:%M",
    "%B %d, %Y",
    "%b %d, %Y %I:%M %p",
    "%b %d, %Y",
    "%m/%d/%Y %I:%M %p",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y",
    "%m/%d/%y %I%p",
    "%m/%d/%Y %I:%M%p",
    "%m/%d/%Y %I:%M%p",
)

# Weekday names that boards prefix to a stamp. They carry no information the timestamp does not
# already have, and strptime cannot skip them, so they go before parsing.
WEEKDAYS = (
    "montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche",
    "maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag",
    "dg.", "dl.", "dt.", "dc.", "dj.", "dv.", "ds.", "lu.", "ma.", "me.", "je.", "ve.", "sa.",
    "mo.", "di.", "mi.", "do.", "fr.", "so.",
)


# Month names strptime does not know, mapped onto the English ones it does. Keys are the stems
# the boards actually print; the regex matches whole words, so "mai" does not eat "maison".
MONTHS = {
    "januar": "January", "jänner": "January", "janvier": "January", "gennaio": "January",
    "enero": "January", "ledna": "January", "januari": "January",
    "februar": "February", "février": "February", "febbraio": "February", "febrero": "February",
    "února": "February", "februari": "February",
    "märz": "March", "maerz": "March", "mars": "March", "marzo": "March", "března": "March",
    "maart": "March",
    "april": "April", "avril": "April", "aprile": "April", "abril": "April", "dubna": "April",
    "mai": "May", "maggio": "May", "mayo": "May", "května": "May", "mei": "May",
    "juni": "June", "juin": "June", "giugno": "June", "junio": "June", "června": "June",
    "juli": "July", "juillet": "July", "luglio": "July", "julio": "July", "července": "July",
    "august": "August", "août": "August", "agosto": "August", "srpna": "August",
    "september": "September", "septembre": "September", "settembre": "September",
    "septiembre": "September", "září": "September",
    "oktober": "October", "octobre": "October", "ottobre": "October", "octubre": "October",
    "října": "October",
    "november": "November", "novembre": "November", "listopadu": "November",
    "dezember": "December", "décembre": "December", "dicembre": "December", "diciembre": "December",
    "prosince": "December", "desember": "December",
}


def _strip_prose(text: str) -> str:
    """Reduce the decoration operators wrap around a timestamp.

    Every one of these shapes came from a real board: "Sonntag, 13. Dezember 2026, 21.14 Uhr",
    "Mis à jour dimanche 29 mars 2026 à 17:00", "Sunday, December 13th, 2026 at 4:01pm",
    "dg., 13/12/2026 - 09:37". Stripping them is safe because what remains is still an
    unambiguous date; what is *not* safe is guessing between day-first and month-first, which is
    why DATE_FORMATS stays ordered European-first.
    """
    # The "last updated" lead every board writes before the date, and the weekday after it.
    # Order matters: "Mis à jour dimanche 29 mars" carries its weekday behind the lead, not in
    # front, so stripping the weekday first would miss it.
    text = re.sub(
        r"(?i)^(mis\s+à\s+jour|dernière\s+mise\s+à\s+jour|letztes\s+update|letzte\s+aktualisierung|"
        r"zuletzt\s+aktualisiert|last\s+updated|last\s+update|oppdatert|sist\s+oppdatert|"
        r"actualizado|actualitzat|aggiornato|aktualizováno|ostatnie\s+aktualizacje|datum|stand)\b",
        " ", text)
    lowered = text.casefold().lstrip()
    for day in WEEKDAYS:
        if lowered.startswith(day):
            text = text.lstrip()[len(day):]
            break
    text = re.sub(r"(?i)\b(uhr|at|um|à|am)\b", " ", text)
    text = re.sub(r"(?i)(\d+)(st|nd|rd|th)\b", r"\1", text)          # 13th -> 13
    # No \b on the left: "4:01pm" has no word boundary between the digit and the p, so \b would
    # skip it and leave the suffix glued to the time.
    text = re.sub(r"(?i)(?<![a-z])(a\.?m\.?|p\.?m\.?)\b",
                  lambda m: "AM" if m.group(1).lower().startswith("a") else "PM", text)
    text = re.sub(r"(\d)\s*(AM|PM)\b", r"\1 \2", text)               # 4:01PM -> 4:01 PM
    text = re.sub(r"\s+[-–—]\s+", " ", text)                         # 13/12/2026 - 09:37
    text = re.sub(r"^\s*[,;:\-–—]+\s*|\s*[,;:\-–—]+\s*$", "", text)   # leading/trailing punctuation
    # Only a comma *between a date and a time* goes: "13.12.2026, 21:14". The comma inside
    # "December 13, 2026" is part of the format strptime expects and has to survive.
    text = re.sub(r"(?<=\d)\s*[,;]\s*(?=\d{1,2}[:.]\d{2})", " ", text)
    # strptime only knows English month names. French, German, Italian and Spanish boards write
    # their own, and every one of them would otherwise land as null.
    for month, english in MONTHS.items():
        text = re.sub(rf"(?i)\b{month}\b", english, text)
    return re.sub(r"\s+", " ", text).strip()


def normalise_timestamp(value, tz_name: str | None = None):
    """Return a timestamp the app can decode, or None.

    The app reads every date with JSONDecoder's .iso8601 strategy, which accepts only
    `YYYY-MM-DDTHH:MM:SSZ` and `YYYY-MM-DDTHH:MM:SS+HH:MM`. Operators publish prose
    ("13. Dezember 2026, 21.14 Uhr"), microseconds and `-0700` without a colon; any one of those
    makes the decoder reject the whole document, and in the bundle it rejected all 172 at once.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    text = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text)      # -0700 -> -07:00
    if "T" in text:                                               # only ISO stamps carry a time part
        text = re.sub(r"(\.\d{3})\d+", r"\1", text)             # keep milliseconds, drop the rest
        text = re.sub(r"\.\d+(?=Z|[+-]\d{2}:\d{2}$)", "", text) # no fractional seconds at all
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        # Lumiplan, infosnow and several Italian boards publish day-first prose
        # ("Mis à jour du 13/12/2026 à 23:25", "13.12.2026 08:16"). The source names the format
        # because guessing between day-first and month-first would silently swap dates.
        parsed = None
        # Strip the prose first; ISO already failed above, so nothing here can damage a good stamp.
        for candidate in (text, _strip_prose(text)):
            for pattern in DATE_FORMATS:
                try:
                    parsed = datetime.strptime(candidate, pattern)
                    break
                except ValueError:
                    continue
            if parsed is not None:
                break
        if parsed is None:
            return None
    # A stamp without a zone is the one shape ISO8601DateFormatter rejects outright. The source
    # names its timezone, so the wall time it printed is local to that zone; converting is the
    # honest reading. Assuming UTC shifted every Alpine board an hour into the future.
    if parsed.tzinfo is None:
        if tz_name:
            try:
                from zoneinfo import ZoneInfo

                parsed = parsed.replace(tzinfo=ZoneInfo(tz_name))
                return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except (KeyError, ValueError, ImportError):
                pass
        text = parsed.strftime("%Y-%m-%dT%H:%M:%S") + "Z"
    return text


def build_document(source: dict, lifts: list[dict], pistes: list[dict], stamp: str | None, now: datetime,
                   snow: dict | None = None) -> dict:
    # The zone the operator printed its wall clock in. Every stamps is coerced to UTC with it.
    zone = source.get("timezone")
    # A board row that names a whole lift group is split into its individual lifts before the
    # document is written (see expand_rows).
    lifts = expand_rows(lifts, (source.get("extract") or {}).get("lifts"))
    pistes = expand_rows(pistes, (source.get("extract") or {}).get("pistes"))
    valid_until = (now + timedelta(days=STALE_AFTER_DAYS)).replace(microsecond=0)
    entries_lifts = [
        {
            "id": f"{source['id']}-{index}",
            "name": row["name"],
            "status": row["status"],
            "reportedAt": normalise_timestamp(stamp, zone),
            "region": row.get("region"),
            "liftType": row.get("kind"),
            **({"statusNote": row["note"]} if row.get("note") else {}),
            **({"plannedOpen": True} if row.get("plannedOpen") else {}),
        }
        for index, row in enumerate(lifts)
    ]
    entries_pistes = [
        {
            "id": f"{source['id']}-p{index}",
            "name": row["name"],
            "kind": row.get("kind"),
            "status": row["status"],
            "reportedAt": normalise_timestamp(stamp, zone),
        }
        for index, row in enumerate(pistes)
    ]
    return {
        "schemaVersion": 1,
        "resort": {
            "id": source["id"],
            "name": source["name"],
            "scope": source.get("scope"),
            "osmIDs": source.get("osmIDs") or [],
        },
        "timezone": source.get("timezone", "Europe/Vienna"),
        "operatingDay": now.astimezone(timezone.utc).date().isoformat(),
        "operatorUpdatedAt": normalise_timestamp(stamp, zone),
        "fetchedAt": now.replace(microsecond=0).isoformat(),
        "validUntil": valid_until.isoformat(),
        "source": {
            "name": source["name"],
            # An mqtt source has no page; the topic is the thing a reader would want to open.
            "url": source.get("url") or f"mqtt://{source.get('host')}/{source.get('topic')}",
            "provider": "snowexplorer-status",
            "license": source.get("license", "Resort's own report"),
        },
        "counts": counted(entries_lifts),
        "lifts": entries_lifts,
        "pisteCounts": counted(entries_pistes),
        "pistes": entries_pistes,
        # Snow depths from the same page, when the operator prints them. Left out entirely
        # otherwise, so "no snow report" never reads as zero centimetres.
        **({"snow": snow} if snow else {}),
    }


def plausible(document: dict, previous: dict | None, source: dict | None = None) -> tuple[bool, str]:
    """Reject extractions that look like a layout change rather than a report."""
    lifts = document["lifts"]
    if not lifts and not (source or {}).get("allow_no_lifts"):
        # A resort can publish pistes without lifts (Loveland's trail report lists trails only).
        # Such a source says so and ships a piste-only report instead of failing every run.
        return False, "no lifts extracted"
    unknown = document["counts"]["unknown"]
    if lifts and unknown == len(lifts):
        # Every row unknown is a real state — Val Thorens reads "Prévision" on every lift after
        # closing time — and also the shape of a selector that lost its status column. A first run
        # cannot tell them apart, but a run with history can: the previous file had statuses.
        had_status = any(
            lift.get("status") in ("open", "closed") for lift in (previous or {}).get("lifts") or []
        )
        if had_status:
            return False, "every lift came out unknown, the previous report had statuses"
    if previous and previous.get("lifts"):
        before = sum(1 for lift in previous["lifts"] if lift.get("status") == "open")
        after = document["counts"]["open"]
        if before >= 3 and after == 0 and not (source or {}).get("zero_open_ok"):
            # Some resorts close every lift outside operating hours, so the evening report is
            # legitimately all-closed. They set zero_open_ok rather than have every night rejected.
            return False, f"open lifts fell from {before} to 0"
        if len(lifts) < len(previous["lifts"]) * 0.5:
            return False, f"lifts fell from {len(previous['lifts'])} to {len(lifts)}"
    return True, ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(ROOT.parent / "v1"))
    parser.add_argument("--only", help="One source id")
    parser.add_argument(
        "--kind",
        help="Only sources of this kind (browser, html, json, ...); comma separated, "
        "prefix a kind with ! to exclude it. Lets the slow browser renders run as their own job.",
    )
    parser.add_argument("--check", action="store_true", help="Fetch and report, write nothing")
    parser.add_argument(
        "--no-index",
        action="store_true",
        help="Write the reports but not index.json/bundle.json. Two jobs sharing the refresh "
        "would otherwise overwrite each other's index with a half-filled one.",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Rebuild index.json and bundle.json from the reports already on disk, without "
        "fetching anything. For a bundle that fell behind its own reports.",
    )
    parser.add_argument("--pause", type=float, default=0.5)
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.rebuild:
        # Write index and bundle from what is already on disk. A source file that vanished leaves
        # its report behind, and the bundle otherwise keeps a resort whose source is gone.
        known = {}
        for source_path in sorted(SOURCES.glob("*.json")):
            try:
                known[source_path.stem] = json.loads(source_path.read_text(encoding="utf-8"))
            except ValueError:
                continue
        entries, reports, seen = [], [], set()
        for path in sorted(out_dir.glob("*.json")):
            if path.name in ("index.json", "bundle.json"):
                continue
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
            resort_id = (document.get("resort") or {}).get("id")
            if not resort_id or resort_id in seen:
                continue
            if resort_id not in known:
                # No source file for this report. Keeping it would publish a resort the refresh
                # can never update again — it would look current and go stale forever.
                print(f"skip {resort_id}: no source file", file=sys.stderr)
                continue
            seen.add(resort_id)
            entries.append(summarise(document))
            reports.append(document)
        stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        (out_dir / "index.json").write_text(
            json.dumps(
                {"generatedAt": stamp, "resorts": sorted(entries, key=lambda entry: entry["id"])},
                ensure_ascii=False,
                indent=1,
            )
            + "\n",
            encoding="utf-8",
        )
        (out_dir / "bundle.json").write_text(
            json.dumps(
                {"schemaVersion": 1, "generatedAt": stamp, "reports": reports},
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"rebuilt {len(reports)} reports into index.json and bundle.json", file=sys.stderr)
        return 0

    files = sorted(SOURCES.glob("*.json"))
    if args.only:
        files = [path for path in files if path.stem == args.only]
    if args.kind:
        wanted = [part.strip() for part in args.kind.split(",") if part.strip()]
        keep = {part.lstrip("!") for part in wanted if not part.startswith("!")}
        drop = {part.lstrip("!") for part in wanted if part.startswith("!")}
        selected = []
        for path in files:
            try:
                kind = json.loads(path.read_text(encoding="utf-8")).get("kind", "html")
            except ValueError:
                continue
            if keep and kind not in keep:
                continue
            if kind in drop:
                continue
            selected.append(path)
        files = selected
        if not files:
            print("no source matches --kind", file=sys.stderr)
            return 1

    now = datetime.now(timezone.utc)
    written = failed = 0
    index_entries = []
    for path in files:
        source = json.loads(path.read_text(encoding="utf-8"))
        target = out_dir / f"{source['id']}.json"
        # A page can answer 200 with no rows at all: a bot wall serving an empty shell, a template
        # that rendered halfway, a CDN hiccup. The retry inside fetch() only covers exceptions, so
        # this case fell straight through to the plausibility guard and looked like a layout change.
        # On the runner that happened to four sources that build fine locally. Read once more before
        # deciding anything.
        lifts = None
        for attempt in range(2):
            try:
                lifts, pistes, stamp, snow = read_source(source)
            except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError) as error:
                failed += 1
                print(f"FAIL {source['id']}: {error}", file=sys.stderr)
                # A failed fetch must not drop the resort from the index and the bundle. The previous
                # report is still on disk and still true as of its own timestamp; leaving it out made
                # the app show two resorts as having no data at all.
                if target.exists():
                    try:
                        index_entries.append(summarise(json.loads(target.read_text(encoding="utf-8"))))
                    except ValueError:
                        pass
                break
            if lifts or pistes or source.get("allow_no_lifts") or attempt == 1:
                break
            print(f"RETRY {source['id']}: no rows on the first read", file=sys.stderr)
            time.sleep(3)
        if lifts is None:
            continue

        document = build_document(source, lifts, pistes, stamp, now, snow)
        previous = None
        if target.exists():
            try:
                previous = json.loads(target.read_text(encoding="utf-8"))
            except ValueError:
                previous = None

        ok, reason = plausible(document, previous, source)
        if not ok:
            failed += 1
            print(f"REJECT {source['id']}: {reason} — keeping the previous file", file=sys.stderr)
            if previous:
                index_entries.append(summarise(previous))
            continue

        if args.only:
            print(json.dumps(document, ensure_ascii=False, indent=2))
        if not args.check:
            target.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written += 1
        index_entries.append(summarise(document))
        print(
            f"OK   {source['id']}: {document['counts']['open']}/{document['counts']['total']} lifts, "
            f"{document['pisteCounts']['total']} pistes",
            file=sys.stderr,
        )
        time.sleep(args.pause)

    if not args.check and not args.only and not args.no_index:
        (out_dir / "index.json").write_text(
            json.dumps(
                {
                    "generatedAt": now.replace(microsecond=0).isoformat(),
                    "resorts": sorted(index_entries, key=lambda entry: entry["id"]),
                },
                ensure_ascii=False,
                indent=1,
            )
            + "\n",
            encoding="utf-8",
        )

    if not args.check and not args.only and not args.no_index:
        # One document with every report, so the app refreshes with a single request. Fetching
        # 172 files in a burst hits GitHub's throttle; a third of the resorts stayed on their
        # previous copy because their download never got through.
        reports = []
        # Every report on disk, not just the ones this run built. Two jobs share the refresh now,
        # and the one that writes the bundle sees only its own half — building from the directory
        # keeps the other half's reports in it instead of silently dropping them.
        seen = set()
        for path in sorted(out_dir.glob("*.json")):
            if path.name in ("index.json", "bundle.json"):
                continue
            try:
                report = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
            resort_id = (report.get("resort") or {}).get("id")
            if not resort_id or resort_id in seen:
                continue
            seen.add(resort_id)
            reports.append(report)
        (out_dir / "bundle.json").write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "generatedAt": now.replace(microsecond=0).isoformat(),
                    "reports": sorted(reports, key=lambda report: report["resort"]["id"]),
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n",
            encoding="utf-8",
        )

    print(f"{written} written, {failed} failed", file=sys.stderr)
    return 0 if written else 1


def summarise(document: dict) -> dict:
    return {
        "id": document["resort"]["id"],
        "name": document["resort"]["name"],
        "status": "open" if document["counts"]["open"] else ("closed" if document["counts"]["total"] else "no_report"),
        "lifts": document["counts"],
        "pistes": document.get("pisteCounts"),
        "updatedAt": document.get("operatorUpdatedAt"),
        "file": f"{document['resort']['id']}.json",
    }


if __name__ == "__main__":
    raise SystemExit(main())
