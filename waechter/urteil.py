"""Aus dem, was gleichzeitig ausgefallen ist, eine Vermutung machen. Ohne Netzwerk, damit es prüfbar bleibt."""

KERN = ("archer", "router", "internet")


def urteil(weg, kabel, am_archer, archer_bekannt):
    """weg: ausgefallene Ziele, kabel: Kabelverbindung am Lenovo ist abgerissen. Liefert (schuld, titel, text)."""
    weg = set(weg)
    if kabel:
        if am_archer:
            return ("archer", "Archer war ganz weg",
                    "Die Kabelverbindung vom Lenovo zum Archer ist abgerissen. So sieht es aus, wenn der Archer neu startet oder "
                    "keinen Strom hat. Verdacht: sein Netzteil oder der Archer selbst, seltener das Kabel zum Lenovo.")
        return ("router", "Hauptrouter war ganz weg",
                "Die Kabelverbindung vom Lenovo zum Hauptrouter ist abgerissen. Er hat neu gestartet, keinen Strom gehabt, "
                "oder das Kabel sitzt schlecht.")
    if "router" in weg:
        if not am_archer:
            return ("router", "Hauptrouter antwortet nicht", "Das Kabel hatte Verbindung, der Hauptrouter hat aber nicht reagiert.")
        if "archer" in weg:
            return ("archer", "Archer hat sich aufgehängt",
                    "Die Kabelverbindung zum Archer war da, aber es ging nichts mehr durch. Das spricht für einen aufgehängten Archer.")
        if not archer_bekannt:
            return ("unklar", "Archer oder Hauptrouter",
                    "Beides ist möglich. Wähl unter Einstellen den Archer aus, dann kann ich es unterscheiden.")
        return ("router", "Hauptrouter oder Kabel dorthin",
                "Der Archer hat geantwortet, der Hauptrouter nicht. Verdacht: der Hauptrouter oder die Verbindung zwischen den beiden.")
    if "archer" in weg:
        if am_archer:
            return ("archer", "Archer reagiert nicht richtig",
                    "Er hat Daten weitergeleitet, aber selbst nicht geantwortet. Er ist überlastet oder hat eine neue Adresse bekommen.")
        return ("archer", "Archer ausgefallen",
                "Der Hauptrouter lief weiter, nur der Archer war weg. Verdacht: der Archer, sein Netzteil oder sein Kabel zum Hauptrouter.")
    if "internet" in weg:
        return ("internet", "Internet ausgefallen", "Im Haus lief alles. Verdacht: der Anbieter oder die Leitung zum Hauptrouter.")
    if "wechselrichter" in weg:
        return ("wechselrichter", "Wechselrichter nicht erreichbar",
                "Das Netz lief. Verdacht: der Dongle am Wechselrichter oder sein Kabel.")
    return ("", "Kurze Störung", "")
