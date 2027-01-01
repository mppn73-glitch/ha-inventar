package at.ffneukirchen.pruefkartei;

import android.annotation.SuppressLint;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothSocket;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.List;
import java.util.Locale;
import java.util.UUID;

/** Druckt Etiketten per Bluetooth auf dem Brother PT-P710BT. Läuft in einem eigenen Thread. */
@SuppressLint("MissingPermission")
final class Etikettendrucker {
    interface Melder { void stand(int fertig, int gesamt); }

    private static final UUID SERIELL = UUID.fromString("00001101-0000-1000-8000-00805F9B34FB");
    private Etikettendrucker() { }

    /** Der am Gerät gekoppelte Brother-Drucker oder null. */
    static BluetoothDevice suchen(BluetoothAdapter a) {
        for (BluetoothDevice d : a.getBondedDevices()) {
            String n = d.getName();
            if (n != null && n.toUpperCase(Locale.ROOT).startsWith("PT-P710BT")) return d;
        }
        return null;
    }

    static void drucken(BluetoothDevice d, List<byte[]> bilder, Melder m) throws IOException {
        try (BluetoothSocket s = d.createRfcommSocketToServiceRecord(SERIELL)) {
            try {
                s.connect();
            } catch (IOException e) {
                throw new IOException("Der Drucker antwortet nicht. Ist er eingeschaltet und in der Nähe? Die Brother-App bitte schließen und ein USB-Kabel abziehen.");
            }
            OutputStream o = s.getOutputStream();
            InputStream i = s.getInputStream();
            for (int n = 0; n < bilder.size(); n++) {
                o.write(new byte[100]);
                o.write(new byte[]{0x1b, 0x40});
                leeren(i);
                o.write(new byte[]{0x1b, 0x69, 0x53});
                o.flush();
                byte[] st = status(i, 5000);
                if (st == null) throw new IOException("Der Drucker meldet sich nicht. Bitte aus- und wieder einschalten.");
                pruefen(st);
                int mm = st[10] & 255, punkte = Raster.punkte(mm);
                if (punkte == 0) throw new IOException("Kein passendes Band erkannt (" + mm + " mm)");
                Bitmap b = BitmapFactory.decodeByteArray(bilder.get(n), 0, bilder.get(n).length);
                if (b == null) throw new IOException("Das Etikett konnte nicht gelesen werden");
                int w = b.getWidth(), h = b.getHeight();
                int[] px = new int[w * h];
                b.getPixels(px, 0, w, 0, 0, w, h);
                o.write(Raster.auftrag(Raster.schwarz(px, w, h, punkte), mm));
                o.flush();
                long ende = System.currentTimeMillis() + 40000;
                boolean fertig = false;
                while (!fertig && System.currentTimeMillis() < ende) {
                    st = status(i, 2000);
                    if (st == null) continue;
                    pruefen(st);
                    fertig = st[18] == 0x01;
                }
                if (!fertig) throw new IOException("Keine Fertig-Meldung vom Drucker. Bitte nachsehen, ob das Etikett herausgekommen ist.");
                m.stand(n + 1, bilder.size());
            }
        }
    }

    private static void pruefen(byte[] st) throws IOException {
        String f = Raster.fehler(st);
        if (!f.isEmpty()) throw new IOException(f);
    }

    private static void leeren(InputStream i) throws IOException {
        warten(200);
        while (i.available() > 0) if (i.read() < 0) return;
    }

    /** Liest eine Statusmeldung (32 Bytes, beginnt mit 80 20) oder null, wenn rechtzeitig keine kommt. */
    private static byte[] status(InputStream i, int ms) throws IOException {
        long ende = System.currentTimeMillis() + ms;
        byte[] s = new byte[32];
        int n = 0;
        while (System.currentTimeMillis() < ende) {
            if (i.available() == 0) { warten(40); continue; }
            int b = i.read();
            if (b < 0) return null;
            if (n == 0 && b != 0x80) continue;
            if (n == 1 && b != 0x20) { n = b == 0x80 ? 1 : 0; continue; }
            s[n++] = (byte) b;
            if (n == 32) return s;
        }
        return null;
    }

    private static void warten(int ms) {
        try { Thread.sleep(ms); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
    }
}
