# FF Neukirchen – Feuerwehr Neukirchen an der Wild

Die Prüfkartei läuft hier zentral auf dem Home-Assistant-Rechner. Handys, Tablets,
PC und Fernseher öffnen sie im Browser und sehen alle **denselben Stand**.

## 1. Einstellungen (Reiter „Konfiguration“ der App)

- **Zugangscode**: unbedingt setzen (z. B. 6 Ziffern). Jedes Gerät fragt einmal danach.
- **KI-Erkennung**: nutzt die KI von Home Assistant (dein Google Gemini), wie die Inventar-App. Kein eigener Schlüssel nötig.
  Hinweis: Die Fotos werden dafür an Google geschickt.
  Erkennt Geräte am Typenschild und liest ausgefüllte Prüfkarteiblätter aus Papier samt allen Prüfungen aus.
- **Backups aufheben**: Anzahl Tage (Standard 30).

Danach **Starten** und „In Seitenleiste anzeigen“ einschalten.

## 2. Handys und Tablets

1. Tailscale-App installieren und im selben Tailscale-Netz anmelden
   (oder in Tailscale das Gerät „teilen“ – Share – an Kameraden).
2. Im Browser öffnen: `http://<Tailscale-IP des Home-Assistant-Rechners>:8098`
3. Zugangscode eingeben, dann im Browser-Menü „Zum Startbildschirm hinzufügen“.

Ohne Internet/Tailscale bleibt das Blatt offen; Änderungen werden übertragen,
sobald die Verbindung wieder da ist (Anzeige oben rechts).

## 3. Fernseher (Fire TV / Android TV)

Browser öffnen (Fire TV: „Silk“, Android TV: „TV Bro“) und eingeben:

`http://<Adresse des Lenovos>:8098/tv`

Im selben Haus: die Heim-Adresse (Einstellungen → System → Netzwerk, z. B. 192.168.0.25).
Im anderen Haus: die Tailscale-Adresse (100.…). Den Zugangscode einmal eingeben, dann als Lesezeichen speichern.

Zeigt dauerhaft: überfällig, bald fällig, Mängel. Aktualisiert sich alle 30 Sekunden.

## 4. Kalender, Lage und Einsatz

- **Kalender**: Termine in der App unter „🗓 Kalender“ eintragen. Prüftermine kommen automatisch dazu.
  Einen Google-Kalender verbinden: in Google Kalender → Einstellungen des Kalenders → „Geheime Adresse im iCal-Format“
  kopieren und hier bei **Kalender-Adresse** eintragen.
- **Wetter und Warnungen**: kommen automatisch (Open-Meteo, GeoSphere Austria). Standort in der App unter
  „🚨 Einsatz & Lage“ → Einstellungen → Standort suchen.
- **Waldbrandgefahr**: eigene Schätzung aus Wetterdaten (Trockenheit, Hitze, Feuchte, Wind), kein amtlicher Wert.
  Ob eine Waldbrandverordnung gilt, schaltet man in der App von Hand ein.
- **Einsatz von Hand**: in der App „🚨 Einsatz & Lage“ → Stichwort, Adresse, „🔎 Karte“, dann
  „Einsatz am Fernseher anzeigen“. Beenden über „Einsatz beenden“ (spätestens nach 12 Stunden aus).
- **blaulichtSMS** (nur wenn die Feuerwehr es nutzt): Ein Admin legt auf start.blaulichtsms.net ein **Dashboard** an.
  Kundennummer, Dashboard-Benutzer und Passwort hier eintragen. Dann erscheinen Alarm, Einsatzort und die
  Rückmeldungen „kommt / kommt nicht“ automatisch am Fernseher. Telefonnummern werden nie angezeigt.
  Bitte mit dem Kommandanten klären, ob Namen am Fernseher stehen dürfen (Einstellung „Namen bei Rückmeldungen“).
- **WASTL-Infoscreen**: als Administrator in „🚨 Einsatz & Lage“ ganz unten → „Einschalten“. Den angezeigten Code im
  Infoscreen-Adminbereich der Feuerwehr freischalten, dann „Verbindung prüfen“. Voraussetzung ist ein gesetzter
  Zugangscode. Mit „Probealarm“ sieht man die Anzeige ohne echten Einsatz.
  Zusatzanzeige: ersetzt weder Sirene, Pager noch LEA. Bei einer Störung steht unten am Fernseher „Infoscreen nicht verbunden“.
- LEA hat keine offene Schnittstelle und kann hier nicht angebunden werden.

## 5. Bestehende Daten übernehmen

In der bisherigen Datei `FF_neu.html` auf „💾 Backup speichern“ tippen,
dann hier in der Prüfkartei „📂 Backup laden“ (als Kommandant) und die Datei wählen.

## 5. Sicherung

- Jeden Tag eine Sicherung im Ordner `share/ff_pruefkartei` (über Samba erreichbar).
- Die Home-Assistant-Backups enthalten die Prüfkartei ebenfalls.

## Kiosk-Freigaben (nur Fernseher-Ansicht teilen)

Verwaltung → 📺 Kiosk → Name eintragen → „Kiosk-Link anlegen“. Der Link läuft über Port **8097** und zeigt
ausschließlich die Fernseher-Ansicht. Mit „Sperren“ ist ein Link sofort ungültig.

Für Personen außerhalb: in Tailscale den Lenovo teilen und in der Zugriffsregel (Access controls) geteilten
Personen nur Port 8097 erlauben, dem Kommandanten zusätzlich Port 8098 für die Prüfkartei.

## Ausschank

- Reiter **Ausschank**: Veranstaltung starten, beim Ausgeben antippen, am Abend kassieren, dann unter „Veranstaltungen“ abschließen.
- Abgeschlossene Veranstaltungen bleiben mit Auswertung, Zahlungen und lückenlosem Protokoll gespeichert.
- Fällt die Verbindung aus, die Seite offen lassen: Sie zählt weiter und trägt alles nach. Neu öffnen geht erst wieder mit Verbindung, Gebuchtes bleibt am Gerät gesichert.
- Zugriff: Administrator und Kommandant immer, andere unter Verwaltung → Benutzer freischalten.
- Sicherung: täglich `ausschank-DATUM.db` im selben Ordner wie die Prüfkartei, dazu in jedem Home-Assistant-Backup.
