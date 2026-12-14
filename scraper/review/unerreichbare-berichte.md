# Berichte, die kein Resort in der App erreichen

Stand 14. Dezember 2026. Nach dem OSM-ID-Abgleich bleiben sechs Berichte übrig, die im
veröffentlichten Bundle stehen, aber kein Resort in der App treffen. Sie sind nicht kaputt —
sie zeigen auf Orte, die das App-Bundle nicht kennt.

Die Zuordnung läuft über `SHA256("resort-<osmID>")`. Ein Bericht ohne passende OSM-ID wird beim
Start zwar geladen, aber keinem Resort zugeordnet und ist damit unsichtbar.

## Vier ohne jede OSM-ID

Diese Quellen wurden ohne `osmIDs` geschrieben. Das ist ein Fehler in der Quelldatei, aber er lässt
sich nicht durch Eintragen einer ID beheben: Das App-Bundle führt für diese Gebiete keinen Eintrag.

| Bericht | Gebiet | Warum kein Ziel |
| --- | --- | --- |
| `niseko-grand-hirafu` | Niseko Grand Hirafu, Hokkaido | Der Suchindex (5.393 Resorts) enthält keinen Niseko-Eintrag — weder „Niseko", „Hirafu" noch „Annupuri" treffen. |
| `niseko-united` | Niseko United, Hokkaido | dito |
| `nozawa-onsen` | Nozawa Onsen, Nagano | kein Eintrag im Suchindex |
| `valle-nevado` | Valle Nevado, Chile | kein Eintrag im Suchindex |

## Zwei mit einer OSM-ID, die das Bundle nicht kennt

| Bericht | OSM-ID im Bericht | Was das App-Bundle stattdessen hat |
| --- | --- | --- |
| `palisades-tahoe-olympic-valley` | `relation/13336421` | `overview/us/palisades-tahoe` und `relation/6704136` (Palisades Tahoe Alpine Meadows). Olympic Valley ist der frühere Squaw-Valley-Teil; einen eigenen Eintrag gibt es nicht. Der Bericht `palisades-tahoe` deckt das Gebiet bereits ab. |
| `skimore-kongsberg` | `relation/6417677` | `relation/2259942` (Skimore Oslo). Kongsberg fehlt im Index. |

## Was das bedeutet

Diese sechs Berichte kosten nichts außer Platz im Bundle (zusammen etwa 40 KB). Sie werden
dreimal täglich aktualisiert und bleiben unsichtbar.

Drei Wege, damit umzugehen:

1. **Nichts tun.** Die Berichte sind harmlos, und sobald das App-Bundle die Gebiete aufnimmt,
   funktionieren sie ohne Änderung.
2. **Quellen löschen.** Dann verschwinden sie beim nächsten Lauf aus dem Bundle. Verliert die
   Arbeit, falls die Resorts später dazukommen.
3. **Resorts ins App-Bundle aufnehmen.** Der eigentliche Fix, aber er liegt im SkiExplorer-Repo
   und nicht hier: Niseko, Nozawa Onsen und Valle Nevado sind große Gebiete, die in einer
   Skiapp fehlen sollten.

Empfehlung: Weg 1 für die vier ohne ID, Weg 3 für Niseko und Nozawa, weil das echte Lücken im
Resort-Bestand sind. `palisades-tahoe-olympic-valley` und `skimore-kongsberg` sind dagegen
Dubletten einer Quelle, die es schon gibt — die beiden gehören gelöscht.
