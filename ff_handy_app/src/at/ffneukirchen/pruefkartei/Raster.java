package at.ffneukirchen.pruefkartei;

import java.io.ByteArrayOutputStream;

/**
 * Druckauftrag für Brother P-touch (PT-P710BT) nach der „Raster Command Reference PT-E550W/P750W/P710BT“.
 * Gleiche Befehle wie inventar_qr/app/ptouch.py, die dort am USB-Anschluss verwendet werden.
 */
final class Raster {
    private static final int KOPF = 128;
    private Raster() { }

    /** Bedruckbare Punkte je Bandbreite, 0 = unbekannt. */
    static int punkte(int mm) {
        switch (mm) {
            case 4: return 24;
            case 6: return 32;
            case 9: return 50;
            case 12: return 70;
            case 18: return 112;
            case 24: return 128;
            default: return 0;
        }
    }

    /** Verkleinert auf die Bandhöhe (Flächenmittel) und trennt in Schwarz und Weiß. Ergebnis [Spalte][Zeile]. */
    static boolean[][] schwarz(int[] argb, int b, int h, int ziel) {
        int zb = Math.max(1, Math.round((float) b * ziel / h));
        boolean[][] aus = new boolean[zb][ziel];
        for (int x = 0; x < zb; x++) {
            int x0 = x * b / zb, x1 = Math.max(x0 + 1, (x + 1) * b / zb);
            for (int y = 0; y < ziel; y++) {
                int y0 = y * h / ziel, y1 = Math.max(y0 + 1, (y + 1) * h / ziel);
                long summe = 0;
                for (int j = y0; j < y1; j++) for (int i = x0; i < x1; i++) {
                    int p = argb[j * b + i];
                    summe += (p >>> 24) < 128 ? 255 : ((p >> 16 & 255) * 3 + (p >> 8 & 255) * 6 + (p & 255)) / 10;
                }
                aus[x][y] = summe / ((long) (x1 - x0) * (y1 - y0)) < 128;
            }
        }
        return aus;
    }

    static byte[] auftrag(boolean[][] bild, int mm) {
        ByteArrayOutputStream o = new ByteArrayOutputStream();
        int n = bild.length, h = bild[0].length, versatz = KOPF / 2 - h / 2;
        for (int i = 0; i < 100; i++) o.write(0);
        dazu(o, 0x1b, 0x40);
        dazu(o, 0x1b, 0x69, 0x61, 0x01);
        dazu(o, 0x1b, 0x69, 0x7a, 0x84, 0, mm, 0, n & 255, n >> 8 & 255, n >> 16 & 255, n >> 24 & 255, 0, 0);
        dazu(o, 0x1b, 0x69, 0x4d, 0x40);
        dazu(o, 0x1b, 0x69, 0x41, 0x01);
        dazu(o, 0x1b, 0x69, 0x4b, 0x08);
        dazu(o, 0x1b, 0x69, 0x64, 0x0e, 0);
        dazu(o, 0x4d, 0x02);
        for (boolean[] spalte : bild) {
            byte[] z = new byte[16];
            boolean leer = true;
            for (int i = 0; i < h; i++) if (spalte[h - 1 - i]) {
                int p = versatz + i;
                z[15 - p / 8] |= (byte) (1 << p % 8);
                leer = false;
            }
            if (leer) o.write(0x5a);
            else {
                dazu(o, 0x47, 17, 0, 15);
                o.write(z, 0, 16);
            }
        }
        o.write(0x1a);
        return o.toByteArray();
    }

    /** Klartext zu den Fehlerbytes 8 und 9 der Statusmeldung, leer wenn alles passt. */
    static String fehler(byte[] s) {
        int a = s[8], b = s[9];
        if ((a & 0x01) != 0) return "Kein Band eingelegt";
        if ((a & 0x04) != 0) return "Das Band ist zu Ende";
        if ((a & 0x08) != 0) return "Das Schneidmesser ist blockiert";
        if ((a & 0x10) != 0) return "Der Akku vom Drucker ist leer";
        if ((a & 0x40) != 0) return "Der Drucker ist aus";
        if ((a & 0x80) != 0 || (b & 0x20) != 0) return "Der Drucker ist zu heiß, kurz warten";
        if ((b & 0x01) != 0) return "Falsches Band eingelegt";
        if ((b & 0x10) != 0) return "Die Abdeckung vom Drucker ist offen";
        return a != 0 || b != 0 ? "Der Drucker meldet einen Fehler" : "";
    }

    private static void dazu(ByteArrayOutputStream o, int... w) { for (int x : w) o.write(x); }
}
