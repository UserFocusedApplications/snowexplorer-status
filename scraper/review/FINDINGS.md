# Was die Prüfwelle gefunden hat

169 Quellen gegen ihre Betreiber-Seite geprüft. 94 stimmten, 68 wichen in den Zahlen ab, 5 waren
kaputt, 2 nicht erreichbar. Die Einzelberichte liegen als `report-<gruppe>.json` daneben; hier
stehen die Ursachen, weil sie sich wiederholen.

## Kaputt, ohne dass ein Build scheiterte

Der Selektor lief in allen fünf Fällen — er las nur das Falsche. Das ist der Grund, warum eine
grüne Build-Ausgabe nichts beweist.

- **les-gets-morzine** — `status open` stand in der unknown-Liste, und die Engine prüft unknown
  zuerst. Jeder offene Lift wurde unbekannt, die Quelle konnte nie einen offenen melden.
- **niseko-grand-hirafu** — `.p-status__course-status` gibt es nicht; der Zustand steckt als
  Klasse in `.p-status__course-state`.
- **nozawa-onsen** — der Zeilenselektor traf alle vier Tabellen der Seite, deshalb hießen die
  Lifte „1", „2", „19". Auf die beiden Statustabellen begrenzt bleiben 15.
- **flachau** — eine Rodelbahn und eine Zeitmessstrecke liefen als Pisten mit.
- **zermatt** — die Pistenliste entsteht erst im Browser; im HTML steht sie nur als escapte
  HTML-Zeichenkette in einem Script. `decode_escaped_html` kann das auflösen, ist aber noch nicht
  im html-Zweig verdrahtet.

## Die wiederkehrenden Zahlenabweichungen

**Vorhersage zählt der Betreiber als offen, wir nicht.** Bei rund zwanzig französischen Gebieten
trägt nach Betriebsschluss jede Zeile „Prévision", und der Betreiber rechnet sie in seinen Zähler.
Courchevel meldet dann 41 von 57 offen, wir 2. Das ist eine bewusste Entscheidung: ein geplanter
Lift fährt nicht. Wer die Betreiberzahl will, muss sie als solche kennzeichnen — nicht als offen.

**Fremdzeilen in der Pistenliste.** Snowparks, Rodelbahnen, Langlaufloipen, Fußwege, Glades und
Skiwanderwege stehen in denselben Tabellen wie die Pisten. Bei Tignes waren das 40 von 198 Zeilen,
bei Font-Romeu 40 von 87, bei Blue Mountain 21 von 64. `skip` löst das über den Namen,
`skip_filter` über ein Feldmerkmal (Blue Mountain taggt mit `TrailIcon`, `Glades`, `Touring`).

**Ein Lift, zwei Zeilen.** US-Feeds führen „Wild Blue Gondola Lower" und „Upper" getrennt
(Steamboat 24 statt 23), Deer Valley sogar eine Mittelstation. Der Betreiber zählt sie als eine
Anlage.

**Segmentierte Pisten.** Deer Valley und Stratton zerlegen eine Piste in (Lower)/(Mid)/(Upper),
was 234 statt 209 Zeilen ergibt.

**Der Betreiber widerspricht sich selbst.** Mehrfach: Killington zählt 99 Trails und listet 117,
Winter Park nennt 171 und führt 172, Saalbachs Kopfzähler sagt 64/73 während seine eigenen
Gruppenzähler 61/70 ergeben. Der Build folgt den Zeilen, nicht dem Zähler.

## Was daraus in die Engine ging

- `skip_filter` — Zeilen über ein Feldmerkmal verwerfen statt über den Namen.
- `skip` — war vorhanden, fehlte aber bei den Quellen, die es brauchen (Tignes, Font-Romeu,
  Sunday River, Stratton, Blue Mountain).
- `normalise_timestamp` — der App-Decoder akzeptiert nur `YYYY-MM-DDTHH:MM:SS±HH:MM`. Prosa
  („13. Dezember 2026, 21.14 Uhr"), Mikrosekunden und `-0700` ohne Doppelpunkt lehnt er ab, und im
  Bundle riss ein einziger solcher Wert alle 172 Berichte mit.
- `decode_escaped_html` — Seiten, die ihre Liste als escapte HTML-Zeichenkette ausliefern.
