# FF Prüfkartei als Android-App

Zeigt die FF Prüfkartei als eigene App (ohne Adresszeile, mit Live-Kamera, Drucken und Speichern).
Die Inhalte kommen vom Server, neue Versionen der Prüfkartei erscheinen also von selbst.

- GitHub baut und testet die App (`.github/workflows/handy-app.yml`), das Ergebnis liegt im Zweig `handy-app-paket`.
- Dieses Paket ist unsigniert und enthält keine Serveradresse. Beim ersten Start fragt die App danach.
  Eine Zeile in `assets/server.txt` im Paket gibt die Adresse vor.
- Für ein Update `versionCode` im Manifest erhöhen und mit demselben Schlüssel signieren.
