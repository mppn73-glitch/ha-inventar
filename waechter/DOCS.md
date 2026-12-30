# Wächter

Prüft alle 10 Sekunden den Archer, den Hauptrouter, das Internet und den Wechselrichter. Bei einem Ausfall
steht dabei, wer vermutlich schuld ist. Die App stellt nichts um und schickt nichts nach außen, außer Pings an 8.8.8.8 und 1.1.1.1.

## Einrichten
1. Installieren, **In Seitenleiste anzeigen** einschalten, **Starten**. In Haus 27 vorher unter **Konfiguration** `haus` auf **H27** stellen.
2. Den Archer sucht die App selbst. Findet sie ihn nicht sicher, in der App unter **Einstellen** antippen.
3. Wird der Lenovo umgesteckt, unter **Einstellen** angeben, ob er am Archer oder am Hauptrouter hängt.

## So wird gemessen
- Ein Gerät gilt als ausgefallen, wenn es zweimal hintereinander nicht antwortet, also nach etwa 20 Sekunden.
- Zusätzlich zählt die App mit, ob die Kabelverbindung am Lenovo abreißt. Das passiert, wenn das Gerät am anderen Ende
  neu startet oder keinen Strom hat. Bleibt sie dabei bestehen, hängt sich das Gerät eher auf.
- Der Lenovo hängt am Kabel. Fällt nur das WLAN aus und das Gerät läuft weiter, sieht die App das nicht.
- Grau heißt: Der Wächter selbst lief nicht, zum Beispiel weil der Lenovo aus war.
- Gespeichert werden 30 Tage.
