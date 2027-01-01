package at.ffneukirchen.pruefkartei;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.content.ActivityNotFoundException;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.ParcelFileDescriptor;
import android.print.PageRange;
import android.provider.Settings;
import android.print.PrintAttributes;
import android.print.PrintDocumentAdapter;
import android.print.PrintManager;
import android.provider.MediaStore;
import android.text.InputType;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Zeigt die FF Prüfkartei als eigene App: Vollbild, Live-Kamera, Drucken, Dateien speichern. */
public class MainActivity extends Activity {
    private static final int WAHL_DATEI = 1;
    private static final int RECHT_KAMERA = 2;
    private static final int RECHT_BLUETOOTH = 3;

    private WebView web;
    private LinearLayout meldung;
    private TextView meldungText;
    private String start = "";
    private boolean fehler;
    private ValueCallback<Uri[]> dateiZiel;
    private PermissionRequest kameraFrage;
    private List<byte[]> etikettenWarten;
    private final AtomicBoolean druckt = new AtomicBoolean();
    /** Nur das Hauptfenster kennt dieses Kennwort; eingebettete fremde Seiten können keine Dateien ablegen. */
    private final String kennwort = UUID.randomUUID().toString();

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        FrameLayout rahmen = new FrameLayout(this);
        web = new WebView(this);
        web.setBackgroundColor(getColor(R.color.grund));
        rahmen.addView(web, new FrameLayout.LayoutParams(-1, -1));
        rahmen.addView(meldungBauen(), new FrameLayout.LayoutParams(-1, -1));
        setContentView(rahmen);

        if ((getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0) WebView.setWebContentsDebuggingEnabled(true);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setTextZoom(100);
        web.addJavascriptInterface(new Bruecke(), "FFApp");
        web.setWebViewClient(new Seite());
        web.setWebChromeClient(new Fenster());
        web.setDownloadListener((url, agent, inhalt, mime, laenge) -> speichern(url, mime));

        if (adresse().isEmpty() || istAdresswunsch(getIntent())) adresseFragen(); else laden();
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        if (istAdresswunsch(i)) adresseFragen();
    }

    private static boolean istAdresswunsch(Intent i) {
        return i != null && "at.ffneukirchen.pruefkartei.ADRESSE".equals(i.getAction());
    }

    @Override
    protected void onDestroy() {
        web.destroy();
        super.onDestroy();
    }

    // ------------------------------------------------------------ Adresse
    private SharedPreferences ablage() { return getSharedPreferences("app", MODE_PRIVATE); }

    private String adresse() {
        String a = ablage().getString("adresse", "");
        if (!a.isEmpty()) return a;
        try (BufferedReader r = new BufferedReader(new InputStreamReader(getAssets().open("server.txt"), StandardCharsets.UTF_8))) {
            String z = r.readLine();
            return z == null ? "" : ordnen(z);
        } catch (IOException keineVorgabe) {
            return "";
        }
    }

    /** „100.1.2.3“ wird zu „http://100.1.2.3:8098“. Leer, wenn es keine brauchbare Adresse ist. */
    static String ordnen(String a) {
        a = a == null ? "" : a.trim();
        if (a.isEmpty()) return "";
        if (!a.contains("://")) a = "http://" + a;
        Uri u = Uri.parse(a);
        String h = u.getHost(), art = u.getScheme() == null ? "" : u.getScheme().toLowerCase(Locale.ROOT);
        if (h == null || h.isEmpty() || h.contains(" ") || !(art.equals("http") || art.equals("https"))) return "";
        int p = u.getPort();
        if (p < 0 && art.equals("http")) p = 8098;
        return art + "://" + h + (p < 0 ? "" : ":" + p);
    }

    private void adresseFragen() {
        EditText feld = new EditText(this);
        feld.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        feld.setSingleLine(true);
        feld.setHint("z. B. 100.12.34.56:8098");
        feld.setText(adresse());
        FrameLayout f = new FrameLayout(this);
        f.setPadding(dp(22), dp(8), dp(22), 0);
        f.addView(feld);
        new AlertDialog.Builder(this).setTitle("Adresse der Prüfkartei").setView(f)
            .setMessage("Die Adresse bekommst du vom Administrator.")
            .setPositiveButton("Verbinden", (d, w) -> {
                String neu = ordnen(feld.getText().toString());
                if (neu.isEmpty()) {
                    Toast.makeText(this, "Das ist keine gültige Adresse", Toast.LENGTH_LONG).show();
                    zeigeMeldung("Noch keine gültige Adresse eingetragen.");
                } else {
                    ablage().edit().putString("adresse", neu).apply();
                    laden();
                }
            })
            .setNegativeButton("Abbrechen", (d, w) -> { if (start.isEmpty()) zeigeMeldung("Noch keine Adresse eingetragen."); })
            .setOnCancelListener(d -> { if (start.isEmpty()) zeigeMeldung("Noch keine Adresse eingetragen."); })
            .show();
    }

    private void laden() {
        String a = adresse();
        if (a.isEmpty()) { adresseFragen(); return; }
        fehler = false;
        if (a.startsWith("https://")) {
            start = a + "/";
            web.loadUrl(start);
            return;
        }
        Uri u = Uri.parse(a);
        new Thread(() -> {
            try {
                int p = Leitung.starten(u.getHost(), u.getPort());
                runOnUiThread(() -> { start = "http://localhost:" + p + "/"; web.loadUrl(start); });
            } catch (IOException e) {
                runOnUiThread(() -> zeigeMeldung("Die App konnte die Verbindung nicht aufbauen."));
            }
        }).start();
    }

    private boolean eigene(Uri u) {
        Uri s = Uri.parse(start);
        return u != null && s.getHost() != null && s.getHost().equals(u.getHost()) && s.getPort() == u.getPort()
            && s.getScheme().equals(u.getScheme());
    }

    // ------------------------------------------------------------ Meldung „keine Verbindung“
    private View meldungBauen() {
        meldung = new LinearLayout(this);
        meldung.setOrientation(LinearLayout.VERTICAL);
        meldung.setGravity(Gravity.CENTER);
        meldung.setPadding(dp(28), dp(28), dp(28), dp(28));
        meldung.setBackgroundColor(getColor(R.color.grund));
        meldung.setVisibility(View.GONE);
        TextView titel = new TextView(this);
        titel.setText("Keine Verbindung zur Prüfkartei");
        titel.setTextSize(22);
        titel.setTextColor(Color.WHITE);
        titel.setGravity(Gravity.CENTER);
        meldungText = new TextView(this);
        meldungText.setTextSize(16);
        meldungText.setTextColor(0xFFCBD5E1);
        meldungText.setGravity(Gravity.CENTER);
        meldungText.setPadding(0, dp(12), 0, dp(20));
        meldung.addView(titel);
        meldung.addView(meldungText);
        knopf("Nochmals versuchen", v -> laden());
        knopf("Tailscale öffnen", v -> {
            Intent i = getPackageManager().getLaunchIntentForPackage("com.tailscale.ipn");
            if (i == null) i = new Intent(Intent.ACTION_VIEW, Uri.parse("https://play.google.com/store/apps/details?id=com.tailscale.ipn"));
            oeffnen(i);
        });
        knopf("Adresse ändern", v -> adresseFragen());
        return meldung;
    }

    private void knopf(String text, View.OnClickListener was) {
        Button k = new Button(this);
        k.setText(text);
        k.setAllCaps(false);
        k.setTextSize(17);
        k.setOnClickListener(was);
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(dp(280), dp(56));
        p.topMargin = dp(8);
        meldung.addView(k, p);
    }

    private void zeigeMeldung(String text) {
        meldungText.setText(text);
        meldung.setVisibility(View.VISIBLE);
    }

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    private void oeffnen(Intent i) {
        try { startActivity(i); } catch (ActivityNotFoundException e) {
            Toast.makeText(this, "Dafür ist keine passende App installiert", Toast.LENGTH_LONG).show();
        }
    }

    // ------------------------------------------------------------ Seite
    private final class Seite extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
            Uri u = r.getUrl();
            if (!r.isForMainFrame() || eigene(u) || "blob".equals(u.getScheme())) return false;
            String art = u.getScheme() == null ? "" : u.getScheme();
            if (art.equals("http") || art.equals("https") || art.equals("tel") || art.equals("mailto") || art.equals("geo"))
                oeffnen(new Intent(Intent.ACTION_VIEW, u));
            return true;
        }

        @Override
        public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
            if (!r.isForMainFrame() || !eigene(r.getUrl())) return;
            fehler = true;
            zeigeMeldung("Ist Tailscale am Handy eingeschaltet?\n\nAdresse: " + adresse());
        }

        @Override
        public void onPageFinished(WebView v, String url) {
            if (fehler || !eigene(Uri.parse(url))) return;
            meldung.setVisibility(View.GONE);
            v.evaluateJavascript("(function(){var c=document.createElement('style');c.textContent='@media print{html,body{height:auto!important;min-height:0!important}#print-root .pk-page{height:208mm!important}#print-root .pk-page.kb{height:295mm!important}#print-root .pk-page:last-child{break-after:avoid!important;page-break-after:avoid!important}}';document.head.appendChild(c);window.print=function(){FFApp.drucken('" + kennwort + "')};window.ffEtikett=function(j){FFApp.etiketten('" + kennwort + "',j)};"
                + "document.addEventListener('load',function(e){if(e.target&&e.target.tagName==='IFRAME'){try{e.target.contentWindow.print=function(){alert('Drucken geht hier in der Handy-App nicht. Bitte am PC oder Tablet im Browser drucken.')}}catch(x){}}},true)})()", null);
        }
    }

    private final class Fenster extends WebChromeClient {
        @Override
        public void onPermissionRequest(PermissionRequest r) {
            runOnUiThread(() -> {
                boolean kamera = false;
                for (String was : r.getResources()) kamera |= PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(was);
                if (!kamera || !eigene(r.getOrigin())) { r.deny(); return; }
                if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                    r.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
                } else {
                    kameraFrage = r;
                    requestPermissions(new String[]{Manifest.permission.CAMERA}, RECHT_KAMERA);
                }
            });
        }

        @Override
        public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> ziel, FileChooserParams p) {
            if (dateiZiel != null) dateiZiel.onReceiveValue(null);
            dateiZiel = ziel;
            List<String> arten = new ArrayList<>();
            for (String a : p.getAcceptTypes()) for (String t : a.split(",")) if (t.trim().contains("/")) arten.add(t.trim());
            Intent i = new Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE);
            // Sicherungen (.json) meldet Android je nach Quelle verschieden, darum dort alles zeigen
            boolean alles = arten.isEmpty() || arten.contains("application/json");
            i.setType(!alles && arten.size() == 1 ? arten.get(0) : "*/*");
            if (!alles && arten.size() > 1) i.putExtra(Intent.EXTRA_MIME_TYPES, arten.toArray(new String[0]));
            try {
                startActivityForResult(i, WAHL_DATEI);
            } catch (ActivityNotFoundException e) {
                dateiZiel = null;
                return false;
            }
            return true;
        }
    }

    @Override
    protected void onActivityResult(int was, int ergebnis, Intent daten) {
        super.onActivityResult(was, ergebnis, daten);
        if (was != WAHL_DATEI || dateiZiel == null) return;
        Uri u = ergebnis == RESULT_OK && daten != null ? daten.getData() : null;
        dateiZiel.onReceiveValue(u == null ? null : new Uri[]{u});
        dateiZiel = null;
    }

    @Override
    public void onRequestPermissionsResult(int was, String[] rechte, int[] antwort) {
        super.onRequestPermissionsResult(was, rechte, antwort);
        if (was == RECHT_BLUETOOTH) {
            List<byte[]> l = etikettenWarten;
            etikettenWarten = null;
            if (l == null) return;
            if (antwort.length > 0 && antwort[0] == PackageManager.PERMISSION_GRANTED) etikettenDrucken(l);
            else druckMeldung("fehler", "Ohne Erlaubnis „Geräte in der Nähe“ kann die App nicht drucken. Ändern: Einstellungen → Apps → FF Neukirchen → Berechtigungen");
            return;
        }
        if (was != RECHT_KAMERA || kameraFrage == null) return;
        if (antwort.length > 0 && antwort[0] == PackageManager.PERMISSION_GRANTED) {
            kameraFrage.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
        } else {
            kameraFrage.deny();
            Toast.makeText(this, "Ohne Kamera-Erlaubnis geht kein Foto. Ändern: Handy-Einstellungen → Apps → FF Prüfkartei → Berechtigungen", Toast.LENGTH_LONG).show();
        }
        kameraFrage = null;
    }

    // ------------------------------------------------------------ Zurück-Taste
    @Override
    public void onBackPressed() {
        if (meldung.getVisibility() == View.VISIBLE) { moveTaskToBack(true); return; }
        web.evaluateJavascript("(function(){var g=function(i){return document.getElementById(i)},"
            + "da=function(e){return e&&e.getClientRects().length>0};"
            + "try{var k=g('lcam');if(k&&k.classList.contains('an')){k.querySelector('[data-a=weg]').click();return 1}"
            + "var z=['qr-close','sig-modal-cancel','preview-close'];for(var i=0;i<z.length;i++){if(da(g(z[i]))){g(z[i]).click();return 1}}"
            + "var s=__ff.state();if(da(g('main-panel'))&&s.activeView!=='desktop'){__ff.go(s.activeView==='category'||s.activeView==='unterschriften'?'blaetter':'desktop');return 1}"
            + "if(s.activeView==='ausschank'){__ff.go('desktop');return 1}}catch(e){}return 0})()",
            r -> { if (!"1".equals(r)) moveTaskToBack(true); });
    }

    // ------------------------------------------------------------ Dateien und Drucken
    private void speichern(String url, String mime) {
        if (!url.startsWith("blob:")) {
            Uri u = Uri.parse(url);
            if ("http".equals(u.getScheme()) || "https".equals(u.getScheme())) oeffnen(new Intent(Intent.ACTION_VIEW, u));
            return;
        }
        if (!url.startsWith("blob:" + start)) return;
        web.evaluateJavascript("fetch(" + org.json.JSONObject.quote(url) + ").then(function(r){return r.blob()}).then(function(b){"
            + "var f=new FileReader();f.onload=function(){FFApp.datei('" + kennwort + "',b.type||'',String(f.result).split(',')[1]||'')};f.readAsDataURL(b)})"
            + ".catch(function(){alert('Datei konnte nicht gespeichert werden')})", null);
    }

    private final class Bruecke {
        @JavascriptInterface
        public void drucken(String k) {
            if (kennwort.equals(k)) runOnUiThread(MainActivity.this::druckStarten);
        }

        /** Liste von Etikett-Bildern (PNG, Base64) als JSON */
        @JavascriptInterface
        public void etiketten(String k, String json) {
            if (!kennwort.equals(k)) return;
            List<byte[]> l = new ArrayList<>();
            try {
                JSONArray a = new JSONArray(json);
                for (int i = 0; i < a.length() && i < 200; i++) l.add(Base64.decode(a.getString(i), Base64.DEFAULT));
            } catch (JSONException | IllegalArgumentException e) {
                l.clear();
            }
            runOnUiThread(() -> {
                if (l.isEmpty()) druckMeldung("fehler", "Kein Etikett zum Drucken"); else etikettenDrucken(l);
            });
        }

        @JavascriptInterface
        public void datei(String k, String mime, String b64) {
            if (!kennwort.equals(k)) return;
            String m = mime.split(";")[0].trim();
            String tag = new SimpleDateFormat("yyyy-MM-dd_HH-mm", Locale.ROOT).format(new Date());
            String name = m.equals("application/json") ? "FF_Pruefkartei_Backup_" + tag + ".json"
                : m.equals("text/csv") ? "Ausschank_" + tag + ".csv"
                : m.equals("application/pdf") ? "Bedienungsanleitung_" + tag + ".pdf" : "FF_Pruefkartei_" + tag;
            ContentValues w = new ContentValues();
            w.put(MediaStore.Downloads.DISPLAY_NAME, name);
            w.put(MediaStore.Downloads.MIME_TYPE, m.isEmpty() ? "application/octet-stream" : m);
            Uri ziel = null;
            try {
                ziel = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, w);
                if (ziel == null) throw new IOException("kein Speicherort");
                try (OutputStream o = getContentResolver().openOutputStream(ziel)) {
                    if (o == null) throw new IOException("kein Zugriff");
                    o.write(Base64.decode(b64, Base64.DEFAULT));
                }
            } catch (IOException | RuntimeException e) {
                if (ziel != null) getContentResolver().delete(ziel, null, null);
                runOnUiThread(() -> Toast.makeText(MainActivity.this, "Speichern hat nicht geklappt", Toast.LENGTH_LONG).show());
                return;
            }
            final Uri fertig = ziel;
            runOnUiThread(() -> {
                Toast.makeText(MainActivity.this, "Unter „Downloads“ gespeichert: " + name, Toast.LENGTH_LONG).show();
                if (m.equals("application/pdf"))
                    oeffnen(new Intent(Intent.ACTION_VIEW).setDataAndType(fertig, m).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
            });
        }
    }

    /** art: stand, fertig oder fehler */
    private void druckMeldung(String art, String text) {
        runOnUiThread(() -> web.evaluateJavascript("window.ffDruck&&ffDruck(" + JSONObject.quote(art) + "," + JSONObject.quote(text) + ")", null));
    }

    private void etikettenDrucken(List<byte[]> l) {
        BluetoothManager bm = (BluetoothManager) getSystemService(Context.BLUETOOTH_SERVICE);
        BluetoothAdapter a = bm == null ? null : bm.getAdapter();
        if (a == null) { druckMeldung("fehler", "Dieses Gerät hat kein Bluetooth"); return; }
        if (Build.VERSION.SDK_INT >= 31 && checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
            etikettenWarten = l;
            requestPermissions(new String[]{Manifest.permission.BLUETOOTH_CONNECT}, RECHT_BLUETOOTH);
            return;
        }
        if (!a.isEnabled()) { druckMeldung("fehler", "Bluetooth ist ausgeschaltet"); bluetoothZeigen("Bluetooth ist ausgeschaltet. Bitte einschalten und dann nochmal drucken."); return; }
        BluetoothDevice d;
        try { d = Etikettendrucker.suchen(a); } catch (SecurityException e) { d = null; }
        if (d == null) {
            druckMeldung("fehler", "Der Brother-Drucker ist noch nicht gekoppelt");
            bluetoothZeigen("Der Brother PT-P710BT ist noch nicht gekoppelt. Das ist nur einmal nötig:\n\n1. Drucker einschalten\n2. Unten auf „Bluetooth öffnen“ tippen\n3. Bei den verfügbaren Geräten PT-P710BT antippen und koppeln\n4. Zurück zur App und nochmal drucken");
            return;
        }
        if (!druckt.compareAndSet(false, true)) { druckMeldung("stand", "Es wird gerade noch gedruckt …"); return; }
        final BluetoothDevice geraet = d;
        druckMeldung("stand", "Verbinde mit dem Drucker …");
        new Thread(() -> {
            final int[] n = {0};
            try {
                Etikettendrucker.drucken(geraet, l, (fertig, gesamt) -> {
                    n[0] = fertig;
                    if (fertig < gesamt) druckMeldung("stand", fertig + " von " + gesamt + " gedruckt …");
                });
                druckMeldung("fertig", l.size() == 1 ? "Etikett gedruckt" : l.size() + " Etiketten gedruckt");
            } catch (IOException | RuntimeException e) {
                String t = e instanceof IOException && e.getMessage() != null ? e.getMessage() : "Drucken hat nicht geklappt";
                druckMeldung("fehler", t + (l.size() > 1 ? " (" + n[0] + " von " + l.size() + " gedruckt)" : ""));
            } finally {
                druckt.set(false);
            }
        }).start();
    }

    private void bluetoothZeigen(String text) {
        new AlertDialog.Builder(this).setTitle("Etikettendrucker").setMessage(text)
            .setPositiveButton("Bluetooth öffnen", (x, w) -> oeffnen(new Intent(Settings.ACTION_BLUETOOTH_SETTINGS)))
            .setNegativeButton("Schließen", null).show();
    }

    private void druckStarten() {
        PrintDocumentAdapter seite = web.createPrintDocumentAdapter("FF Prüfkartei");
        PrintDocumentAdapter mitEnde = new PrintDocumentAdapter() {
            @Override public void onStart() { seite.onStart(); }
            @Override public void onLayout(PrintAttributes alt, PrintAttributes neu, CancellationSignal c, LayoutResultCallback r, Bundle b) {
                seite.onLayout(alt, neu, c, r, b);
            }
            @Override public void onWrite(PageRange[] s, ParcelFileDescriptor z, CancellationSignal c, WriteResultCallback r) {
                seite.onWrite(s, z, c, r);
            }
            @Override public void onFinish() {
                seite.onFinish();
                web.evaluateJavascript("window.dispatchEvent(new Event('afterprint'))", null);
            }
        };
        PrintAttributes a = new PrintAttributes.Builder().setMediaSize(PrintAttributes.MediaSize.ISO_A4.asLandscape())
            .setMinMargins(PrintAttributes.Margins.NO_MARGINS).build();
        ((PrintManager) getSystemService(Context.PRINT_SERVICE)).print("FF Prüfkartei", mitEnde, a);
    }
}
