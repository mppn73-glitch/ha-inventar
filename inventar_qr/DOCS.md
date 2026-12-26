# Inventar & Garantie

Rechnung fotografieren, QR-Etikett drucken und aufkleben, Garantien im Blick behalten.
Läuft komplett lokal auf deinem Home-Assistant-Server, ohne Cloud.

## Installation (lokales Add-on)

1. Ordner `inventar_qr` nach `/addons/inventar_qr` auf den HA-Server kopieren
   (z. B. mit dem Add-on **Samba share** oder **Studio Code Server**).
2. **Einstellungen → Add-ons → Add-on Store → ⋮ → Nach Updates suchen**.
3. Unter **Lokale Add-ons** erscheint **Inventar & Garantie** → **Installieren**
   (der erste Build dauert ein paar Minuten).
4. Bei **Konfiguration** den Drucker einstellen (siehe unten) → **Starten**.
5. **In Seitenleiste anzeigen** einschalten. Fertig.

## Hauskennung
- `hauskennung`: kurzes Kürzel pro Haus, z. B. `H51` in Haus 51 und `H27` in Haus 27.
  Die Etiketten heißen dann `H51-00001` bzw. `H27-00001`, so ist sofort klar, wohin ein Gerät gehört.
  Am besten gleich beim ersten Start setzen und danach nicht mehr ändern.

## Rechnung automatisch lesen
Beim Fotografieren der Rechnung liest die App sie selbst, komplett lokal ohne Cloud:
- **Händler** (z. B. Eisenstark, MediaMarkt, Hornbach …), **Kaufdatum**, **Artikel mit Preis** und die **Summe**
- Österreichische Kassenbons haben einen QR-Code der Registrierkasse – daraus kommen Datum und Summe exakt.
- Mehrere Artikel auf einer Rechnung: Antippen = übernehmen, Häkchen = zusätzlich als eigenes Gerät anlegen
  (alle bekommen dieselbe Rechnung).
- **Lebensmittel und Getränke** werden erkannt, aber nicht automatisch angehakt.
- **Was ist das?** Die KI schreibt zu jedem Artikel einen kurzen Satz (ohne Internetsuche, kann sich irren). Die Suche findet Geräte auch darüber.
- **Rechnung zum Foto finden** (Startseite): Teil fotografieren, die KI sucht das passende Gerät samt Rechnung im Bestand.
  Foto und Geräteliste (Name, Beschreibung, Kategorie, Seriennummer) gehen dafür an den KI-Anbieter.
- **Genaue Type:** Wird von der Rechnung, vom Gerätefoto oder bei der Fotosuche vom Typenschild gelesen und beim Gerät gespeichert.
  Die Internetsuche sucht dann genau dieses Modell.
- **Alte Rechnungen nachprüfen** (Startseite): Die KI liest gespeicherte Rechnungsfotos neu und ergänzt nur leere Felder.
  Abweichungen bei Preis, Datum oder Händler werden zur Entscheidung angezeigt, nie automatisch geändert.
- **Doppelte Käufe:** Gibt es schon ein Gerät mit gleichem Händler, Datum und Preis, warnt die App vor dem Speichern.
Tipp: Rechnung flach hinlegen, gutes Licht, ganzes Papier im Bild.

## KI-Erkennung (optional)
Ist in Home Assistant eine KI mit „AI Task“ eingerichtet (z. B. Google Gemini oder OpenAI),
liest die App Rechnungen damit – viel genauer, auch Artikelnamen. Ohne KI wird lokal gelesen.
- `ki_erkennung`: an/aus (Standard: an)
- `ki_entity`: leer = erste gefundene `ai_task.*`-Entität, oder z. B. `ai_task.google_ai_task`
Achtung: Mit KI geht das Rechnungsfoto an den jeweiligen Anbieter.

## Archiv
- `archiv_monate` (Standard 6): so viele Monate nach Garantie-Ende wandert ein Gerät automatisch ins Archiv.
- Im Dashboard unter dem Filter **ARCHIV** bleibt alles samt Rechnung abrufbar.
- Auf der Geräteseite: **Ins Archiv verschieben** bzw. **Aus dem Archiv holen**.

## Drucker einstellen

### Brother P-touch per USB (PT-P710BT, PT-P750W, PT-P700, PT-E550W)

1. Drucker mit dem USB-Kabel am Home-Assistant-Rechner anstecken und einschalten.
2. In den App-Optionen `drucker: ptouch` wählen und die App neu starten.
3. Im Inventar steht oben „✔ PT-P710BT bereit · 12 mm Band“.

Die Bandbreite wird automatisch erkannt (6, 9, 12, 18 oder 24 mm). Auf das Etikett kommen
QR-Code (nur Inventarnummer), Nummer, Bezeichnung und Garantie-Ende. Empfohlen: TZe-231 oder
TZe-S231 (12 mm, laminiert, abriebfest). Der Drucker kann zwischen den Häusern umgesteckt werden.

Nach dem Speichern kommt eine Liste mit allen neuen Geräten: Haken = Etikett drucken, ohne Haken = kein Etikett.
„Auswählen & drucken“ auf der Startseite zeigt dieselbe Liste für alle noch offenen Etiketten.

### Gerätefoto mit KI

Wird beim Erfassen ein Foto vom Gerät oder Typenschild gemacht, erkennt die KI Bezeichnung,
Seriennummer und Kategorie und trägt sie in leere Felder ein.


### Brother QL (Netzwerk)
- `drucker: brother`
- `brother_ip`: IP des Druckers (am besten eine feste IP im Router vergeben)
- `brother_modell`: z. B. `QL-820NWB`
- `brother_etikett`: `62` = 62 mm Endlosrolle (DK-22205), `29` = 29 mm Endlos,
  `62x29`, `29x90`, `17x54` = Einzeletiketten

### Niimbot (Bluetooth)
1. Zuerst die Integration **hass-niimbot** über HACS installieren und den Drucker hinzufügen.
   Der HA-Server braucht Bluetooth oder einen ESP32-Bluetooth-Proxy in der Nähe.
2. `drucker: niimbot`
3. `niimbot_device_id`: Einstellungen → Geräte → Niimbot-Drucker öffnen.
   Die lange ID am Ende der Adresszeile (`…/config/devices/device/XXXXXXXX`) eintragen.
4. `niimbot_breite` / `niimbot_hoehe`: B1 mit 50×30 mm = `400` × `240`.

### Rechnungen auf A4 drucken (Netzwerkdrucker)
- `a4_drucker_ip`: feste IP des Druckers, z. B. `192.168.1.81`. Leer = Funktion aus.
- Auf der Geräteseite erscheint **Rechnung auf A4 drucken**, beim Erfassen ein Häkchen dafür.
- Vor dem Druck kommt eine Vorschau. Fotos werden wie ein Scan aufbereitet: Blatt ausgeschnitten,
  gerade gezogen, Papier weiß. Mit **Foto unverändert** geht es auch ohne.
- Gedruckt wird über IPP (Port 631), sonst als PostScript über Port 9100 (z. B. Kyocera TASKalfa 5052ci).

### Ohne Drucker
`drucker: keiner` → Etikett auf der Detailseite als PNG herunterladen und anders drucken.

## QR-Code
- `qr_basis_url`: Adresse, die im QR-Code steht, z. B. `http://192.168.1.10:8099`
  (IP deines HA-Servers + Port 8099). Handy im Heimnetz scannt → Geräteseite mit Rechnung.
- Leer lassen → der QR-Code enthält nur die Inventarnummer (z. B. `INV-00007`).

## Sicherheit
- Erfassen, Bearbeiten, Löschen und Drucken geht **nur über die HA-Seitenleiste** (mit HA-Login).
- Über Port 8099 im Heimnetz gibt es **nur Lesezugriff** auf einzelne Geräteseiten (für den QR-Scan).
- `lan_lesezugriff: false` sperrt Port 8099 komplett.

## Sensoren in Home Assistant
Das Add-on legt automatisch an:
- `sensor.inventar_gegenstaende`
- `sensor.inventar_gesamtwert`
- `sensor.inventar_garantie_laeuft_ab` (Attribut `gegenstaende` = Liste)

Wann eine Garantie als „läuft bald ab“ gilt, legst du mit `warnung_tage` fest (Standard: 30).
Damit kannst du dir z. B. eine Push-Benachrichtigung bauen, wenn eine Garantie bald endet.

## Daten & Backup
Datenbank und Belegfotos liegen in `/data` des Add-ons und sind in jedem
Home-Assistant-Backup enthalten. Über **CSV-Export** im Dashboard bekommst du eine Excel-taugliche Liste.
