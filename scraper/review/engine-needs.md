# Was die Engine noch braucht

Gesammelt aus den Wellen, in denen Agenten Quellen gebaut haben. Jeder Punkt ist eine
Fähigkeit, die mehr als eine Quelle freischaltet — nicht der Sonderfall eines einzelnen Gebiets.

## 1. `mqtt` — DigiSnow

Die französischen DigiSnow-Gebiete veröffentlichen ihre Lift- und Pistenzettel **nur** über
MQTT-over-WebSocket, nicht über HTTP. Drei Quellen sind daran gescheitert, eine vierte
(`espace-lumiere`) hat deshalb nur die Hälfte ihres Gebiets abgedeckt.

- Endpunkt: `wss://wss.mqtt.digibox.app:443/mqtt` (bei Pra Loup: `wss://mqtt.digibox.app`)
- Topics: `poulpe/DigiSnow/<station>/assets/all` (die Tabelle), `.../lastUpdate/assets`,
  `config/station/all`, `stats/estate/all`
- REST daneben liefert nur Styling und Karten-Pins: `/v1/widget/widgetversion`,
  `/v1/widget/config/{service}/{id}/{origin}`, `/v1/widget-map/1`
- Betroffen: Ax 3 Domaines, Châtel/Espace Liberté, Pra Loup (Espace Lumière), La Norma

Ein `kind: "mqtt"` mit Station, Topic und JSON-Pfaden würde die ganze Familie auf einmal
abdecken — das ist der größte einzelne Hebel, den die Wellen zutage gebracht haben.

## 2. Shadow-DOM im Browser-Modus

`browser.render()` gibt `page.content()` zurück, und das serialisiert nur das Light-DOM.
Die DigiSnow-Widgets rendern in einen offenen Shadow Root, also ist der gerenderte Text da,
aber unerreichbar.

- Beispiel: `https://www.ax.ski/fr/ouverture-pistes` — 21 Lifte und 45 Pisten im
  Shadow Root von `<widget-digisnow-ski-area station="ax-ski">`, im zurückgegebenen HTML
  kein einziger Liftname
- Ein Modus, der `element.shadowRoot.textContent` oder Playwrights `aria_snapshot` liefert,
  macht daraus lesbaren Text

## 3. gzip in `fetch()`

`web-api.yukiyama.biz` (Niseko United) liefert gzip-kodierte Antworten auch an Clients, die
kein `Accept-Encoding: gzip` geschickt haben. Der Build bricht dann mit einem JSON-Fehler ab.

Der Agent hat es über eine andere Query-Reihenfolge umgangen (anderer Cache-Key, identische
Antwort) — das ist eine Falle, kein Fix. Eine Zeile Dekompression in `fetch()` nimmt die
Fragilität raus.

## 4. `updated` mit eigenem Zeitformat — erledigt

`normalise_timestamp()` kannte nur ISO und eine kurze Liste europäischer Formate. Die
Lumiplan-Bulletins stempeln `Mis à jour du 13/12/2026 à 23:25`, US-Boards
`Sunday, December 13th, 2026 at 4:01pm`, deutsche `Letztes Update: 14. Dezember 2026, 3.02 Uhr`,
andalusische `dg., 13/12/2026 - 09:37`. Der Selektor stimmte, der Wert fiel trotzdem auf `null`.

Behoben in `scraper/build.py`: Wochentagsnamen in fünf Sprachen, das „Letztes Update" vor dem
Wochentag, fremde Monatsnamen (denn `%B` kennt nur englische) und das angeklebte `pm`. Vier
Quellen tragen seither ein echtes Datum: `kaunertaler-gletscher`, `belalp`, `ordino-arcalis`,
`lermoos-grubigstein`.

**Zwei Formate bleiben offen**, beide Einzelfälle: `mt-seymour` schreibt
`Sun Dec 13 @ 12:58pm` (Wochentag vor dem Datum, `@`), `camelback-mountain-resort`
`10:15am 11/05/2026` (Uhrzeit vor dem Datum). Für zwei Boards lohnt keine Sonderregel; kommt
ein drittes mit demselben Muster, gehört sie hinein.

## 4a. Ein Zeitstempel, der nicht existiert, ist besser als keiner

Von 319 Berichten tragen 83 einen Betreiber-Zeitstempel. Die anderen 236 sind nicht alle ein
Engine-Fehler: viele Betreiber veröffentlichen schlicht kein Datum. Wo eines steht und nicht
gelesen wird, ist der Selektor meist gar nicht erst eingebaut — der Agent hat ihn dokumentiert
und `engine_needs` gemeldet, statt eine Regel zu schreiben, die `null` liefert. Diese Selektoren
nachzuziehen ist die nächste Fleißarbeit, keine Engine-Frage.


## 5. `skip_filter` für `join`-Zeilen

Bei `kind: "join"` lassen sich Zeilen nur über `kind` filtern. Laax führt acht Snowparks in
derselben Liste wie die Pisten (`slopeCategory: "snowpark"`), und es gibt keinen Weg, sie
beim Join wegzuwerfen.

## 6. `region` aus HTML-Regeln

Die japanischen Statusseiten taggen jede Zeile mit ihrem Teilgebiet
(`li.liftArea_node`), aber HTML-Regeln können kein `region` setzen. Als `kind` gelesen würde
es den Lifttyp überschreiben, also bleibt die Information draußen.

## 7. Ein Gebiet ohne Tabelle ist nicht dasselbe wie ein Gebiet ohne Lifte

Aramón (Formigal, Candanchú-Nachbar) veröffentlicht bei geschlossener Station eine Seite ohne
Lift- und Pistentabelle — nur „Estación cerrada" und ein Datum. Die Tabelle erscheint erst,
wenn geöffnet ist. Die einzige Tabelle mit Zeilen ist der Reiter „Previsión de fin de semana",
und der ist eine veraltete Planung: Er hätte 12 von 22 Liften als offen gemeldet, während der
Betreiber die Station geschlossen hat.

Die Engine kennt nur „keine Zeilen gelesen" und behandelt das je nach `allow_no_lifts` als
Fehler oder als leeren Bericht. Was fehlt, ist eine Regel für eine Gebietsebene: Wenn ein
Element mit einem Schließwort vorhanden ist und die Tabellen fehlen, sind alle bekannten
Anlagen zu. Das ist kein Sonderfall von Formigal — es ist das Muster jeder Station zwischen
Saisons.

## 8. Schwierigkeit aus einer Abschnittsüberschrift

Gunstock listet die Pisten in Abschnitten (Easier / More Difficult / Most Difficult / Expert
Only / Terrain Park), und die Schwierigkeit steht nur in der Überschrift, nie in der Zeile.
HTML-Regeln können keine Überschrift in ein Feld der folgenden Zeilen erben, also bleibt
`kind` bei allen Pisten leer.

Dasselbe Muster haben andere Betreiber mit Tabellen pro Kategorie. Eine Regel „Feld aus der
nächstgelegenen vorherigen Überschrift" würde es für alle lösen.

## Ausfälle ohne Engine-Bedarf

Diese fünf Gebiete haben keine Statusseite, die man lesen könnte — daran ändert keine
Engine-Fähigkeit etwas:

| Gebiet | Grund |
|---|---|
| Oi-Qaragai | Status nur in der eigenen App (`kz.qaragai`), Web zeigt ausschließlich Webcams |
| Ski Tatyr | Zwei Schlepplifte, Kommunikation über WhatsApp und Instagram, keine Website mit DNS |
| Plai (Ukraine) | Betreiber veröffentlicht nur Schneehöhe und eine Karte ohne Statusfeld |
| Espace Liberté | DigiSnow/MQTT (siehe Punkt 1) |
| Ax 3 Domaines | DigiSnow/MQTT (siehe Punkt 1) |
| Chamrousse | DigiSnow/MQTT (siehe Punkt 1) — fünfte Station dieser Art |
| Formigal | Station geschlossen, Betreiber veröffentlicht dann keine Tabelle (siehe Punkt 7) |
| Skilift Kapellenberg | Ein einzelner Schlepplift in Sankt Englmar, Bayern — keine Statusseite, nur eine Schneetelefon-Nummer. Die Koordinaten in der Ziel-Liste (Tirol) waren falsch, der Eintrag stammt aus dem Bundle |
