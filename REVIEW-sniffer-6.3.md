# Sniffer-Review (gpt-6.3-astra)

## Kurzfassung

- **10 P0, 17 P1, 5 P2.** Den nächsten Vollauf mit `--write` würde ich bis zur Korrektur der P0-Befunde aussetzen.
- Betreiberbindung fehlt an der Startadresse, bei mehreren Discovery-Pfaden und bei Weiterleitungen.
- Fünf explizite Schließbegriffe der eigenen Wortliste werden im Tabellen-Build zu `open`.
- Eine Piste oder ein offener Kiosk kann eine Liftquelle qualifizieren. Die Quelle übernimmt anschließend alle vom Selektor erfassten Zeilen.
- Der Saisonparser überspringt das naheliegende Datum. Folgeabrufe prüfen weder Stand noch Saison noch Aggregat erneut.
- Einfache Statuszellen ab Spalte zwei und Klassen auf der Zeile selbst gehen im Scan oder in der Validierung verloren.
- Der Wiederanlauf kann erfolgreiche Probeläufe überspringen und schon angelegte Quellen unter neuem Slug duplizieren.
- Die Beispiele sind lokale Tests mit simulierten Abrufen. Die verwendeten Python-Helfer stehen am Ende.

## P0 – muss vor dem nächsten Vollauf gefixt werden

- [ ] **Die Startadresse kann bereits ein Portal sein** — `scraper/auto_table_scan.py:659–673`, `scraper/auto_table_scan.py:592`
  - Befund: `w` muss nur belegt sein. `work` ruft es sofort ab und behandelt es als Betreiberadresse. Selbst eine lückenlose Prüfung aller Folgelinks würde das nicht verhindern.
  - Beleg/Reproducer: Unter 1.794 lokalen Kandidaten vor dem `done`-Filter hatten sechs `www.facebook.com` als Host, etwa Monte Avena (`relation/5563537`, `https://www.facebook.com/MonteAvena`). Kein Nachweis eines erfolgreichen Treffers dort.
  - Fix: Vor dem ersten Abruf nur als Betreiberadresse bestätigte HTTP(S)-Ziele zulassen. Bekannte Portal-, Social- und Widget-Hosts ausschließen, unklare Zuordnungen überspringen. Dieselbe Freigabe für die gespeicherte URL verlangen.

- [ ] **Externe URLs gelangen in Discovery, Abruf und Quellen-JSON** — `scraper/auto_table_scan.py:511–519`, `scraper/auto_table_scan.py:532–555`, `scraper/auto_table_scan.py:564–581`, `scraper/auto_table_scan.py:601–617`
  - Befund: Nur `a[href]` vergleicht `netloc`, selbst dort fehlt die Schemaprüfung. Bei `hreflang` genügt `startswith("http")`, bei WordPress und Sitemap-Seiten ein Keyword. Die Sitemap aus `robots.txt` und ihre Kinder werden bereits innerhalb von `discover` ungeprüft abgerufen. `work` übernimmt Treffer als „Betreiberbericht“.
  - Beleg/Reproducer: Bei Start auf `https://berg.example/` liefert `<link rel="alternate" hreflang="en" href="https://lang.example/status">` die externe URL. Mit `D("open")` als simulierter Antwort wird sie zu `source["url"]`. Auch `[{"url":"https://wp.example/status"}]` wurde übernommen. Die simulierte Kette `Sitemap: https://map.example/index.xml` → `<sitemapindex><loc>https://child.example/list.xml</loc></sitemapindex>` → `<urlset><loc>https://page.example/status</loc></urlset>` erzeugte zwei externe Fetch-Aufrufe und eine externe Kandidaten-URL.
  - Fix: Bei **jedem** Abruf den ursprünglich freigegebenen Host mitführen. URLs relativ auflösen, nur HTTP(S) mit passendem normalisiertem Host und zulässigem Port ohne Benutzerinfo erlauben. Vor den Linklimits, direkt vor dem Abruf und vor dem Speichern prüfen.

- [ ] **Weiterleitungen umgehen auch korrekt gefilterte Links** — `scraper/auto_table_scan.py:498–502`, `scraper/build.py:116–135`, `scraper/build.py:910–913`
  - Befund: `urlopen` folgt HTTP-Weiterleitungen über Hostgrenzen. Zurück kommt nur der Body. So kann unter einer Betreiber-URL fremder Inhalt validiert und später erneut abgerufen werden.
  - Beleg/Reproducer: Lokal ohne Netz erzeugt `urllib.request.HTTPRedirectHandler().redirect_request(urllib.request.Request(U), None, 302, "", {}, "https://other.example/status").full_url` das externe Ziel. Siehe [Python-Dokumentation zu Redirects](https://docs.python.org/3/library/urllib.request.html#httpredirecthandler-objects).
  - Fix: Für Sniffer und Folgeabrufe dieser Quellen jeden aufgelösten Redirect **vor** dem nächsten Request derselben Host- und Schemaprüfung unterziehen. Ein Vergleich von `geturl()` nach dem Abruf wäre zu spät.

- [ ] **Geschlossene Anlagen werden als offen gespeichert** — `scraper/auto_table_scan.py:170–192`, `scraper/auto_table_scan.py:475–480`, `scraper/build.py:190–206`
  - Befund: `classify` prüft zuerst Unsicherheit, dann Schließung. `interpret` prüft nach Unsicherheit zuerst Öffnung und akzeptiert Teilstrings. Fünf Einträge aus `CLOSED_WORDS` enthalten einen Öffnungsmarker. Einfache Negationen fehlen zusätzlich in beiden Prüfungen.
  - Beleg/Reproducer: Für `nicht in Betrieb`, `nieczynne`, `nieczynny`, `営業終了` und `営業中止` ergibt `s.classify(v)` jeweils `closed`, `hit(T((v, "Nordlift")))` jeweils `open`. Bei `Not open` und `nicht geöffnet` liefern schon beide Stufen `open`.
  - Fix: Für generierte Regeln in beiden Stufen dieselbe normalisierte Erkennung nutzen. Explizite Unsicherheit und negierte bzw. längere Schließphrasen vor enthaltenen Öffnungswörtern prüfen. Bei unauflösbarem Widerspruch `unknown`. Keine pauschale Umordnung fremder handgeschriebener Regeln.

- [ ] **HTML-Teile überstimmen den tatsächlichen Zellinhalt** — `scraper/auto_table_scan.py:238–258`, `scraper/auto_table_scan.py:477–478`, `scraper/build.py:193–206`, `scraper/build.py:232–235`
  - Befund: Der Scan betrachtet ausgewählte Signale, der Build durchsucht die komplette serialisierte Zelle einschließlich URLs und Attributnamen. Die Grenzen aus `_has` fehlen. Eine reine Änderung der Priorität zwischen `open` und `closed` würde fremde Treffer nicht beseitigen.
  - Beleg/Reproducer: `T(('<img alt="closed" src="/open/x.svg">', "Nordlift"))` und `T(('<span class="opening-hours">closed</span>', "Nordlift"))` ergeben `open`. Bei `T(("closed", "Nordlift"), ('<img src="new.png">', "West"))` wird West wegen `ne` in `new.png` als `closed` gewertet. `<span>in</span> Betrieb` verliert beim HTML-Vergleich die zusammenhängende Phrase und damit den einzigen Treffer.
  - Fix: Dieselbe Signalquelle beim Scan und im Build auslesen. Sichtbaren Status als Text, sonst das tatsächlich erkannte Attribut bzw. den Dateinamen oder Klassentoken verwenden. Kurze Wörter nur als ganze Tokens werten. Bei uneindeutiger Zuordnung keine Regel übernehmen.

- [ ] **Pisten werden als Lifte veröffentlicht** — `scraper/auto_table_scan.py:587–590`, `scraper/auto_table_scan.py:614–623`, `scraper/auto_table_scan.py:662–673`, `scraper/build.py:955–960`
  - Befund: Für die Validierung werden beide Namenslisten vereinigt. Die Ausgabe hängt nur davon ab, ob das Gebiet überhaupt Lifte hat. Bei 1–9 Liften ist der Pistenzweig unerreichbar.
  - Beleg/Reproducer: `work(("way/1", "Berg", "berg", ["Nordlift"], ["Talabfahrt"], U))` mit `D("open", "Talabfahrt")` als Startseite und leerer Discovery erzeugt `extract.lifts`. `read_source` liefert „Talabfahrt“ in der Liftliste und keine Pisten. Lokales Warnsignal in `scraper/sources/grand-targhee-resort.json:12–13` und `scraper/sources/grand-targhee-resort.json:65–70` sind 120 Statuszeilen unter `lifts` bei sechs Liften und 161 Pisten im Bundle. Die einzelnen Live-Zeilen sind unbestätigt.
  - Fix: Überdeckung mit Lift- und Pistennamen getrennt auf den gültigen Zeilen bestimmen. Nur eindeutig zugeordnete Zeilen für den passenden Typ übernehmen, reine Pistenregeln mit `allow_no_lifts` schreiben. Untrennbar gemischte Regeln verwerfen.

- [ ] **Eine fremde Zeile kann die gesamte Statusvalidierung bestehen** — `scraper/auto_table_scan.py:426–434`, `scraper/auto_table_scan.py:451–465`, `scraper/build.py:346–384`
  - Befund: `good` und `ov` können disjunkt sein. Auch nach erfolgreicher Validierung speichert der Sniffer den vollständigen Selektor. Der Build übernimmt alle passenden Zeilen, einschließlich fachfremder Einträge.
  - Beleg/Reproducer: `T(("?", "Nordlift"), ("open", "Kiosk"))` passiert mit `good=1` und `ov=1`. Einzig der Kiosk ist offen. Auch `D("closed") + D("open", "Kiosk")` liefert beide Zeilen. Lokal meldet `scraper/sources/niederhorn.json:65–70` bei 38 Statuszeilen nur eine Überdeckung. Das ist ein Prüfhinweis, kein Nachweis für 37 falsche Zeilen.
  - Fix: Mindestens eine Zeile mit **beidem**, bekanntem Namen und gültigem Status, fordern. Den Selektor auf die geprüfte Gruppe begrenzen oder die Regel bei fachfremden Treffern verwerfen. Plausibilität und Zähler auf genau den später ausgegebenen Zeilen prüfen.

- [ ] **Die Konfliktprüfung für CSS-Klassen wirkt nur bei der Kandidatensuche** — `scraper/auto_table_scan.py:303–320`, `scraper/auto_table_scan.py:333–343`, `scraper/auto_table_scan.py:365–367`, `scraper/build.py:360–380`
  - Befund: `break` überspringt einen Widerspruch, doch die Regel einer Nachbarzeile erfasst ihn erneut. Explizites `planned` wird wie fehlender Text behandelt. Die gespeicherte Regel liest nur Klassen. Auch `data-*` ignoriert gegenteiligen Text (`scraper/auto_table_scan.py:398–404`).
  - Beleg/Reproducer: `hit("<ul>" + C("open", "closed") + C("open", "", "Suedlift") + "</ul>", {"nordlift","suedlift"})` meldet beide offen, einschließlich „Nordlift closed“. `C("open", "planned")` allein im `ul` und `D("open", "Nordlift closed")` ergeben ebenfalls `open`.
  - Fix: Bei jeder tatsächlich selektierten Zeile explizite Statusaussage und Unsicherheitsmarker vom fehlenden Signal unterscheiden. Textvorrang auch bei Folgeabrufen sicherstellen. Regeln ablehnen, die den geprüften Vorrang nicht abbilden können.

- [ ] **Saisonstart direkt hinter dem Schlüsselwort wird übersprungen** — `scraper/auto_table_scan.py:109–111`, `scraper/auto_table_scan.py:140–149`, `scraper/auto_table_scan.py:462–464`
  - Befund: Der Regex konsumiert bereits bis zu 40 Folgezeichen. Der Parser sucht erst in den darauf folgenden 40 Zeichen. `ab \d` konsumiert zusätzlich die erste Tagesziffer. `> today + 1 Tag` lässt auch morgen durch.
  - Beleg/Reproducer: Am 16.12.2026 liefern `Saisonstart 24.12.2026`, `Opening day 2026-12-24` und `ab 24.12.2026` jeweils `(False, False)`. Mit angehängtem `D("open")` entsteht ein Treffer. `"Saisonstart" + " "*40 + "18.12.2026"` setzt das Flag, derselbe Test mit dem 17.12. nicht.
  - Fix: Nur den Marker matchen, für `ab` einen Lookahead verwenden und das unmittelbar folgende Datum im ersten Fenster prüfen. Für „in der Zukunft“ `dt > today` verwenden.

- [ ] **Eine einmal akzeptierte Regel umgeht bei Folgeabrufen alle Seitengates** — `scraper/auto_table_scan.py:445–465`, `scraper/auto_table_scan.py:614–621`, `scraper/build.py:953–969`, `scraper/build.py:1209–1216`, `scraper/build.py:1240–1243`, `scraper/build.py:1261–1287`
  - Befund: Aggregat, Stand und Saison werden nur während der Suche geprüft. Die Quelle enthält weder diese Prüfungen noch `updated`. `plausible` prüft sie nicht, und `validUntil` wird vom neuen Abrufzeitpunkt abgeleitet. `zero_open_ok=True` schaltet zusätzlich die Prüfung des Absturzes von mindestens drei offenen Liften auf null aus.
  - Beleg/Reproducer: Quelle aus `D("closed")` erzeugen, anschließend `b.fetch` für `read_source` auf `"Stand 01.11.2026 " + D("open")` setzen. Am 16.12. lehnt `try_page` die neue Seite ab. `read_source` liefert dennoch `open` und `stamp=None`, `build_document` Gültigkeit bis 23.12., `plausible(doc, None, src)` liefert `(True, "")`. Gleiches Ergebnis mit `Lifte 0/1`.
  - Fix: Die bestehenden Gates für automatisch erzeugte Quellen bei jedem Build auf den neuen Body und die tatsächlich extrahierten Zeilen anwenden. Gesperrte Öffnungen nicht als aktuell verlängern. `zero_open_ok` nur bei belegter Nullöffnung setzen.

## P1 – sollte gefixt werden

- [ ] **Ab Spalte zwei entscheidet die Anzahl der HTML-Kindknoten über den Status** — `scraper/auto_table_scan.py:267–278`
  - Befund: `j < len(c)` vergleicht den Spaltenindex mit der Zahl der direkten Kinder des BeautifulSoup-Tags. `enumerate(r)` liefert ohnehin nur vorhandene Zellen. Bei `j=1` wird jedes einfache Textfeld und jedes einzelne Bild verworfen.
  - Beleg/Reproducer: `<table><tr><td>Nordlift</td><td>open</td></tr></table>` ergibt `None`. Mit `open<br>` in der zweiten Zelle oder vertauschten Spalten entsteht ein Treffer. Auch `<td><img alt="open"></td>` fällt in Spalte zwei aus.
  - Fix: `sig = [[cell_signal(c) for c in r] for r in cells]`. Die spätere Prüfung `j < len(r)` für ungleich lange Zeilen beibehalten.

- [ ] **Gemischte Tabellen lesen die falsche Spalte** — `scraper/auto_table_scan.py:263–268`, `scraper/auto_table_scan.py:284–292`, `scraper/auto_table_scan.py:475–477`
  - Befund: Der Scan zählt `th` und `td` einschließlich verschachtelter Zellen gemeinsam. `td:nth-of-type` zählt ausschließlich `td` je Elternknoten. Das `+1` stimmt für reine flache `td`-Zeilen.
  - Beleg/Reproducer: `<table><tr><td>Nordlift</td><th>open<br></th><td>closed</td></tr></table>` erkennt Statusindex 1 und publiziert über `td:nth-of-type(2)` aus Spalte drei `closed`. `<tr><th>Nordlift</th><td>open<br></td></tr>` in einer Tabelle liefert gar keinen Treffer.
  - Fix: Nur direkte Zellen und Zeilen der betreffenden Tabelle zählen. Auf derselben Basis etwa `:scope > :is(td, th):nth-child(2)` erzeugen. Nicht eindeutig abbildbare Zeilen mit Spannweiten oder Untertabellen ausschließen.

- [ ] **Gleichstände und gescheiterte Tabellen blockieren die richtige Auswahl** — `scraper/auto_table_scan.py:273–290`, `scraper/auto_table_scan.py:467–484`
  - Befund: Bei gleich vielen Statustreffern gewinnt stets die erste Spalte. Von mehreren Tabellen wird nur die längste validiert. Ein Fehlschlag beendet den Tabellenzweig.
  - Beleg/Reproducer: `<table><tr><th>Morgen</th><th>Heute</th><th>Lift</th></tr><tr><td>open</td><td>closed<br></td><td>Nordlift</td></tr></table>` meldet `open`. Zweiter Fall: Vor `T(("open","Nordlift"))` eine Tabelle mit `<tr><th>Nordlift</th><td>open<br></td></tr>` und derselben Zeile für Westlift setzen. Der Treffer entfällt.
  - Fix: Bei widersprüchlichem Gleichstand ohne eindeutige aktuelle Spalte die Regel verwerfen. Weitere bereits gefundene Tabellen in Rangfolge validieren, bis eine besteht.

- [ ] **Klassen auf der Zeile selbst werden auf einem Kind gesucht** — `scraper/auto_table_scan.py:308–320`, `scraper/auto_table_scan.py:333–367`, `scraper/build.py:223–225`
  - Befund: Auch bei `row is el` enthält `status` einen Tag-Selektor. `select_one` sucht dann unterhalb der Zeile. Umgekehrt werden Klassentokens von Kindknoten als Zeilenklassen verwendet. Statusabhängige Zeilenselektoren können nach einem Zustandswechsel die betreffenden Zeilen verlieren.
  - Beleg/Reproducer: `<ul><li class="is-open">Nordlift</li></ul>` erzeugt u. a. `rows="li.is-open"` und `status=["li","@class"]`. `extract_html` liefert `rawStatus=""`, `try_page` keinen Treffer. `["", "@class"]` liest `is-open`.
  - Fix: Eigen- und Kindklassen getrennt behandeln. Für Eigenklassen den leeren Selektor nutzen. Zeilen über stabile Klassen bzw. den Elternpfad auswählen und beide Zustände mit derselben Regel prüfen.

- [ ] **Farbe, UI-Klasse oder erstes gleichartiges Kind bestimmen die Polarität** — `scraper/auto_table_scan.py:221–235`, `scraper/auto_table_scan.py:327–343`, `scraper/build.py:196–201`, `scraper/build.py:224`
  - Befund: Das erste erkannte Token bzw. Element gewinnt. Die spätere Regel liest teils den ersten beliebigen `span` und sucht Teilstrings in der gesamten Klassenliste. UI-Blockliste und Tokenisierung gelten dann nicht mehr.
  - Beleg/Reproducer: `<ul><li>Nordlift<span class="menu-open"></span><span class="closed"></span></li></ul>` ergibt `open`. Der Scan verwirft `menu-open`, der Build liest genau diesen ersten `span`. `C("green closed")` ergibt ebenfalls `open`. Neben `C("open")` wird `C("shared", "", "Westlift")` wegen `red` in `shared` zu `closed`.
  - Fix: Den tatsächlich geprüften Statusknoten eindeutig selektieren. Auf beiden Seiten dieselben vollständigen Klassentokens samt Blockliste verwenden. Expliziten Status vor Farbe auswerten, Mehrdeutiges verwerfen.

- [ ] **Unmaskierte Klassen erzeugen ungültiges CSS** — `scraper/auto_table_scan.py:336–341`, `scraper/auto_table_scan.py:351–364`, `scraper/auto_table_scan.py:426–430`
  - Befund: HTML-Klassennamen werden direkt in CSS eingefügt, teils vorher kleingeschrieben. Ein Doppelpunkt leitet etwa eine CSS-Pseudoklasse ein. `validate` verschluckt den Syntaxfehler.
  - Beleg/Reproducer: `"<ul>" + C("open md:block") + "</ul>"` erzeugt `span.md:block`. Beim Elternpfad-Kandidaten wirft `b.extract_html` einen `SelectorSyntaxError` für `:block`. `try_page` liefert `None`.
  - Fix: Für Selektoren die Originalschreibweise bewahren und jede Klasse mit `soupsieve.escape` maskieren. Attributwerte korrekt als CSS-Strings quoten oder auf diese Variante verzichten. Fehler am konkreten Kandidaten erfassen.

- [ ] **Data-Regeln verlieren Wertbedeutung und Negation** — `scraper/auto_table_scan.py:373–387`, `scraper/auto_table_scan.py:401–404`, `scraper/build.py:54–63`, `scraper/build.py:193–206`
  - Befund: Der Scan filtert mit `classify`, die gespeicherte Regel verwendet Farbwörter und nur `unknown` als Unsicherheitsmarker. `data-closed` hat dieselbe Polarität wie `data-open`. Ein einzelner Treffer aktiviert die Regel auch für zuvor ignorierte Werte.
  - Beleg/Reproducer: `<li data-closed="nein">Nordlift</li><li data-closed="true">Ostlift</li>` ergibt Nordlift `closed` und Ostlift `open`. `D("closed") + D("planned-open", "Westlift")` meldet Westlift offen. `<li data-is-open="true">Nordlift</li>` allein scheitert schon im Scan, obwohl der Build `true` kennt.
  - Fix: Für boolesche Attribute die exakten Werte attributabhängig und für `data-closed` invertiert behandeln. Für textuelle Werte denselben Status- und Unsicherheitswortschatz in Scan und Regel nutzen. Unerkannte Werte nicht durch Farb-Teilstrings interpretieren.

- [ ] **Der Data-Extraktor verliert den gefundenen Namensknoten** — `scraper/auto_table_scan.py:388–408`, `scraper/build.py:349–353`
  - Befund: Die Suche kann den Namen am Elternknoten finden, speichert aber nur das Attribut-Element. Die Regel liest dessen leeren Text oder `title`. Steht im Kind „Open“, endet die Namenssuche schon vor dem passenden Elternknoten.
  - Beleg/Reproducer: `<li>Nordlift <span data-status="open"></span></li>` liefert zwei Regelkandidaten, aber beide null Zeilen. Auch mit `Open` im `span` ergibt sich kein Treffer.
  - Fix: Bis zum passenden Namen aufsteigen und das Paar aus Zeile und Statusknoten behalten. Im Beispiel `li` als Zeile und `["span[data-status]", "@data-status"]` als Status verwenden. `@title` nur nach tatsächlicher Namensprüfung nutzen.

- [ ] **Teilstrings genügen als alleiniger Namensnachweis** — `scraper/auto_table_scan.py:159–167`, `scraper/auto_table_scan.py:207–218`, `scraper/auto_table_scan.py:589–590`
  - Befund: Beidseitige Teilstrings erlauben Gattungswörter und falsche Nummern. `RAW:` prüft nur die Länge des Bundle-Namens, vergleicht ohne NFKC und lässt echte einstellige Namen nie zu.
  - Beleg/Reproducer: `s.looks_like("Lift", {"nordlift"})`, `s.looks_like("Piste 10", {"piste1"})` und `s.looks_like("Kabine", {"RAW:ab"})` sind wahr. `s.looks_like("1", {"RAW:1"})` ist falsch. Im lokalen Bundle hat Ski Cigeľ (`relation/18593787`) nur einstellige Lift- und Pistennamen.
  - Fix: Kurznamen nach einheitlicher Normalisierung nur als exakte Bezeichnung akzeptieren. Bei längeren Namen Token- und Zahlengrenzen erhalten. Bloße Gattungswörter oder abgeschnittene Nummern nicht als einzigen Nachweis zählen.

- [ ] **Das erste Aggregat kann zum falschen Anlagentyp gehören** — `scraper/auto_table_scan.py:101–103`, `scraper/auto_table_scan.py:414–421`, `scraper/auto_table_scan.py:456–461`
  - Befund: `search` liefert nur den ersten Zähler und `aggregate_hint` verwirft dessen Typ. Der Test ignoriert die Gesamtzahl weitgehend und akzeptiert bei weniger als drei gültigen Zeilen selbst eindeutige Widersprüche.
  - Beleg/Reproducer: `"Pisten 1/5 Lifte 0/1 " + D("open")` passiert, `"Pisten 0/2 Lifte 1/1 " + D("open")` scheitert. `"Lifte 1/1 " + D("closed")` passiert. `s.aggregate_hint("0/1 Lifte")` liefert `None`.
  - Fix: Zähler samt Typ erfassen, auch bei nachgestelltem Label. Nur eindeutig zugehörige Zähler anwenden. Mehr offene Zeilen als gemeldet ausschließen und bei vollständiger, eindeutiger Abdeckung auch für ein oder zwei Zeilen Gleichheit prüfen.

- [ ] **Ein fremdes Datum kann einen alten Stand aufheben** — `scraper/auto_table_scan.py:106–108`, `scraper/auto_table_scan.py:124–138`, `scraper/auto_table_scan.py:445–449`
  - Befund: Jedes Datum in den nächsten 80 Zeichen zählt als Stand, sogar morgen. Der neueste Wert gewinnt. `stand` trifft auch „Standort“, während „Letzte Aktualisierung“ und Vollbreiten-Trennzeichen durchfallen. Bei einer Ausnahme setzt der Aufrufer beide Zeitprüfungen außer Kraft.
  - Beleg/Reproducer: Am 16.12.2026 ist `Stand 01.11.2026` korrekt veraltet. Mit dem Zusatz ` Heute 16.12.2026` wird `stale=False`. Ebenso bei `Letzte Aktualisierung 01.11.2026` und `Stand: ２０２６－１１－０１`. `Standort 01.01.2015` ergibt dagegen `stale=True`.
  - Fix: Datumsinput per NFKC normalisieren. Marker abgrenzen und nur das zugehörige, unmittelbar folgende Datum übernehmen. Morgen nicht zur Verjüngung verwenden. Bei Parserfehlern keine Öffnung freigeben. Die Grenze `> 10 Tage` selbst stimmt.

- [ ] **Scan und Build normalisieren unterschiedliche Seiten des Vergleichs** — `scraper/auto_table_scan.py:159–162`, `scraper/auto_table_scan.py:178–192`, `scraper/auto_table_scan.py:221–234`, `scraper/build.py:169–206`
  - Befund: Beide `folded`-Funktionen entfernen auch japanische Stimmzeichen. `classify` faltet nur die Eingabe, `interpret` auch die Suchwörter. `status_of_class` verwendet nur `lower` bzw. ASCII-Segmente. Bei Tabellen greift der Ganzwert-Fallback aus `STATUS_WORDS` für Symbole wegen des HTML-Wrappers nicht (`scraper/build.py:93–96`, `scraper/auto_table_scan.py:477`).
  - Beleg/Reproducer: `s.classify("オープン")` und `s.classify("クローズ")` liefern `unknown`, `b.interpret(v, [], [])` dagegen `open` bzw. `closed`. `s.folded("オープン")` ist `オーフン`. `s.status_of_class("geöffnet")` liefert `unknown`. `T(("closed","Nordlift"), ("○","West"))` gibt West als `unknown` aus, obwohl `b.interpret("○", [], [])` `open` liefert.
  - Fix: Werte und Vokabular identisch normalisieren. Akzententfernung auf passende Schriftsysteme beschränken, bedeutungstragende japanische Zeichen erhalten. Den Ganzwert-Fallback auf isolierte Statuswerte anwenden, keine bloßen Zahlen aus beliebigen Tabellenspalten als Status lernen.

- [ ] **Scan und Build können verschiedene Sprach- und DOM-Varianten lesen** — `scraper/auto_table_scan.py:441`, `scraper/auto_table_scan.py:498–500`, `scraper/auto_table_scan.py:616`, `scraper/build.py:112`, `scraper/build.py:345`, `scraper/build.py:911–912`
  - Befund: Der Scan fordert `en,de;q=0.8` an, die gespeicherte Quelle `de,en;q=0.8`. Außerdem konstruiert der Scan direkte CSS-Pfade mit `html.parser`, während `extract_html` bei geladenem `lxml` einen anders ergänzten DOM-Baum lesen kann.
  - Beleg/Reproducer: Simuliertes `urlopen` mit `D("open")` für Englisch und `<p>Nordlift</p>` für Deutsch erzeugt einen Treffer und anschließend `read_source(src) == ([], [], None, None)`. Unabhängig davon liefert `"<html>" + T(("open","Nordlift")) + "</html>"` lokal keinen Treffer. `html.parser` erzeugt `html > table`, `lxml` ergänzt `body`.
  - Fix: Genau die beim Scan verwendeten Header speichern und für CSS-Pfadbildung, Validierung und Build denselben explizit gewählten Parser verwenden.

- [ ] **Probeläufe und Fehler sperren spätere Schreibläufe** — `scraper/auto_table_scan.py:629–637`, `scraper/auto_table_scan.py:674–684`
  - Befund: `record` loggt auch ohne `--write`, bei Fehlern und vor dem Schreiben der Quelle. Jede Logzeile macht den Slug dauerhaft „fertig“. `--limit` wird vor dem Ausschluss erledigter Ziele angewendet.
  - Beleg/Reproducer: Mit simulierten Dateien erzeugt der erfolgreiche Probelauf für `berg` nur einen Logeintrag. Der folgende Aufruf mit `--write` meldet `offen: 0` trotz fehlender Quelle. Auch `{"slug":"berg","ok":false,"id":"way/1234567","reason":"fetch"}` sperrt das Ziel. Bei `[erledigt, offen]` und `--limit 1` bleibt die Liste leer.
  - Fix: Probe und Schreibstatus unterscheiden, Erfolg erst nach erfolgreichem Speichern markieren. Fehlgeschlagene Abrufe und fehlende Dateien wieder zulassen. Nach dem Wiederaufnahmefilter limitieren.

- [ ] **Ein Neustart kann Doppelquellen erzeugen oder eine vorhandene Datei ersetzen** — `scraper/auto_table_scan.py:635–637`, `scraper/auto_table_scan.py:650–672`, `scraper/auto_table_scan.py:677–684`
  - Befund: `covered` kennt nur `v1`. Vor dem ersten Build ändert eine vorhandene Quelle den Slug desselben Gebiets, wodurch `done` ihn nicht mehr trifft. Der einmal angehängte sechsstellige Suffix wird nicht erneut auf Kollision geprüft. `write_text` überschreibt bestehende Dateien.
  - Beleg/Reproducer: In der lokalen Momentaufnahme wurden 70 erfolgreiche IDs vor einem erneuten Build unter neuen Slugs wieder eingeplant, z. B. `bania-ski-672530` für `scraper/sources/bania-ski.json:2–6`. Separater Test mit simulierten Dateien `berg.json` und `berg-234567.json` sowie „Berg“, `way/1234567`, ohne passenden Logeintrag: Der Schreibaufruf zielt auf das bereits belegte `berg-234567.json`.
  - Fix: Vor der Slugvergabe auch `osmIDs` bestehender Quellen berücksichtigen und die Wiederaufnahme an die stabile ID binden. Bis zur Eindeutigkeit prüfen und neue Quellen exklusiv anlegen. Ein Konflikt darf keine existierende Datei ersetzen.

- [ ] **Ein fehlerhafter Link löscht alle bereits gefundenen Kandidaten** — `scraper/auto_table_scan.py:513–518`, `scraper/auto_table_scan.py:548–555`, `scraper/auto_table_scan.py:596–610`, `scraper/auto_table_scan.py:687–691`
  - Befund: Ausnahmen in einzelnen URL- oder WP-Einträgen verwerfen die komplette Discovery. Ein Fehler in `try_page` wird zu „kein Treffer“. Entkommt eine Ausnahme aus `work`, beendet `fut.result()` die Ergebnisschleife. Bereits laufende Jobs können dann noch fertig werden, ohne protokolliert zu werden.
  - Beleg/Reproducer: `<a href="/status">Status</a><a href="https://[bad">X</a>` erzeugt nach dem gültigen Link `ValueError("Invalid IPv6 URL")`. `work` setzt beide Listen auf `[]`. WP-Antwort `[null]` scheitert an `item.get`. Bei einem simulierten Worker mit `raise ValueError("test")` wirft `result()` dieselbe Ausnahme.
  - Fix: Ungültige Einträge einzeln überspringen, WP-Objekttypen prüfen und bisherige Treffer erhalten. Pro Future das Ziel mitführen und Fehler separat erfassen. Bei Schreibfehlern gezielt abbrechen, ohne die Quelle als erledigt zu markieren.

- [ ] **Die HTTP-Timeouts begrenzen weder Gesamtzeit noch Datenmenge** — `scraper/build.py:125–140`, `scraper/auto_table_scan.py:541–581`, `scraper/auto_table_scan.py:592–605`, `scraper/auto_table_scan.py:687–691`
  - Befund: `response.read()` und `gzip.decompress` laden vollständige Daten ohne Größenlimit. Der Timeout begrenzt einzelne blockierende Operationen, siehe [Python-Dokumentation zu urlopen](https://docs.python.org/3/library/urllib.request.html#urllib.request.urlopen). Langsam eintreffende Daten können einen Worker darüber hinaus binden. Auch permanente HTTP-Fehler wie 404 werden als `URLError` wiederholt.
  - Beleg/Reproducer: Mit `fetch` als Mock, der immer `None` liefert, ruft `discover("/wp-content/", U)` vier WP-Suchen, robots und zwei Sitemaps auf. Erst danach wird die bereits geladene Startseite geprüft. Bei einem simulierten `HTTPError` mit Code 404 zählte der Mock zwei Versuche und einen Aufruf von `sleep(3)`. Kein realer Hänger gemessen.
  - Fix: Startseite zuerst validieren. Abrufe blockweise mit Restzeitbudget und Obergrenzen für übertragene und entpackte Bytes lesen. Nur vorübergehende Fehler erneut versuchen und das Budget auch für Wiederholungen und Folge-URLs beachten.

## P2 – nice to have

- [ ] **Gleiche Geschwister erhalten denselben CSS-Pfad** — `scraper/auto_table_scan.py:195–204`
  - Befund: `sibs.index(el)` vergleicht BeautifulSoup-Tags strukturell. Bei identischen Geschwistern liefert es den Index des ersten. Bei später auseinanderlaufenden Inhalten würde die Regel auf dem falschen Element bleiben.
  - Beleg/Reproducer: `q = s.BeautifulSoup("<div>1</div><div>1</div>", "html.parser")`. `s.css_path(q.div.next_sibling)` ergibt `div:nth-of-type(1)`.
  - Fix: Vorherige Geschwister desselben Tags zählen oder den Index über `sibling is el` bestimmen.

- [ ] **Linkfragmente und Sitemap-Dateien belegen die knappen Seitenplätze** — `scraper/auto_table_scan.py:513–529`, `scraper/auto_table_scan.py:575–581`
  - Befund: Fragmente bleiben Teil des Deduplizierungsschlüssels. Bei einem Sitemap-Index bleiben die Kinddateien vor den gefundenen Seiten in `locs`. Enthält ihr URL-Pfad ein Keyword, belegen sie die ersten drei Plätze.
  - Beleg/Reproducer: `<a href="/lifts#1">lift</a><a href="/lifts#2">lift</a>` ergibt zwei Links zum selben HTTP-Dokument. Ein Index mit `/status-1.xml`, `/status-2.xml` und `/status-3.xml` als absolute URLs vor einer gefundenen `/lift-status`-Seite liefert nur XML-URLs.
  - Fix: Fragmente vor Deduplizierung und Begrenzung entfernen. Indexverweise separat halten, ausschließlich Seiten aus `urlset` für die Seitenwarteschlange zählen.

- [ ] **Große Dokumente werden wiederholt vollständig durchlaufen** — `scraper/auto_table_scan.py:264–267`, `scraper/auto_table_scan.py:299–311`, `scraper/auto_table_scan.py:379–392`, `scraper/auto_table_scan.py:426–428`, `scraper/auto_table_scan.py:513`, `scraper/build.py:345–346`
  - Befund: `find_all` materialisiert alle Tags vor dem Slicing oder der 400-Zeilen-Prüfung. Bei tief verschachtelten Statusknoten durchläuft `get_text` dieselben Teilbäume wiederholt, im Extremfall quadratisch. Jeder Regelversuch parst das HTML neu.
  - Beleg/Reproducer: `"<div class='open'>" * n + "Nordlift" + "</div>" * n` führt in `scan_classes` zu `n` Textabfragen über ineinanderliegende Teilbäume. Für `"<ul>" + C("open") + C("closed","","Westlift") + "</ul>"` zählte ein Mock um `b.BeautifulSoup` bereits drei Parseraufrufe innerhalb eines `try_page`.
  - Fix: `limit=401` bzw. `limit=600` direkt an `find_all` geben, für Data-Attribute die Nachfahren iterieren und Textsuche bei Überschreiten der Längengrenze abbrechen. Dieselbe geparste Seite für die Regelvalidierung wiederverwenden.

- [ ] **Unbrauchbares HTTP-Charset verhindert die vorhandenen Fallbacks** — `scraper/build.py:143–166`, `scraper/auto_table_scan.py:498–502`, `scraper/build.py:1403–1407`
  - Befund: Sobald der Server ein Charset nennt, kehrt `decode_payload` sofort mit Ersetzungszeichen zurück oder wirft `LookupError`. Der Sniffer macht daraus im Fehlerfall einen fehlgeschlagenen Abruf. Der gezeigte Build-Handler fängt `LookupError` nicht.
  - Beleg/Reproducer: `b.decode_payload(b"open", "bad-charset")` wirft `LookupError`. `b.decode_payload("geöffnet".encode("cp1252"), "utf-8")` liefert `ge�ffnet` und `classify` danach `unknown`.
  - Fix: Das deklarierte Encoding zuerst strikt versuchen. Bei `LookupError` oder `UnicodeDecodeError` den bestehenden UTF-8-/Meta-/Windows-1252-Fallback durchlaufen.

- [ ] **Optionale erste Regex-Gruppe kann `pick` abbrechen** — `scraper/build.py:244–249`, `scraper/build.py:1403–1407`
  - Befund: `match.re.groups` sagt nur, ob eine Gruppe definiert ist. Eine nicht teilnehmende optionale Gruppe liefert `None`. Die aktuell generierten Regeln nutzen kein drittes Element, daher betrifft der Fehler den gemeinsam genutzten Build-Pfad.
  - Beleg/Reproducer: `node = s.BeautifulSoup("<div>a</div>", "html.parser").div` und `b.pick(node, ["", "text", "(b)?a"])` führen zu `AttributeError` bei `None.strip()`.
  - Fix: Bei vorhandener Gruppe `(match.group(1) or "").strip()` verwenden, ohne Gruppe weiterhin `match.group(0).strip()`.

## Nicht verifiziert / Annahmen

- Geprüft wurde der lokale Arbeitsstand vom 16.12.2026 mit Python 3.14.6, BeautifulSoup 4.15.0 und lxml 6.2.1. SHA-1 der Dateien: `auto_table_scan.py` `1fd6c5eaeab33911ef84dd91db9d29e3c7e08cda`, `build.py` `84d772234a68a1c11bc24e18c12791fb571969b3`. Alle Datumsbeispiele beziehen sich auf diesen Tag.
- Bundle, `v1`, Quellen und der tatsächliche `HITS`-Pfad aus `scraper/auto_table_scan.py:31–33` wurden nur gelesen. Der Logbestand änderte sich während der Prüfung. Die Wiederanlaufzählung ist eine Momentaufnahme bei 1.352 Logzeilen vor dem Filter. Ob die vorhandenen Quellen genau mit diesem Code erzeugt wurden, ist **unbestätigt**.
- Kein Vollauf, keine Requests an Betreiber oder Drittanbieter. Alle Beispiele mit Domains unter `.example`, Headerwechseln, Weiterleitungen und Netzfehlern wurden lokal simuliert. Die tatsächliche Häufigkeit falscher Live-Meldungen, Speicherengpässe oder langer Wartezeiten ist **unbestätigt**.
- Kein konkreter XXE-Pfad gefunden. `scraper/auto_table_scan.py:574–580` liest Sitemap-Einträge per Regex, `scraper/auto_table_scan.py:441` und `scraper/build.py:345` verwenden HTML-Parser. Keine rekursive Sitemap-Endlosschleife erkennbar. Der Code liest höchstens zwei Kinder auf einer Ebene.
- Kein belegter Schreibwettlauf zwischen den Worker-Threads eines Laufs. `record` wird im Hauptthread aufgerufen und verwendet zusätzlich `LOCK` (`scraper/auto_table_scan.py:629–637`, `scraper/auto_table_scan.py:687–691`). Gleichzeitige separate Prozesse wurden nicht getestet. Der Lock gilt nur im jeweiligen Prozess.

**Helfer für die Mini-Reproducer** · Aus dem Repo-Root mit `.venv/bin/python -B`. `T` setzt die Statuszelle absichtlich an die erste Stelle, damit die fehlerhafte Kindzählung andere Befunde nicht verdeckt. `C` für Klassentests in ein `<ul>…</ul>` einschließen. `hit` gibt die gesamte spätere Extraktion aus.

```python
import sys
import urllib.request
sys.path.insert(0, "scraper")
import auto_table_scan as s, build as b
from unittest.mock import patch
U = "https://berg.example/"

def T(*pairs):
    return "<table>" + "".join(
        f"<tr><td>{v}</td><td>{n}</td></tr>" for v, n in pairs
    ) + "</table>"

def D(v, n="Nordlift"):
    return f'<li data-status="{v}">{n}</li>'

def C(c, v="", n="Nordlift"):
    return f'<li>{n} <span class="{c}">{v}</span></li>'

def hit(page, names={"nordlift"}):
    h = s.try_page(page, U, names)
    if h:
        return [(r["name"], r["status"]) for r in b.extract_html(page, h[0])]

def source(page, pistes=()):
    target = ("way/1", "Berg", "berg", ["Nordlift"], list(pistes), U)
    with patch.object(s, "fetch", return_value=page), \
         patch.object(s, "discover", return_value=([], [])):
        return s.work(target)["source"]

print(hit(T(("nicht in Betrieb", "Nordlift"))))
print(hit(T(("?", "Nordlift"), ("open", "Kiosk"))))
src = source(D("closed"))
with patch.object(b, "fetch", return_value="Stand 01.11.2026 " + D("open")):
    lifts, pistes, stamp, snow = b.read_source(src)
    doc = b.build_document(src, lifts, pistes, stamp, b.datetime.now(b.timezone.utc))
    print(doc["counts"], stamp, b.plausible(doc, None, src))
```
