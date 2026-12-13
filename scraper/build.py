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
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from bs4 import BeautifulSoup
except ImportError:  # the workflow installs it; a bare checkout still runs the JSON sources
    BeautifulSoup = None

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
}


def fetch(url: str, headers: dict | None = None, timeout: int = 30) -> str:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en,de;q=0.8", **(headers or {})},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def folded(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").strip().casefold())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def interpret(value: str, open_words: list[str], closed_words: list[str]) -> str:
    """Map whatever the page says onto open/closed/unknown.

    The resort's own words win; the general vocabulary is only a fallback, so a page writing
    "Betrieb" for open does not have to teach the engine German.
    """
    text = folded(value)
    if not text:
        return "unknown"
    for word in open_words or []:
        if folded(word) in text:
            return "open"
    for word in closed_words or []:
        if folded(word) in text:
            return "closed"
    for word, status in STATUS_WORDS.items():
        if folded(word) == text or (len(word) > 2 and folded(word) in text):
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
        if mode == "text":
            return found.get_text(" ", strip=True)
        if mode.startswith("@"):
            value = found.get(mode[1:], "")
            # BeautifulSoup hands back `class` as a list; the rule compares words, so join it.
            if isinstance(value, list):
                return " ".join(value)
            return value or ""
        if mode == "html":
            return str(found)
        return found.get_text(" ", strip=True)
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
        raw_status = pick(node, rule.get("status"))
        if rule.get("status_attr"):
            raw_status = node.get(rule["status_attr"], "") or raw_status
        rows.append(
            {
                "name": re.sub(r"\s+", " ", name).strip(),
                "rawStatus": raw_status,
                "status": interpret(raw_status, rule.get("open") or [], rule.get("closed") or []),
                "kind": pick(node, rule.get("kind")) or None,
            }
        )
    return rows


def extract_json(payload, rule: dict) -> list[dict]:
    node = payload
    for part in (rule.get("root") or "").split("."):
        if not part:
            continue
        if isinstance(node, list):
            node = node[int(part)] if part.isdigit() and int(part) < len(node) else None
        elif isinstance(node, dict):
            node = node.get(part)
        else:
            node = None
        if node is None:
            break
    if not isinstance(node, list):
        return []
    rows = []
    for item in node:
        if not isinstance(item, dict):
            continue
        name = str(item.get(rule.get("name", "name"), "")).strip()
        if not name:
            continue
        raw = item.get(rule.get("status", "status"))
        if isinstance(raw, bool):
            raw = "1" if raw else "0"
        rows.append(
            {
                "name": name,
                "rawStatus": str(raw),
                "status": interpret(str(raw), rule.get("open") or [], rule.get("closed") or []),
                "kind": item.get(rule.get("kind", "kind")) if rule.get("kind") else None,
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
                "status": interpret(raw, rule.get("open") or [], rule.get("closed") or []),
                "kind": group.get("kind"),
            }
        )
    return rows


def read_source(source: dict) -> tuple[list[dict], list[dict], str | None]:
    """Fetch one source and return its lifts, its pistes and the operator's timestamp.

    Some resorts publish lifts and pistes on two pages (Big White, Mount Washington). `pistes_url`
    names the second one; without it both come from the same body.
    """
    body = fetch(source["url"], source.get("headers"))
    rule = source.get("extract") or {}
    kind = source.get("kind", "html")
    piste_body = body
    if source.get("pistes_url"):
        piste_body = fetch(source["pistes_url"], source.get("headers"))
    if kind == "json":
        payload = json.loads(body)
        lifts = extract_json(payload, rule.get("lifts") or {})
        if source.get("pistes_url"):
            # A second endpoint is fetched and read as its own document, so the piste rule may
            # carry its own root path even when the lift rule does not.
            piste_payload = json.loads(piste_body)
            pistes = extract_json(piste_payload, rule.get("pistes") or {})
        else:
            pistes = extract_json(payload, rule.get("pistes") or {})
        stamp = None
        if rule.get("updated"):
            node = payload
            for part in rule["updated"].split("."):
                node = node.get(part) if isinstance(node, dict) else None
            stamp = node if isinstance(node, str) else None
        return lifts, pistes, stamp
    if kind == "text":
        lifts = extract_text(body, rule.get("lifts") or {})
        pistes = extract_text(piste_body, rule.get("pistes") or {}) if rule.get("pistes") else []
        return lifts, pistes, None
    lifts = extract_html(body, rule.get("lifts") or {})
    # A source without a piste rule has no pistes. Handing the whole document to an empty rule
    # would produce one row holding the page text.
    pistes = extract_html(piste_body, rule["pistes"]) if rule.get("pistes") else []
    return lifts, pistes, None


def counted(entries: list[dict]) -> dict:
    counts = {"open": 0, "closed": 0, "unknown": 0}
    for entry in entries:
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    counts["total"] = len(entries)
    return counts


def build_document(source: dict, lifts: list[dict], pistes: list[dict], stamp: str | None, now: datetime) -> dict:
    valid_until = (now + timedelta(days=STALE_AFTER_DAYS)).replace(microsecond=0)
    entries_lifts = [
        {
            "id": f"{source['id']}-{index}",
            "name": row["name"],
            "status": row["status"],
            "reportedAt": stamp,
            "region": None,
            "liftType": row.get("kind"),
        }
        for index, row in enumerate(lifts)
    ]
    entries_pistes = [
        {
            "id": f"{source['id']}-p{index}",
            "name": row["name"],
            "kind": row.get("kind"),
            "status": row["status"],
            "reportedAt": stamp,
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
        "operatorUpdatedAt": stamp,
        "fetchedAt": now.replace(microsecond=0).isoformat(),
        "validUntil": valid_until.isoformat(),
        "source": {
            "name": source["name"],
            "url": source["url"],
            "provider": "snowexplorer-status",
            "license": source.get("license", "Resort's own report"),
        },
        "counts": counted(entries_lifts),
        "lifts": entries_lifts,
        "pisteCounts": counted(entries_pistes),
        "pistes": entries_pistes,
    }


def plausible(document: dict, previous: dict | None) -> tuple[bool, str]:
    """Reject extractions that look like a layout change rather than a report."""
    lifts = document["lifts"]
    if not lifts:
        return False, "no lifts extracted"
    unknown = document["counts"]["unknown"]
    if lifts and unknown == len(lifts):
        return False, "every lift came out unknown"
    if previous and previous.get("lifts"):
        before = sum(1 for lift in previous["lifts"] if lift.get("status") == "open")
        after = document["counts"]["open"]
        if before >= 3 and after == 0:
            return False, f"open lifts fell from {before} to 0"
        if len(lifts) < len(previous["lifts"]) * 0.5:
            return False, f"lifts fell from {len(previous['lifts'])} to {len(lifts)}"
    return True, ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(ROOT.parent / "v1"))
    parser.add_argument("--only", help="One source id")
    parser.add_argument("--check", action="store_true", help="Fetch and report, write nothing")
    parser.add_argument("--pause", type=float, default=0.5)
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = sorted(SOURCES.glob("*.json"))
    if args.only:
        files = [path for path in files if path.stem == args.only]

    now = datetime.now(timezone.utc)
    written = failed = 0
    index_entries = []
    for path in files:
        source = json.loads(path.read_text(encoding="utf-8"))
        try:
            lifts, pistes, stamp = read_source(source)
        except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError) as error:
            failed += 1
            print(f"FAIL {source['id']}: {error}", file=sys.stderr)
            continue

        document = build_document(source, lifts, pistes, stamp, now)
        target = out_dir / f"{source['id']}.json"
        previous = None
        if target.exists():
            try:
                previous = json.loads(target.read_text(encoding="utf-8"))
            except ValueError:
                previous = None

        ok, reason = plausible(document, previous)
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

    if not args.check and not args.only:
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
