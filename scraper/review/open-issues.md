# Offene Punkte

## Drei Quellen fallen nachts auf null offene Lifte, und der Wächter hält den alten Stand

`les-trois-vallees`, `steamboat-ski-resort` und `sugarloaf` enden jeden Lauf mit
`REJECT … open lifts fell from N to 0 — keeping the previous file`. Der Wächter tut das
Richtige: Er behält den letzten plausiblen Bericht, statt einen Nullstand zu veröffentlichen,
der auch ein kaputter Selektor sein könnte.

Nachgesehen, indem der alte Bericht beiseitegelegt und neu gebaut wurde:

| Quelle | Lifte | Pisten | Befund |
|---|---|---|---|
| `les-trois-vallees` | 0 offen, 50 zu, 108 unbekannt von 158 | 0 offen, 158 zu, 225 unbekannt von 383 | in sich stimmig — nach Mitternacht korrekt |
| `steamboat-ski-resort` | 0 offen, 12 zu, 12 unbekannt von 24 | **24 offen**, 160 zu von 184 | widersprüchlich |
| `sugarloaf` | 0 offen, 11 zu, 4 unbekannt von 15 | **10 offen**, 164 zu von 176 | widersprüchlich |

Bei Steamboat und Sugarloaf liegt der Widerspruch **im Betreiber-Feed selbst**: Der
mtnpowder-Feed für Steamboat führt alle 24 Lifte als `closed` oder `scheduled` und
gleichzeitig 23 Pisten als `open`. Die Quelle liest beide Felder korrekt, der Betreiber
veröffentlicht einen Zwischenstand (Lifte noch nicht freigegeben, Pistenstatus vom Vortag).

Deshalb ist `zero_open_ok` hier **nicht** die Lösung: Es würde echte Ausfälle durchlassen,
nur um einen Nullstand zu erlauben, der in zwei von drei Fällen falsch ist.

Zu tun, wenn es stört: Beim Bauen prüfen, ob Lifte und Pisten sich widersprechen (0 offene
Lifte bei mehr als 0 offenen Pisten), und in dem Fall den alten Bericht behalten — das ist
genau, was der Wächter schon tut. Die drei Quellen brauchen keinen Fix, sie brauchen einen
Betreiber, der seine beiden Listen gleichzeitig aktualisiert.

## Vier Quellen liefern auf dem Runner „no lifts extracted", lokal aber sauber

`bolton-valley`, `gunstock-recreation-area`, `jay-peak` und `kagura` enden in der Action mit
`REJECT … no lifts extracted`. Lokal baut dieselbe Regel alle vier ohne Fehler:

| Quelle | lokal |
|---|---|
| `bolton-valley` | 2/6 Lifte, 71 Pisten |
| `gunstock-recreation-area` | 0/8 Lifte, 55 Pisten |
| `jay-peak` | 0/9 Lifte, 95 Pisten |
| `kagura` | 0/16 Lifte, 29 Pisten |

Der Runner bekommt also eine leere oder andere Antwort — Bot-Schutz, Geo-Blocking oder
Ratenbegrenzung. Der Wächter behält bei den drei alten Quellen den letzten Bericht; `gunstock`
ist neu und hat deshalb noch keinen.

`kind: "browser"` ist hier **keine** Lösung: Playwright bricht auf `bolton-valley` mit
`ERR_HTTP2_PROTOCOL_ERROR` ab, bevor die Seite überhaupt geladen ist. Der Browser-Modus hilft
gegen Cloudflare und JavaScript, nicht gegen einen Server, der HTTP/2 von Chromium nicht mag.

Sauber wäre ein Retry in der Engine, wenn eine Seite **null Zeilen** liefert statt zu werfen —
das trifft auch die Timeout-Kandidaten. Bis dahin bleiben die vier beim Wächter-Verhalten.

## Zwei Quellen antworten dem Runner mit 403

`belvedere-col-rodella-passo-pordoi` und `killington-resort`. Beim Belvedere ist es ärgerlich:
Der Agent hat die Cloudflare-Sperre der normalen Seite über den `/widgets/`-Pfad umgangen, und
das funktioniert lokal — auf dem Runner greift die Sperre trotzdem. `loveland` ist der bekannte
dritte Fall.

## Acht Quellen laufen in einen Timeout

`campo-felice`, `forni-di-sopra`, `piancavallo`, `sappada`, `tarvisio`, `zoncolan` (alle
Friaul) plus zwei weitere. Der Retry mit drei Sekunden Pause reicht nicht; lokal antworten
dieselben Seiten in zwei Sekunden. Das ist die Runner-Netzstrecke, nicht die Quelle.

## `loveland` antwortet aus Deutschland mit 403

Bekannt und unverändert: Die Seite blockt deutsche IPs. Nur der US-Runner der Action liest
sie. Lokal bleibt der letzte Bericht stehen.

## OSM-IDs der drei neuen DigiSnow-Quellen sind nicht unabhängig geprüft

`ax-3-domaines`, `espace-liberte` und `pra-loup-1600` haben ihre `osmIDs` aus der eigenen
Lückenliste per Namensabgleich bekommen, nicht aus einem OSM-Lookup. Für die Zuordnung in
der App reicht das, für eine Aussage über die Fläche nicht.
