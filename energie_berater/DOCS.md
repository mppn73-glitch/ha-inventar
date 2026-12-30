# Energie-Berater

Misst laufend mit, was das Haus kauft und einspeist, und rechnet alle 15 Minuten neu:
beste Zeit für Geräte, Spartipps und welcher Speicher sich lohnt. Die App schaltet nichts. Auf Wunsch schickt sie Nachrichten aufs Handy.

## Einrichten
1. Installieren, dann **Konfiguration**: `haus` auf **H51** oder **H27** stellen.
2. **Speichern**, dann **Starten**.
3. **In Seitenleiste anzeigen** einschalten.
4. In der App unter **Einstellen → Dein Dach** je Fläche Leistung (kWp), Himmelsrichtung (Kompass: 90 Ost, 180 Süd, 270 West)
   und Neigung eintragen. Ohne Eingabe gilt Süden mit 30°, 12 kWp in Haus 51 und 22 kWp in Haus 27.
5. Unter **Einstellen → Deine Preise** alles mit der Rechnung vergleichen und speichern.
6. Unter **Einstellen** die Viertelstundenwerte von Netz NÖ laden (Verbrauch und Einspeisung, je ein Jahr).

## So wird gerechnet
- Preise: Einspeisung mit einem Preis je Monat, Kauf nach dem Tarif Optima Garant Sonne:
  - **Nebenzeit**: April bis September, täglich 10 bis 16 Uhr
  - **Hauptzeit**: April bis September 16 bis 10 Uhr, Oktober bis März rund um die Uhr
- Grundpreise mit Steuer (EVN 86,40 €, Netz NÖ 2027 99,36 € im Jahr samt Messung): zählen bei **Dein Stromgeld** mit, je Monat ein Zwölftel.
  Bei Speicher, Tipps und Strom teilen nicht, weil sie immer gleich bleiben.
  Vorgaben sind EVN-Listenpreise 2026 und Netz NÖ 2027 laut Tarifverordnung. Sie werden nicht von selbst aktualisiert.
- Die Karte **Energiegemeinschaft** unter **Sparen** zeigt je Monat die gemessenen kWh aus den Dateien. Der Betrag ist gerechnet, mit dem Preis aus den Einstellungen.
  Auf **Heute** steht eine Schätzung (≈): gemessene Einspeisung mal üblichem Anteil in diesem Monat zu dieser Stunde. Netz NÖ meldet die echten Werte erst später.
- Energiegemeinschaft: Ihr Anteil steht in den Netz NÖ-Dateien. Für Tage ohne Datei gilt der Monatsschnitt.
- Messung alle 10 Sekunden, gespeichert je Viertelstunde. Ausfälle zählen nicht als Null, sie fehlen einfach.
- Speicher: jede Viertelstunde des letzten Jahres, Überschuss laden und Netzbezug decken, 10 % Verlust,
  Leistung höchstens die eines Wechselrichters, 15 Jahre mit 10 % weniger Kapazität im Mittel.
- Die Empfehlung kommt nach drei vollen Messtagen, zuerst **vorläufig**: Fehlende Tage entstehen aus dem echten Wetter
  dieses Tages (auf deine Dachflächen gerechnet) und dem Verbrauch deiner gemessenen Tage. Jeder echte Tag ersetzt einen geschätzten.
  Die Bandbreite zeigt, was herauskommt, wenn Verbrauch oder Sonne um 20 % abweichen.
- Mit zwölf echten Monaten (Netz NÖ-Dateien oder eigene Messung) ist sie endgültig.
- Der Speicher versorgt in der Rechnung auch das Auto. Lädt es oft nachts, fällt die Ersparnis eher zu hoch aus.
- Liegen mehrere Größen fast gleichauf (bis 10 %), wird die kleinere empfohlen.
- Nicht enthalten: Leistungspreis ab 2028 (eigene Spalte, laut Entwurf), dynamische Tarife, Zinsen.
- Speicherpreise: Huawei LUNA2000-S1, Onlinehändler, 26.12.2026. Mit einem Angebot ersetzen.

## Automatischer Abruf von Netz NÖ
In der Konfiguration Benutzername und Passwort von smartmeter.netz-noe.at eintragen und die App neu starten. Sie holt dann alle 6 Stunden
Verbrauch, Einspeisung und den Anteil der Energiegemeinschaft und füllt Lücken bis ein Jahr zurück. Dateien laden ist dann nicht mehr nötig.
- Netz NÖ stellt neue Werte erst nach etwa einem Tag bereit, den Anteil der Gemeinschaft oft später. Darum fragt die App die letzten 10 Tage immer neu ab.
- Das Passwort bleibt auf diesem Home Assistant. Ist es falsch, probiert die App es nicht noch einmal, damit das Konto nicht gesperrt wird.
- Es ist keine offizielle Schnittstelle. Ändert Netz NÖ das Portal, kann der Abruf ausfallen. Dateien laden geht weiterhin.
- Messfehler (über 100 kW in einer Viertelstunde) stehen unter **Einstellen → Dateien vom Netzbetreiber** und zählen nirgends mit.
- Manche Zähler melden anfangs nur Tagessummen. Die Menge zählt voll, die Einspeisung wird nach dem Sonnenstand auf den Tag verteilt.
- Strompreis: nur den Energiepreis vom Lieferanten eintragen. Netz und Abgaben (Netz NÖ 2027) sind fix hinterlegt und lassen sich bei Bedarf ändern.
- Anderes Haus: Ist in der Konfiguration auch dessen Netz-NÖ-Zugang eingetragen, kommen die Werte für **Strom teilen** ebenfalls von selbst.
- Preis der Gemeinschaft für gelieferten Strom: bis September 2026 sind 13 Cent eingetragen, danach gilt der eingestellte Preis (Vorgabe 10). Wird er geändert, behalten frühere Monate den alten.
- Preise kommen nicht mit, die stehen auf den Abrechnungen.

## Strom teilen
Rechnet je Viertelstunde, wie viel Überschuss das andere Haus gerade gebraucht hätte, und umgekehrt.
Die Daten vom anderen Haus kommen automatisch, wenn Remote Home-Assistant dessen Stromzähler hierher holt, sonst über die
beiden Netz NÖ-Dateien. Netz-Abschläge für 2027 laut Entwurf: 49 % am selben Trafo, 22 % am selben Umspannwerk.
Fehlende Tage vom anderen Haus werden mit den Dachflächen von hier geschätzt. Gleiche Preise in beiden Häusern angenommen.

## Auto
Zeigt Akkustand und Reichweite vom MG (Haus 51), was bis zum Ladeziel fehlt und wie weit die Sonne heute und morgen reicht.
Unter **Einstellen → Dein Schichtrhythmus** den 3-2-1-Rhythmus eintragen, einzelne Tage (Urlaub, Tausch) auf **Heute** antippen.
Die App vergleicht dann Sonne daheim (was der Verkauf
bringen würde), Netz daheim und Laden in der Arbeit und sagt, wo du am billigsten lädst. Sonnenstunden, in denen das Auto
in der Arbeit steht, zählen nicht. Preis der Arbeit unter **Preise und Auto**, 0 schaltet ihn aus.
Das Auto meldet sich nur ab und zu, die Uhrzeit steht dabei. Laden schaltet die App nicht.

In Haus 27 gibt es keinen Akkustand vom Auto und keine Schichten. Dort erinnert die Karte **Auto laden** daran, das Auto daheim immer anzustecken. Im Modus Sonne lädt es dann von selbst.

## Schichten im Kalender
In Home Assistant die Integration **Remote calendar** hinzufügen, die Adresse steht unter **Einstellen → Dein Schichtrhythmus**.
Home Assistant holt den Kalender etwa einmal am Tag neu. Sofort geht es mit **Neu laden** bei der Integration.
Laden in der Arbeit zählt nur für die Schichten 14–22 und 22–6 Uhr.

## Nachrichten aufs Handy
In der App die Handys anhaken, die Nachrichten bekommen sollen, speichern und **Test senden**. Ohne Auswahl geht nichts hinaus.
- **Sonnenstrom übrig**: 10 Minuten lang genug Überschuss, 8 bis 18 Uhr, höchstens zweimal am Tag, mindestens 3 Stunden Abstand.
- **Zu viel auf einmal**: wenn die laufende Viertelstunde über die Grenze kommt, höchstens dreimal am Tag.

## Datenschutz
Alles bleibt am eigenen Server. Nur Sonnenprognose und Wetterjahr kommen von open-meteo.com, die App schickt dafür den
auf etwa 10 km gerundeten Standort. Abschaltbar mit `wetter_prognose`.

## Sensoren für das Energie Cockpit
`sensor.energie_berater_51_tipp` (Haus 27: `_27_`), `_beste_zeit`, `_grundlast`, `_monatsspitze`, `_speicher`
