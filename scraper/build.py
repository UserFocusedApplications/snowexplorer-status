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
    for word in unknown_words or []:
        if folded(word) in text:
            return "unknown"
    for word in open_words or []:
        if folded(word) in text:
            return "open"
    for word in closed_words or []:
        if folded(word) in text:
            return "closed"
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
                "status": interpret(raw_status, rule.get("open") or [], rule.get("closed") or [], rule.get("unknown")),
                "kind": (pick(node, rule["kind"]) or None) if rule.get("kind") else None,
            }
        )
    return rows


def dig_one(node, path: str):
    """Follow a dotted path to a single value, returning None the moment it leaves the document."""
    for part in (path or "").split("."):
        if not part:
            continue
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
    parts = [part for part in (rule.get("root") or "").split(".") if part]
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
        raw = dig_one(item, rule.get("status", "status"))
        if isinstance(raw, bool):
            raw = "1" if raw else "0"
        rows.append(
            {
                "name": name,
                "rawStatus": "" if raw is None else str(raw),
                "status": interpret(
                    "" if raw is None else str(raw),
                    rule.get("open") or [],
                    rule.get("closed") or [],
                    rule.get("unknown"),
                ),
                "kind": (str(dig_one(item, rule["kind"])) if rule.get("kind") else None),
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
            }
        )
    return rows


def read_source(source: dict) -> tuple[list[dict], list[dict], str | None]:
    """Fetch one source and return its lifts, its pistes and the operator's timestamp.

    `lifts_urls` reads lifts and pistes from several pages with the same rule — Zermatt publishes
    five area tabs that each answer with their own document, and reading one would understate the
    resort. Without it the single `url` is used. `pistes_url` names a second page for the piste
    rule only (Big White, Mount Washington, Nozawa Onsen).
    """
    rule = source.get("extract") or {}
    kind = source.get("kind", "html")
    lift_urls = source.get("lifts_urls") or [source["url"]]
    bodies = [fetch(url, source.get("headers")) for url in lift_urls]
    piste_body = bodies[-1]
    if source.get("pistes_url"):
        piste_body = fetch(source["pistes_url"], source.get("headers"))

    def rows_for(body: str, spec) -> list[dict]:
        if not spec:
            return []
        if kind == "json":
            return extract_json(json.loads(body), spec)
        if kind == "text":
            return extract_text(body, spec)
        return extract_html(body, spec)

    lifts: list[dict] = []
    for body in bodies:
        lifts.extend(rows_for(body, rule.get("lifts")))
    pistes = rows_for(piste_body, rule.get("pistes"))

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
                stamp = (match.group(1) if match else text).strip()
        if not isinstance(stamp, str):
            stamp = None

    return lifts, pistes, stamp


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
