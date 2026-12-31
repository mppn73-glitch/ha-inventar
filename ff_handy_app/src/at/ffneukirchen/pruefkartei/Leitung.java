package at.ffneukirchen.pruefkartei;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;

/**
 * Reicht Verbindungen von http://localhost:PORT an den Prüfkartei-Server weiter.
 * Android erlaubt die Live-Kamera nur auf „sicheren“ Seiten, und localhost zählt als sicher.
 */
final class Leitung {
    private static final int WUNSCH_PORT = 47298;
    private static ServerSocket tuer;
    private static volatile String host;
    private static volatile int port;

    private Leitung() {}

    static synchronized int starten(String zielHost, int zielPort) throws IOException {
        host = zielHost;
        port = zielPort;
        if (tuer == null || tuer.isClosed()) {
            InetAddress lokal = InetAddress.getByName("127.0.0.1");
            try {
                tuer = new ServerSocket(WUNSCH_PORT, 50, lokal);
            } catch (IOException belegt) {
                tuer = new ServerSocket(0, 50, lokal);
            }
            final ServerSocket t = tuer;
            faden(() -> {
                while (!t.isClosed()) {
                    try {
                        Socket s = t.accept();
                        faden(() -> verbinden(s));
                    } catch (IOException e) {
                        if (t.isClosed()) return;
                    }
                }
            });
        }
        return tuer.getLocalPort();
    }

    private static void verbinden(Socket innen) {
        Socket aussen = new Socket();
        try {
            aussen.connect(new InetSocketAddress(host, port), 8000);
            aussen.setSoTimeout(180000);
            innen.setTcpNoDelay(true);
            aussen.setTcpNoDelay(true);
            faden(() -> pumpen(innen, aussen));
            pumpen(aussen, innen);
        } catch (IOException e) {
            zu(innen);
            zu(aussen);
        }
    }

    private static void pumpen(Socket von, Socket nach) {
        byte[] b = new byte[32768];
        try {
            InputStream in = von.getInputStream();
            OutputStream out = nach.getOutputStream();
            int n;
            while ((n = in.read(b)) > 0) {
                out.write(b, 0, n);
                out.flush();
            }
            nach.shutdownOutput();
        } catch (IOException e) {
            zu(von);
            zu(nach);
        }
        if (von.isOutputShutdown() || nach.isInputShutdown()) {
            zu(von);
            zu(nach);
        }
    }

    private static void zu(Socket s) {
        try { s.close(); } catch (IOException ignoriert) { }
    }

    private static void faden(Runnable r) {
        Thread t = new Thread(r);
        t.setDaemon(true);
        t.start();
    }
}
