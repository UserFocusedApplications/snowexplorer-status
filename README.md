# snowexplorer-status

Lift and piste status for the resorts whose own reports SnowExplorer reads itself, refreshed three
times a day by a scheduled job and published as JSON in this repository.

The app reads it from `https://raw.githubusercontent.com/UserFocusedApplications/snowexplorer-status/main/v1/`.

## Why a separate repository

A status file inside the app bundle only changes when a new build ships, which makes a daily
refresh impossible. Publishing here means the data updates without an App Store release, stays
versioned, and costs neither a server nor a token.

## What is here

| Path | Content |
| --- | --- |
| `v1/index.json` | Every resort with its current numbers and the file holding it |
| `v1/<id>.json` | One resort's report, in the same format the app already reads |
| `scraper/build.py` | Fetches each source, applies its rules, writes `v1/` |
| `scraper/sources/<id>.json` | One declarative rule file per resort |
| `.github/workflows/status.yml` | The schedule and the commit |

## The format

A report follows the app's own lift status document: `schemaVersion`, `resort` with its `osmIDs`,
`operatingDay`, `fetchedAt`, `validUntil`, `source`, `counts`, `lifts[]`, `pisteCounts`, `pistes[]`.
Each lift and piste carries an `id`, a `name`, a `status` (`open`, `closed`, `unknown`) and the
operator's `reportedAt`.

The app matches a report to a resort through `osmIDs` — a file without them is never shown.

## Adding a resort

Write `scraper/sources/<id>.json`. The engine knows nothing about individual resorts, so this is
a data file, not code:

```json
{
  "id": "jay-peak",
  "name": "Jay Peak",
  "scope": "Vermont, USA",
  "timezone": "America/New_York",
  "osmIDs": ["relation/123456"],
  "url": "https://digital.jaypeakresort.com/conditions/snow-report/printable-report/",
  "kind": "html",
  "extract": {
    "lifts": {
      "rows": "table tbody tr",
      "name": ["td:nth-child(1)", "text"],
      "status": ["td:nth-child(2)", "text"],
      "open": ["open", "operating"],
      "closed": ["closed", "not operating"]
    }
  }
}
```

`kind` is `html` (CSS selectors), `json` (a `root` path plus field names) or `text` (a regex with
`(?P<name>…)` and `(?P<status>…)`).

Test one source locally and see the document it produces:

```sh
python3 -m venv .venv && .venv/bin/pip install beautifulsoup4 lxml
.venv/bin/python scraper/build.py --only jay-peak
```

## What the build refuses

An extraction that yields no lifts, nothing but `unknown`, a collapse from several open lifts to
zero, or half the previous lift count is rejected and the previous file stays. A layout change
must not wipe a resort's status — the same rule the app applies to an operator that empties its
board after closing time.

## Licence and credit

Each report names the resort it came from as its source. The data belongs to the resorts; this
repository only reads their public reports and keeps them in a machine-readable shape. Do not
present it as official information — the resort's own site is always the last word.
