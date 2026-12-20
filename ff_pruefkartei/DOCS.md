# FF Prüfkartei – Feuerwehr Neukirchen an der Wild

Die Prüfkartei läuft hier zentral auf dem Home-Assistant-Rechner. Handys, Tablets,
PC und Fernseher öffnen sie im Browser und sehen alle **denselben Stand**.

## 1. Einstellungen (Reiter „Konfiguration“ der App)

- **Zugangscode**: unbedingt setzen (z. B. 6 Ziffern). Jedes Gerät fragt einmal danach.
- **KI-Erkennung**: nutzt die KI von Home Assistant (dein Google Gemini), wie die Inventar-App. Kein eigener Schlüssel nötig.
  Hinweis: Die Fotos werden dafür an Google geschickt.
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

## 4. Bestehende Daten übernehmen

In der bisherigen Datei `FF_neu.html` auf „💾 Backup speichern“ tippen,
dann hier in der Prüfkartei „📂 Backup laden“ (als Kommandant) und die Datei wählen.

## 5. Sicherung

- Jeden Tag eine Sicherung im Ordner `share/ff_pruefkartei` (über Samba erreichbar).
- Die Home-Assistant-Backups enthalten die Prüfkartei ebenfalls.
