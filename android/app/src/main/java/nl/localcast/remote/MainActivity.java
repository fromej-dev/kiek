package nl.localcast.remote;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.Menu;
import android.view.MenuItem;
import android.view.View;
import android.view.ViewGroup;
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
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.util.Map;

/** The remote: finds the TV, then shows the Pi's remote page full screen. */
public class MainActivity extends Activity {
    private static final int REQ_FILE = 1;

    private FrameLayout root;
    private WebView web;
    private View setupView;
    private LinearLayout foundList;
    private TextView setupStatus;
    private EditText addressField;
    private EditText tokenField;
    private Discovery discovery;
    private ValueCallback<Uri[]> fileCallback;
    private boolean remoteShown = false;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        setTitle("Local.Cast");
        discovery = new Discovery(this);
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#101418"));
        setContentView(root);
        web = buildWebView();
        setupView = buildSetupView();
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        root.addView(setupView, new FrameLayout.LayoutParams(-1, -1));

        if (Api.base(this) == null) showSetup(true);
        else showRemote();
    }

    // ------------------------------------------------------------ remote (web page)
    private WebView buildWebView() {
        WebView w = new WebView(this);
        w.setBackgroundColor(Color.parseColor("#101418"));
        WebSettings s = w.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        w.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                String base = Api.base(MainActivity.this);
                if (base != null && req.getUrl().toString().startsWith(base)) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, req.getUrl()));
                } catch (Exception ignored) {
                }
                return true;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) showOffline();
            }
        });
        w.setWebChromeClient(new WebChromeClient() {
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
        return w;
    }

    private void showRemote() {
        discovery.stop();
        remoteShown = true;
        setupView.setVisibility(View.GONE);
        web.setVisibility(View.VISIBLE);
        web.loadUrl(Api.remoteUrl(this));
        invalidateOptionsMenu();
    }

    private void showOffline() {
        String html = "<html><body style='background:#101418;color:#e9eef3;font-family:sans-serif;padding:24px'>"
                + "<h2>Can't reach your TV</h2><p style='color:#8b97a3'>Is the Pi on and on the same Wi-Fi as this phone?"
                + "<br><br>Tried: " + Api.base(this) + "</p>"
                + "<p><a style='color:#4fb3ff;font-size:18px' href='" + Api.remoteUrl(this) + "'>Try again</a></p>"
                + "<p style='color:#8b97a3'>Or use the menu: Change TV.</p></body></html>";
        web.loadDataWithBaseURL(Api.base(this), html, "text/html", "UTF-8", null);
    }

    // ------------------------------------------------------------ setup (find the TV)
    private View buildSetupView() {
        int pad = dp(20);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(pad, pad, pad, pad);

        TextView title = text("Find your TV", 24, "#e9eef3");
        box.addView(title);
        setupStatus = text("Looking for Local.Cast on your Wi-Fi…", 15, "#8b97a3");
        setupStatus.setPadding(0, dp(8), 0, dp(16));
        box.addView(setupStatus);

        foundList = new LinearLayout(this);
        foundList.setOrientation(LinearLayout.VERTICAL);
        box.addView(foundList);

        Button again = new Button(this);
        again.setText("Search again");
        again.setOnClickListener(v -> startSearch(false));
        box.addView(again);

        TextView manual = text("Or type the address shown on the TV:", 15, "#8b97a3");
        manual.setPadding(0, dp(24), 0, dp(4));
        box.addView(manual);
        addressField = new EditText(this);
        addressField.setHint("192.168.1.50:8080");
        addressField.setSingleLine(true);
        addressField.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        box.addView(addressField);
        tokenField = new EditText(this);
        tokenField.setHint("Password (only if you set one)");
        tokenField.setSingleLine(true);
        tokenField.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        box.addView(tokenField);
        Button connect = new Button(this);
        connect.setText("Connect");
        connect.setOnClickListener(v -> {
            String a = addressField.getText().toString().trim();
            if (a.isEmpty()) {
                Toast.makeText(this, "Type the address first", Toast.LENGTH_SHORT).show();
                return;
            }
            tryConnect(Api.normalize(a));
        });
        box.addView(connect);

        ScrollView sv = new ScrollView(this);
        sv.setBackgroundColor(Color.parseColor("#101418"));
        sv.addView(box);
        return sv;
    }

    private void showSetup(boolean autoConnect) {
        remoteShown = false;
        web.setVisibility(View.GONE);
        setupView.setVisibility(View.VISIBLE);
        String saved = Api.base(this);
        if (saved != null) addressField.setText(saved.replace("http://", ""));
        tokenField.setText(Api.token(this));
        invalidateOptionsMenu();
        startSearch(autoConnect);
    }

    private void startSearch(boolean autoConnect) {
        foundList.removeAllViews();
        setupStatus.setText("Looking for Local.Cast on your Wi-Fi…");
        discovery.start(new Discovery.Listener() {
            @Override
            public void onFound(Map<String, String> tvs) {
                foundList.removeAllViews();
                for (Map.Entry<String, String> e : tvs.entrySet()) {
                    Button b = new Button(MainActivity.this);
                    b.setAllCaps(false);
                    b.setText("📺  " + e.getKey() + "\n" + e.getValue().replace("http://", ""));
                    b.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
                    String base = e.getValue();
                    b.setOnClickListener(v -> tryConnect(base));
                    foundList.addView(b, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
                }
                setupStatus.setText(tvs.size() == 1 ? "Found your TV:" : "Found " + tvs.size() + " TVs. Pick one:");
            }

            @Override
            public void onFinished(Map<String, String> tvs) {
                if (tvs.isEmpty()) {
                    setupStatus.setText("No TV found automatically. Make sure the Pi is on and this phone is on the same Wi-Fi, or type the address below.");
                } else if (tvs.size() == 1 && autoConnect) {
                    tryConnect(tvs.values().iterator().next());
                }
            }
        }, 6000);
    }

    private void tryConnect(String base) {
        String token = tokenField.getText().toString();
        setupStatus.setText("Connecting to " + base + "…");
        String oldBase = Api.base(this), oldToken = Api.token(this);
        Api.save(this, base, token);
        new Thread(() -> {
            String error = null;
            try {
                JSONObject info = Api.get(this, "/api/status");
                if (!info.optBoolean("ok")) error = info.optString("error", "The TV said no");
            } catch (Exception e) {
                error = "Can't reach " + base;
            }
            String err = error;
            runOnUiThread(() -> {
                if (err == null) {
                    showRemote();
                } else {
                    if (oldBase != null) Api.save(this, oldBase, oldToken);
                    setupStatus.setText(err.contains("token") ? "Wrong password." : err);
                }
            });
        }).start();
    }

    // ------------------------------------------------------------ phone buttons & menu
    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        int k = e.getKeyCode();
        if (remoteShown && (k == KeyEvent.KEYCODE_VOLUME_UP || k == KeyEvent.KEYCODE_VOLUME_DOWN)) {
            if (e.getAction() == KeyEvent.ACTION_DOWN) {
                try {
                    Api.postAsync(this, "/api/key", new JSONObject().put("key", k == KeyEvent.KEYCODE_VOLUME_UP ? "volup" : "voldown"));
                } catch (Exception ignored) {
                }
            }
            return true;  // the phone's own volume stays as it is
        }
        return super.dispatchKeyEvent(e);
    }

    @Override
    public void onBackPressed() {
        if (remoteShown && web.canGoBack()) web.goBack();
        else if (!remoteShown && Api.base(this) != null) showRemote();
        else super.onBackPressed();
    }

    @Override
    public boolean onCreateOptionsMenu(Menu menu) {
        menu.add(0, 1, 0, "Reload");
        menu.add(0, 2, 0, "Change TV");
        return true;
    }

    @Override
    public boolean onOptionsItemSelected(MenuItem item) {
        if (item.getItemId() == 1) {
            if (remoteShown) web.loadUrl(Api.remoteUrl(this));
            else startSearch(false);
            return true;
        }
        if (item.getItemId() == 2) {
            showSetup(false);
            return true;
        }
        return super.onOptionsItemSelected(item);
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

    // ------------------------------------------------------------ helpers
    private TextView text(String s, int sp, String color) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(sp);
        t.setTextColor(Color.parseColor(color));
        return t;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
