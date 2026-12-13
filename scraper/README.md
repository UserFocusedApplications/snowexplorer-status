# Adding a resort to the status scraper

You write **one file**: `scraper/sources/<id>.json`. The engine (`scraper/build.py`) is shared and
**must not be edited** — twenty-five agents changing it at once would collide. If the engine cannot
express what a page needs, say so in your report and put the requirement in an `"engine_needs"` field
in your file; the requirements are collected afterwards and built once.

## The file

```json
{
  "id": "kitzbuehel",
  "name": "KitzSki",
  "scope": "Tirol, Österreich",
  "country": "at",
  "timezone": "Europe/Vienna",
  "osmIDs": ["relation/10938000"],
  "url": "https://...",
  "kind": "html",
  "headers": { "Accept-Language": "de,en;q=0.8" },
  "extract": {
    "lifts": {
      "rows": "CSS selector for one row per lift",
      "name": ["CSS selector inside the row", "text"],
      "status": ["CSS selector inside the row", "text"],
      "open": ["offen", "geöffnet", "in Betrieb"],
      "closed": ["geschlossen", "außer Betrieb"],
      "skip": "regex for header rows that are not lifts"
    },
    "pistes": { "same shape, or omit entirely" }
  },
  "license": "Resort's own report",
  "notes": "anything the next person needs to know"
}
```

`osmIDs` is mandatory — without it the app cannot match the file to a resort. Take the value you
were given, verbatim.

### Reading a field

| Spec | Meaning |
| --- | --- |
| `null` or omitted | whole row text |
| `"css"` | text of the first match inside the row |
| `["css", "text"]` | same, explicit |
| `["css", "@class"]` | an attribute; a class list is joined with spaces |
| `["css", "@src"]` | useful when the state is only in an image filename |
| `[]` | the row itself |

`status_attr` and `name_attr` read an attribute from the **row**, when the state sits on the row
element rather than a child.

### The three kinds

- `"html"` — CSS selectors, as above.
- `"json"` — `{"root": "data.lifts", "name": "name", "status": "status", "open": [...], "closed": [...], "kind": "type"}`.
- `"text"` — `{"pattern": "regex with (?P<name>…) and (?P<status>…)", "flags": "m"}`.

In a JSON rule `name`, `status` and `kind` are **dotted paths** (`popup.title`, `name.ja`), and
`root` may contain a `[*]` wildcard that flattens a list of lists —
`Resorts.0.MountainAreas[*].Lifts` reads a feed split into per-area arrays.

A status word list may be accompanied by `"unknown": ["prévision", "pending", "準備中"]`. Those are
checked **first**: a planned opening is neither open nor closed, and without the list a class name
like `thy_openingIcon-pending` matches `open` inside `opening`.

### The operator's timestamp

`"updated"` names where the last-update stamp lives. For JSON it is a dotted path
(`"updated": "meta.lastUpdate"`); for HTML an object with a selector and a regex
(`"updated": {"selector": "#last-update", "pattern": "\\d{2}\\.\\d{2}\\.\\d{4}[^<]*"}`).

### Two or more pages

Some resorts publish lifts and pistes separately: add `"pistes_url"` and give `extract.pistes` its
own `rows`.

Others split one report across tabs: `"lifts_urls": ["https://…?tab=1", "https://…?tab=2"]` applies
the same lift rule to every page and concatenates the rows — Zermatt publishes five area tabs, and
reading one would report a fifth of the resort.

### When the page is not the data

Four more kinds cover operators that hide their report behind their own plumbing:

| `kind` | Use when | Key fields |
| --- | --- | --- |
| `json_html` | The endpoint answers JSON whose payload is an HTML string | `html_root` (`data.details`) |
| `join` | Name and state sit in two documents, linked by an id | `join.left`, `join.right`, each with `url`, `root`, `id`, and `name` / `status` |
| `parts` | One resort, several operators with unrelated sources | `parts: [ … ]`, each part a source of its own |
| `browser` | The page is behind a firewall or only fills after JavaScript | `wait_for` (selector), `scroll` |

A `join` rule filters the merged rows with `extract.lifts.kind` / `extract.pistes.kind`, a list of
the type values to keep (`["LIFT"]`, `["TRAIL"]`).

To drop rows by a marker instead of a name, use `"skip_filter": {"TrailIcon": ["Park", "Snowshoe"],
"Glades": ["Yes"]}` — a row matching any listed value is discarded. Blue Mountain tags its terrain
parks, snowshoe routes and glades that way while the operator counts 43 trails and the feed holds
64; a whitelist on the difficulty would lose rows the day the operator adds a word.

A plain JSON rule can filter too: `"filter": {"trailType": ["DOWNHILL_SKIING"]}` keeps only rows
whose field holds one of the listed values. Feeds habitually mix pistes, ski routes, snowparks and
attractions into one array, and without a filter they all arrive as pistes. With two fields both
have to match — `{"type": ["lift"], "timeofyear": ["winter"]}` for a feed that repeats every lift
once per season. To drop rows instead of keeping them, use `"skip": "Mid-Way Station|Cirque Sled"`,
a case-insensitive regex on the row name; some feeds list mid stations, sleds and uphill routes
beside real lifts. `"region": "MountainAreaName"` copies a field into the lift's area name.

`"pistes_urls": ["…", "…"]` is the piste counterpart of `lifts_urls`, for a table paginated across
several pages.

A source that closes every lift outside operating hours may set `"zero_open_ok": true`; otherwise
the evening report looks like the collapse the plausibility check rejects.

A resort that publishes pistes without lifts — Loveland's trail report has no lift table at all —
sets `"allow_no_lifts": true` and ships a piste-only report.

A third element in a field spec is a regex extraction: `["img.img_type", "@src",
"image/type/([A-Z_]+)\\.svg"]` reads the attribute and keeps group 1. Lumiplan and Lumiplay boards
carry the lift type and the piste colour only in the icon filename — `image/type/CHAIRLIFT.svg`,
`image/type/DOWNHILL_SKIING_RED.svg` — and without this the report has no lift type and no piste
difficulty at all.

Two smaller switches:

- `"method": "POST"` with `"body": { … }` sends a JSON body — Serre-Chevalier's widget answers only a
  POST, and its `filterBy` is a JSON string inside the JSON.
- Under `extract.lifts`, `"context": {"within": "div.block", "contains": "lifts"}` keeps only rows
  whose block announces them, for pages that separate lifts from pistes with a heading instead of a
  different class. Add `"selector"` when the heading is a sibling before the block.

### Status words

List the resort's own words first. The engine falls back to a general vocabulary (open/closed/
geöffnet/geschlossen/yes/no/…), but it does not know "Betrieb" or "滑走可" unless you say so.

Prefer a selector that contains **only** the status. If you read a cell that also holds opening
hours or a note like "opens 12/15", a planned opening can be mistaken for an open lift.

## Testing

```sh
cd /Users/jo/CodingProjects/snowexplorer-status
.venv/bin/python scraper/build.py --only <id>
```

Prints the finished document as JSON plus one line:

```
OK   kitzbuehel: 12/54 lifts, 89 pistes
```

`REJECT` means the extraction looks wrong — no lifts, all `unknown`, a collapse to zero open, or
half the previous count. `FAIL` means the fetch failed. Iterate until you see `OK` with real lift
names and a plausible open/closed split.

Check the names yourself in the output: a row that captures a header, a menu entry or the page
title is a broken selector even when the count looks fine.

## When a page cannot be read

Do not write a file with invented selectors. Report it with the reason: JavaScript-only without an
accessible endpoint, image-only, geo-blocked, login wall. A missing resort is honest; a wrong one
shows a skier a closed lift that is open.

Note whether the page renders client-side: if `curl` returns a shell with no names, look in the HTML
for embedded JSON (`__NEXT_DATA__`, `window.__INITIAL_STATE__`, `application/ld+json`) or an XHR
endpoint and use `kind: "json"`.

## Report back

Per resort: number of lifts, number of pistes, open/closed/unknown split, whether it was HTML or a
JSON API, and anything the engine could not express.
