# Bestandsaufnahme — Stand 14. Dezember 2026

Diese Prüfung beantwortet vier Fragen: Was ist abgedeckt, was ist kaputt, wie oft aktualisiert es sich,
und was kostet es. Sie ist bewusst gegen den echten Zustand gemessen und nicht aus dem Gedächtnis
geschrieben; jede Zahl unten stammt aus einem Lauf gegen das Repo, das Bundle oder den App-Code.

Die Zahl „172 Gebietsberichte" aus dem Auftrag ist veraltet. Sie stammt aus der Zeit vor den Wellen
vier bis zehn. Der heutige Stand ist **373 Quellen und 372 Berichte**.

---

## 1. Abdeckung

| Größe | Wert |
| --- | --- |
| Quellen im Repo | 373 |
| Berichte auf Platte (`v1/*.json`) | 372 |
| Berichte im veröffentlichten Bundle | 319 (Stand 02:41 UTC, veraltet) |
| Lifte in den Berichten | 8.398 |
| Pisten in den Berichten | 23.197 |
| Berichte mit Betreiber-Zeitstempel | 105 von 372 |
| Länder | 30 |

Der Unterschied zwischen 372 und 319 ist kein Fehler in den Daten, sondern ein hängender Lauf: Das
Bundle wurde zuletzt um 02:41 UTC geschrieben, danach kamen 53 Berichte dazu. Ein Lauf ist gerade
unterwegs, um das nachzuziehen.

**Verteilung nach Ländern** (Berichte, nicht Gebiete):

Frankreich 70 · USA 63 · Österreich 55 · Italien 47 · Schweiz 29 · Kanada 16 · Schweden 13 ·
Norwegen 9 · Tschechien 9 · Japan 8 · Deutschland 7 · Spanien 6 · Finnland 5 · Slowakei 4 ·
Polen 4 · Georgien 3 · Australien 3 · Andorra 3 · Bulgarien 2 · Argentinien 2 · Türkei 2 ·
Großbritannien 2 · Rumänien 2 · Neuseeland 2 · Ukraine 1 · Bosnien 1 · Serbien 1 · Slowenien 1 ·
Chile 1 · Libanon 1

**Verteilung nach Quellart:**

| Art | Anzahl | Bedeutung |
| --- | --- | --- |
| `html` | 217 | serverseitiges HTML, der Normalfall |
| `json` | 69 | offene Betreiber-API |
| `parts` | 32 | mehrere Betreiber oder Tabs in einer Datei |
| `text` | 23 | Markdown- oder Textboard |
| `browser` | 17 | Playwright, weil Firewall oder JavaScript |
| `mqtt` | 8 | DigiSnow, Status nur auf einem Topic |
| `json_html` | 4 | JSON mit HTML-String darin |
| `join` | 2 | Name und Status in zwei Dokumenten |

**Die Lücke zur Queue:** 570 Gebiete mit mindestens zehn kartierten Liften stehen in der Warteschlange.
183 davon haben eine Quelle. 387 nicht. Das ist die Zahl, die den Fortschritt beschreibt — nicht die
Anzahl der Dateien.

---

## 2. Erreicht der Status die App?

Das ist die wichtigste Frage, und sie hat eine eigene Messung gebraucht. Die App ordnet einen Bericht
einem Resort über einen Hash der OSM-ID zu (`SHA256("resort-<osmID>")`). Ein Bericht mit einer OSM-ID,
die das App-Bundle nicht kennt, landet nirgends — er sieht auf dem Gerät exakt aus wie ein Gebiet ohne
Quelle.

| | Anzahl |
| --- | --- |
| Berichte gesamt | 372 |
| erreichen ein App-Resort über die OSM-ID | **357 (96 %)** |
| OSM-ID im App-Bundle unbekannt | 6 |
| Bericht ohne jede OSM-ID | 9 |

**Die neun ohne OSM-ID:** `big-white`, `bolton-valley`, `jay-peak`, `lookout-pass`, `mount-washington`,
`niseko-grand-hirafu`, `niseko-united`, `nozawa-onsen`, `valle-nevado`.

**Die sechs mit unbekannter OSM-ID:** `domaine-skiable-chamrousse`, `laax`, `palisades-tahoe-olympic-valley`,
`ski-arlberg-2`, `skiliftkarussell-winterberg`, `skimore-kongsberg`. Bei vier davon findet sich das
Resort über den Namen im App-Bundle, nur unter einer anderen OSM-ID — Chamrousse etwa steht dort als
`relation/8763133`, der Bericht führt `way/121493889`.

Das ist ein behebbarer Fehler, kein Datenproblem: Die OSM-ID in der Quelle muss die sein, die das
App-Bundle benutzt. Ein Abgleich beim Bauen könnte das erzwingen.

---

## 3. Fehler

### 3.1 Zwei Berichte dekodieren in der App nicht

`loveland` und `lyzarsky-vlek-popelka` werfen beim Dekodieren `LiftStatusError.empty`. Ursache ist
`LiftStatusDocument.decode`, Zeile 123:

```swift
guard !document.lifts.isEmpty else { throw LiftStatusError.empty }
```

Beide Berichte enthalten Pisten, aber keine Lifte — bei Loveland 96 Pisten, bei Popelka 4. Die Regel
verwirft damit einen Bericht, der brauchbare Daten hat. 100 Pisten gehen verloren, weil die Liftliste
leer ist.

Nachgemessen mit dem echten App-Dekoder gegen das echte Bundle: **317 von 319 dekodieren, 2 nicht.**

### 3.2 Der Lauf scheitert an einem Konflikt, den `-X ours` nicht löst

Drei Läufe sind an derselben Stelle gescheitert: `CONFLICT (modify/delete)` für eine Datei, die
upstream gelöscht wurde, während der Runner sie noch im Checkout hatte. `-X ours` löst diesen
Konflikttyp grundsätzlich nicht. Der Push-Schritt räumt solche Dateien jetzt vor dem Merge weg.

### 3.3 Zwei Zeitstempel-Formate bleiben offen

Mt Seymour (`Sun Dec 13 @ 12:58pm`, Wochentag vor Datum mit `@`) und Cascade (`10:15am 11/05/2026`,
Uhrzeit zuerst) werden nicht erkannt. Beide Berichte existieren, tragen aber keinen Betreiber-Zeitstempel.

### 3.4 Zwölf Quellen erreicht der Runner nicht

Vier antworten mit „no lifts extracted", obwohl sie lokal sauber bauen (bolton-valley, gunstock, jay-peak,
kagura). Zwei antworten mit 403 (belvedere, killington), sechs laufen in einen Timeout (campo-felice,
forni-di-sopra, piancavallo, sappada, tarvisio, zoncolan). Dokumentiert in `scraper/review/open-issues.md`.

### 3.5 Gebiete ohne öffentliche Quelle

Elf Gebiete haben keine Quelle, weil der Betreiber nichts Öffentliches veröffentlicht — nicht, weil
die Recherche zu kurz war:

Oi-Qaragai (Status nur in der eigenen App) · Ski Tatyr (nur Instagram und WhatsApp, zwei Schlepplifte) ·
Yellowstone Club (privat, öffentliche Seite hat null Zeilen) · Auron (Calameo-Flipbook, vermutlich
Bild) · Puigmal 2900 (2023 endgültig geschlossen, Lifte demontiert) · Artouste (nur Zähler) ·
Caviahue (Wix-Login) · Fortress Mountain (stillgelegt) · Los Penitentes (Instagram) ·
Massif des Brasses (Cloudflare Turnstile) · Dvorišta-Jahorina

---

## 4. LiftRadar

LiftRadar liegt weiterhin als Snapshot im App-Bundle unter `Resources/liftstatus/v1/`, mit
Länderpräfix im Dateinamen (`ch-saas-fee.json`, `it-monte-cimone.json`). Die neuen Berichte aus dem
Status-Repo liegen daneben und tragen kein Präfix.

**Die Verbindung funktioniert über die OSM-ID, nicht über den Dateinamen.** Beim Start lädt
`LiftStatusStore` zuerst die gebündelten LiftRadar-Dateien, dann das Remote-Bundle, und ordnet beide
über `resortID(forOSM:)` zu. Bei zwei Berichten für dasselbe Resort gewinnt der mit dem höheren
`detailScore`, also der mit mehr Liften und Pisten. Dateireihenfolge entscheidet nichts.

Praktisch heißt das: Wo unser Bericht mehr Lifte kennt als LiftRadar, ersetzt er ihn. Wo LiftRadar
mehr kennt, bleibt LiftRadar stehen. Das ist die gewünschte Regel und sie ist im Code als Kommentar
festgehalten.

**Die Lizenzpflicht bleibt bestehen.** LiftRadar ist CC BY 4.0 und verlangt die Nennung
„LiftRadar (liftradar.eu)" im Info-Screen. Solange gebündelte LiftRadar-Daten mitgeliefert werden,
muss diese Nennung drin bleiben.

---

## 5. Aktualisierung

| | |
| --- | --- |
| Zeitplan | 3× täglich, 07:20 / 08:40 / 12:40 UTC (08:20 / 09:40 / 13:40 CET) |
| Laufzeit ein Job | etwa 45 Minuten bei 357 Quellen |
| Laufzeit zwei Jobs | `browser` 8 Minuten, `refresh` läuft parallel |
| Gültigkeit eines Berichts | Betriebstag + 7 Tage (`validUntil`) |
| Anzeige | Berichte älter als der heutige Tag bekommen „Gemeldet am" statt eines Live-Eindrucks |

Seit heute läuft der Refresh in zwei parallelen Jobs: `refresh` nimmt alles außer den Browser-Quellen
und schreibt Index und Bundle, `browser` nimmt die 17 gerenderten Quellen. Der Grund war nicht die
Laufzeit der Browser-Renders — die teilen sich inzwischen ein Chromium — sondern die 32 `parts`-Quellen,
die eine Seite pro Teil holen (Abetone allein 44), und sechs Friaul-Boards, die zweimal pro Lauf in
einen 30-Sekunden-Timeout laufen.

**Was noch nicht bewiesen ist:** Der Split hat den ersten Lauf noch nicht vollständig absolviert. Der
`browser`-Job war grün, der `refresh`-Job lief zum Zeitpunkt dieser Aufnahme noch.

---

## 6. Kosten

| Posten | Kosten |
| --- | --- |
| GitHub Actions | **0 €** — das Repo ist öffentlich, damit sind die Minuten unbegrenzt |
| Server | keine — es läuft auf GitHubs Runnern |
| APIs | keine — alle Quellen sind offene Betreiber-Seiten |
| Schlüssel, Tokens | keine im Repo, keine in der App |
| LiftRadar | 0 €, aber Nennungspflicht (CC BY 4.0) |
| Traffic | ~3,4 MB pro Bundle-Abruf, gecacht, bei App-Start einmal |

Die laufenden Kosten sind null Euro. Der Preis ist ein anderer: **373 Betreiber-Seiten können sich
jederzeit ändern.** Jede Quelle ist eine Wette darauf, dass der Betreiber sein HTML beibehält. Das ist
kein finanzielles Risiko, sondern ein Wartungsrisiko, und es wächst linear mit der Anzahl der Quellen.

---

## 7. Was in der App wirklich passiert — und was nicht geprüft ist

**Geprüft, und zwar zweistufig:**

*Stufe 1 — der Dekoder.* Das veröffentlichte Bundle, gelesen mit dem echten App-Dekoder und den echten
App-Modellen. Ergebnis: 317 von 319 Berichten kommen an, 7.815 Lifte, davon 6.819 mit einem echten
Status (87 %). Die Hash-Zuordnung zu Resort-IDs funktioniert.

*Stufe 2 — der Build.* `xcodebuild` gegen ein iPhone 17 Pro: **BUILD SUCCEEDED**. Das gebaute
`SkiExplorer.app` enthält 760 Statusdateien mit 5,3 MB: **759 LiftRadar-Berichte** mit Länderpräfix
(`at-skicircus-saalbach`, `ad-grandvalira`, `ch-laax` …) und **eine eigene** (`damuels-mellau.json`,
aus Welle zehn).

Das ist die eigentlich relevante Zahl für die Abdeckung: Die App trägt bereits 759 gebündelte
LiftRadar-Berichte. Die 372 aus dem Status-Repo kommen zur Laufzeit dazu und ersetzen einen
LiftRadar-Bericht nur, wenn sie mehr Lifte und Pisten kennen.

**Die Überschneidung, gemessen über die OSM-ID:**

| | |
| --- | --- |
| LiftRadar im App-Bundle | 972 OSM-IDs aus 760 Dateien |
| eigenes Repo | 366 OSM-IDs aus 372 Dateien |
| Überschneidung | 179 |
| **nur eigene, also neu für die App** | **187** |
| Bei Überschneidung: eigene Daten besser | 83 |
| Bei Überschneidung: LiftRadar besser | 38 |
| Gleichstand | 58 |

Von 372 Berichten sind also **187 wirklich neu** und bei den 179 Überschneidungen gewinnen die eigenen
in 83 Fällen. Ein Beispiel für den Unterschied: `relation/5731035` hat im eigenen Bericht 30 Lifte und
86 Pisten, bei LiftRadar 15 Lifte und 47. Umgekehrt hat `way/341994404` bei LiftRadar 49 Lifte und 66
Pisten gegen 15 und 11 im eigenen Bericht — dort bleibt LiftRadar zu Recht stehen.

Der Netto-Gewinn ist damit etwa 270 Gebiete, nicht 372. Das ist immer noch mehr als eine Verdopplung
der Detailtiefe, aber es ist die ehrliche Zahl.


**Nicht geprüft:** Ein Blick auf den Simulator oder das Gerät. Die Aussage „die Daten kommen im Modell
an" ist belegt, die Aussage „das Blatt zeigt sie an und der Filter reagiert" ist es nicht. Dafür fehlt
ein Screenshot nach dem Start.


---

## 8. Empfehlung für die Reihenfolge

Vor jeder weiteren Welle, in dieser Ordnung:

1. **Die 15 Berichte ohne passende OSM-ID reparieren.** Sie sind gebaut, veröffentlicht und für den
   Nutzer unsichtbar. Das ist der billigste Gewinn: neun fehlende IDs eintragen, sechs korrigieren.
2. **`LiftStatusError.empty` entschärfen.** Ein Bericht mit Pisten und ohne Lifte ist kein leerer
   Bericht. 100 Pisten liegen deswegen brach.
3. **Die 54 fehlenden Berichte ins Bundle bringen** — dafür läuft gerade ein Job.
4. **Erst dann neue Gebiete.** Solange 15 von 372 Berichten die App nicht erreichen, ist jede neue
   Quelle zu einem Viertel Arbeit an einer Datei, die niemand sieht.
