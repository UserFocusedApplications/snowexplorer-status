# Prüfwellen

Eine Welle prüft bestehende Quellen gegen die echte Betreiber-Seite. Sie sucht keine neuen
Gebiete und ändert `build.py` nicht — sie stellt fest, ob eine Quelle noch das wiedergibt, was
der Betreiber gerade veröffentlicht.

## Auftrag

`scraper/review/groups.json` teilt alle Quellen in Vierergruppen. Jeder Prüfagent bekommt eine
Gruppe und arbeitet sie vollständig ab. Für jede Quelle:

1. **Bauen.** `.venv/bin/python scraper/build.py --only <id> --check`. `--check` schreibt keine
   `v1`-Datei; die Quelle selbst bleibt unangetastet.
2. **Seite selbst lesen.** Öffne die `url` aus der Quelldatei und sieh nach, was dort steht. Ein
   grüner Build beweist nur, dass der Selektor Zeilen findet — nicht, dass es die richtigen sind.
3. **Zahlen vergleichen.** Anzahl Lifte, Anzahl Pisten, offene Lifte. Nennt die Seite ihre eigenen
   Zähler ("3/52 offen", "12 von 26"), müssen sie zu dem passen, was der Build ausgibt. Weicht es
   ab, ist das ein Befund.
4. **Namen ansehen.** Zwei bis drei Liftnamen aus dem Build gegen die Seite prüfen. Stehen dort
   Menüpunkte, Überschriften, Schneehöhen oder Datumsangaben, ist der Selektor zu weit.
5. **Plausibilität.** Abends sind viele Gebiete zu — das ist richtig, kein Fehler. Falsch wäre ein
   Status, der zur Uhrzeit nicht passt (alles offen um Mitternacht, alles zu um 11 Uhr).

## Bericht

Schreibe `scraper/review/report-<gruppe>.json`:

```json
{
  "group": "0",
  "checkedAt": "2026-12-13T21:05:00Z",
  "results": [
    {
      "id": "zieleniec",
      "build": "OK zieleniec: 19/31 lifts, 47 pistes",
      "page": "200, 88 kB",
      "verdict": "ok",
      "issues": []
    }
  ]
}
```

`verdict` ist genau einer von:

- `ok` — Build läuft, Zahlen und Namen stimmen mit der Seite.
- `numbers_differ` — Build läuft, aber Lifte/Pisten/offene weichen von der Betreiberangabe ab.
  Schreib die beiden Zahlen in `issues`.
- `broken` — Build scheitert, oder der Selektor liest Menüs, Überschriften oder Fremdzeilen.
- `unreachable` — die Seite antwortet nicht (Timeout, 403, Bot-Sperre). Das ist kein Fehler der
  Quelle; schreib den HTTP-Code hin.

## Was du nicht tust

- Keine Quelldatei ändern. Wenn ein Selektor offensichtlich falsch ist, beschreib im Bericht, was
  du gesehen hast — die Korrektur entscheidet die Zentrale, weil mehrere Quellen dieselbe Engine
  teilen.
- Keine Zahlen schätzen. Wenn die Seite keinen Zähler nennt und die Zeilen nicht eindeutig zählbar
  sind, steht das als `issues`-Eintrag im Bericht, nicht als geratene Zahl.
- Kein `git commit`, kein `git push`.
