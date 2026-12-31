package nl.kiek.remote;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.HapticFeedbackConstants;
import android.view.KeyEvent;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;

import com.google.mlkit.vision.barcode.common.Barcode;
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions;
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning;

import org.json.JSONArray;
import org.json.JSONObject;

import java.net.URLEncoder;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * One full-screen web view. It shows the bundled welcome screen (finds the TV)
 * or the remote that the Pi serves. A small bridge adds what a web page can't
 * do on its own: haptics, the clipboard, finding the TV and the phone's buttons.
 */
public class MainActivity extends Activity {
    private static final int REQ_FILE = 1;
    private static final String SETUP = "file:///android_asset/setup.html";
    private static final int BG = Color.parseColor("#0b0f14");

    private FrameLayout root;
    private WebView web;
    private Discovery discovery;
    private ValueCallback<Uri[]> fileCallback;
    private boolean onRemote = false;
    private boolean firstRun;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Window w = getWindow();
        w.setBackgroundDrawable(new android.graphics.drawable.ColorDrawable(BG));
        if (Build.VERSION.SDK_INT < 35) {
            w.setStatusBarColor(BG);
            w.setNavigationBarColor(BG);
        }
        discovery = new Discovery(this);
        firstRun = Api.base(this) == null;

        root = new FrameLayout(this);
        root.setBackgroundColor(BG);
        web = buildWebView();
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        setContentView(root);

        // Draw behind the system bars, and pad by their size (plus the keyboard).
        if (Build.VERSION.SDK_INT >= 30) {
            w.setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((v, insets) -> {
                Insets i = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime() | WindowInsets.Type.displayCutout());
                v.setPadding(i.left, i.top, i.right, i.bottom);
                return WindowInsets.CONSUMED;
            });
        }

        if (!openLink(getIntent())) {
            if (firstRun) showSetup(null);
            else showRemote();
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        openLink(intent);
    }

    /**
     * kiek://connect?address=http://192.168.1.50:8080&token=abc, from the "Open app"
     * button on the remote page in the phone's browser: connect to that TV with that password.
     */
    private boolean openLink(Intent in) {
        Uri u = in == null ? null : in.getData();
        if (u == null || !"kiek".equals(u.getScheme())) return false;
        String address = u.getQueryParameter("address");
        if (address == null || address.trim().isEmpty()) return false;
        String token = u.getQueryParameter("token");
        String url = SETUP + "#address=" + enc(address) + "&token=" + enc(token == null ? "" : token);
        onRemote = false;
        web.loadUrl(url);
        return true;
    }

    private static String enc(String s) {
        try {
            return URLEncoder.encode(s, "UTF-8").replace("+", "%20");
        } catch (Exception e) {
            return "";
        }
    }

    // ------------------------------------------------------------ pages
    private WebView buildWebView() {
        WebView v = new WebView(this);
        v.setBackgroundColor(BG);
        v.setOverScrollMode(View.OVER_SCROLL_NEVER);
        WebSettings s = v.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setTextZoom(100);
        v.addJavascriptInterface(new Bridge(), "Android");
        v.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                String url = req.getUrl().toString();
                String base = Api.base(MainActivity.this);
                if (url.startsWith("file:///android_asset/") || (base != null && url.startsWith(base))) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, req.getUrl()));  // e.g. the APK download
                } catch (Exception ignored) {
                }
                return true;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame() && onRemote) {
                    showSetup("Couldn’t reach your TV at " + Api.base(MainActivity.this).replace("http://", "") + ". Searching again…");
                }
            }
        });
        v.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> cb, FileChooserParams params) {
                if (fileCallback != null) fileCallback.onReceiveValue(null);
                fileCallback = cb;
                try {
                    startActivityForResult(params.createIntent(), REQ_FILE);
                } catch (Exception e) {
                    fileCallback = null;
                    return false;
                }
                return true;
            }
        });
        return v;
    }

    private void showRemote() {
        discovery.stop();
        onRemote = true;
        web.loadUrl(Api.remoteUrl(this));
    }

    private void showSetup(String message) {
        onRemote = false;
        web.loadUrl(message == null ? SETUP : SETUP + "#msg=" + enc(message));
    }

    private void js(String code) {
        runOnUiThread(() -> web.evaluateJavascript(code, null));
    }

    private static JSONArray tvList(Map<String, String> tvs) {
        JSONArray a = new JSONArray();
        for (Map.Entry<String, String> e : tvs.entrySet()) {
            try {
                a.put(new JSONObject().put("name", e.getKey()).put("base", e.getValue()));
            } catch (Exception ignored) {
            }
        }
        return a;
    }

    // ------------------------------------------------------------ bridge for the pages
    private class Bridge {
        @JavascriptInterface
        public void haptic(String kind) {
            runOnUiThread(() -> {
                int c = HapticFeedbackConstants.KEYBOARD_TAP;
                if ("confirm".equals(kind)) c = Build.VERSION.SDK_INT >= 30 ? HapticFeedbackConstants.CONFIRM : HapticFeedbackConstants.VIRTUAL_KEY;
                else if ("reject".equals(kind)) c = Build.VERSION.SDK_INT >= 30 ? HapticFeedbackConstants.REJECT : HapticFeedbackConstants.LONG_PRESS;
                web.performHapticFeedback(c);
            });
        }

        @JavascriptInterface
        public String clipboard() {
            final String[] out = {""};
            CountDownLatch done = new CountDownLatch(1);
            runOnUiThread(() -> {
                try {
                    ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                    ClipData clip = cm.getPrimaryClip();
                    if (clip != null && clip.getItemCount() > 0) {
                        CharSequence t = clip.getItemAt(0).coerceToText(MainActivity.this);
                        if (t != null) out[0] = t.toString();
                    }
                } catch (Exception ignored) {
                }
                done.countDown();
            });
            try {
                done.await(2, TimeUnit.SECONDS);
            } catch (InterruptedException ignored) {
            }
            return out[0];
        }

        @JavascriptInterface
        public String appVersion() {
            try {
                return "version " + getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
            } catch (Exception e) {
                return "this app";
            }
        }

        @JavascriptInterface
        public void changeTv() {
            runOnUiThread(() -> showSetup(null));
        }

        /** The remote page got "401": the TV has a (new) password. */
        @JavascriptInterface
        public void needPassword() {
            runOnUiThread(() -> {
                if (onRemote) showSetup("Your TV has a new password. Scan the QR code on the TV to connect again.");
            });
        }

        @JavascriptInterface
        public String savedAddress() {
            String b = Api.base(MainActivity.this);
            return b == null ? "" : b;
        }

        @JavascriptInterface
        public String savedToken() {
            return Api.token(MainActivity.this);
        }

        @JavascriptInterface
        public void search() {
            runOnUiThread(() -> discovery.start(new Discovery.Listener() {
                @Override
                public void onFound(Map<String, String> tvs) {
                    js("lc.found(" + tvList(tvs) + ")");
                }

                @Override
                public void onFinished(Map<String, String> tvs) {
                    js("lc.searchDone(" + tvList(tvs) + ")");
                    // First time and exactly one TV: just connect to it.
                    if (firstRun && tvs.size() == 1) {
                        String base = tvs.values().iterator().next();
                        js("connect(" + JSONObject.quote(base) + ", '', document.querySelector('.tvcard'))");
                    }
                }
            }, 6000));
        }

        /** Scan the TV's QR code (http://<tv>:8080/#token=...): connects without typing the password. */
        @JavascriptInterface
        public void scan() {
            runOnUiThread(() -> {
                firstRun = false;  // the user is connecting: don't also connect to the only TV found
                try {
                    GmsBarcodeScanning.getClient(MainActivity.this, new GmsBarcodeScannerOptions.Builder()
                                    .setBarcodeFormats(Barcode.FORMAT_QR_CODE).enableAutoZoom().build())
                            .startScan()
                            .addOnSuccessListener(code -> js("lc.scanned(" + JSONObject.quote(String.valueOf(code.getRawValue())) + ")"))
                            .addOnFailureListener(e -> js("lc.scanFailed()"));
                } catch (Exception e) {
                    js("lc.scanFailed()");
                }
            });
        }

        @JavascriptInterface
        public void connect(String address, String typedToken) {
            // a pasted link from the TV's QR code carries the password: http://<tv>:8080/#token=...
            String linkToken = Api.tokenIn(address);
            String token = typedToken == null || typedToken.trim().isEmpty()
                    ? (linkToken == null ? "" : linkToken) : typedToken.trim();
            String base = Api.normalize(address);
            String oldBase = Api.base(MainActivity.this), oldToken = Api.token(MainActivity.this);
            new Thread(() -> {
                Api.save(MainActivity.this, base, token);
                String error = null;
                try {
                    java.net.HttpURLConnection con = Api.open(MainActivity.this, "/api/status", "GET");
                    int code = con.getResponseCode();
                    if (code == 401) error = token.isEmpty()
                            ? "Scan the QR code on your TV to connect."
                            : "Wrong password for this TV. Scan the QR code on the TV instead.";
                    else if (code != 200) error = "That doesn’t look like a Kiek TV.";
                    con.disconnect();
                } catch (Exception e) {
                    error = "Can’t reach " + base.replace("http://", "") + ".";
                }
                if (error == null) {
                    firstRun = false;
                    runOnUiThread(MainActivity.this::showRemote);
                } else {
                    if (oldBase != null) Api.save(MainActivity.this, oldBase, oldToken);
                    else Api.prefs(MainActivity.this).edit().remove("base").apply();
                    js("lc.connectFailed(" + JSONObject.quote(error) + ", " + JSONObject.quote(base) + ")");
                }
            }).start();
        }
    }

    // ------------------------------------------------------------ phone buttons
    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        int k = e.getKeyCode();
        if (onRemote && (k == KeyEvent.KEYCODE_VOLUME_UP || k == KeyEvent.KEYCODE_VOLUME_DOWN)) {
            if (e.getAction() == KeyEvent.ACTION_DOWN) {
                try {
                    Api.postAsync(this, "/api/key", new JSONObject().put("key", k == KeyEvent.KEYCODE_VOLUME_UP ? "volup" : "voldown"));
                    web.performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP);
                } catch (Exception ignored) {
                }
            }
            return true;  // the phone's own volume stays as it is
        }
        return super.dispatchKeyEvent(e);
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (!onRemote) {
            if (Api.base(this) != null) showRemote();
            else super.onBackPressed();
            return;
        }
        // Let the page close a sheet or go back to the Remote tab first.
        web.evaluateJavascript("window.lcBack ? lcBack() : false", value -> {
            if (!"true".equals(value)) MainActivity.super.onBackPressed();
        });
    }

    @Override
    protected void onActivityResult(int req, int result, Intent data) {
        super.onActivityResult(req, result, data);
        if (req == REQ_FILE && fileCallback != null) {
            fileCallback.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
            fileCallback = null;
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        discovery.stop();
        web.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
    }
}
