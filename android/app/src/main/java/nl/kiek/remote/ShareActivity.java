package nl.kiek.remote;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.view.Gravity;
import android.view.HapticFeedbackConstants;
import android.view.Window;
import android.view.WindowManager;
import android.widget.ImageView;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.InsetDrawable;
import android.text.TextUtils;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URLEncoder;

/** Share menu target: sends a link or a file to the TV. */
public class ShareActivity extends Activity {
    private final Handler main = new Handler(Looper.getMainLooper());
    private TextView title;
    private TextView subtitle;
    private ProgressBar bar;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        if (Api.base(this) == null) {
            Toast.makeText(this, "Open the Kiek app once to find your TV", Toast.LENGTH_LONG).show();
            startActivity(new Intent(this, MainActivity.class));
            finish();
            return;
        }
        setFinishOnTouchOutside(false);
        buildCard();

        String mode = mode();
        Intent in = getIntent();
        Uri stream = streamOf(in);
        String type = in.getType() == null ? "" : in.getType();
        if (stream != null && !type.startsWith("text/")) {
            subtitle.setText("Preparing your file…");
            new Thread(() -> upload(stream, mode)).start();
        } else {
            String text = in.getStringExtra(Intent.EXTRA_TEXT);
            if (text == null) text = in.getStringExtra(Intent.EXTRA_SUBJECT);
            String t = text == null ? "" : text;
            String host = Uri.parse(firstLink(t)).getHost();
            subtitle.setText(host != null ? host.replaceFirst("^www\\.", "") : t);
            if ("app".equals(mode)) new Thread(() -> installApp(t)).start();
            else new Thread(() -> castText(t, mode)).start();
        }
    }

    /** "now" for "Play on TV", "queue" for "Add to TV queue", "app" for "Add to TV home screen". */
    private String mode() {
        try {
            ActivityInfo ai = getPackageManager().getActivityInfo(getComponentName(), PackageManager.GET_META_DATA);
            if (ai.metaData != null && ai.metaData.getString("mode") != null) return ai.metaData.getString("mode");
        } catch (Exception ignored) {
        }
        return "now";
    }

    @SuppressWarnings("deprecation")
    private static Uri streamOf(Intent in) {
        if (Build.VERSION.SDK_INT >= 33) return in.getParcelableExtra(Intent.EXTRA_STREAM, Uri.class);
        Object o = in.getParcelableExtra(Intent.EXTRA_STREAM);
        return o instanceof Uri ? (Uri) o : null;
    }

    private void castText(String text, String mode) {
        try {
            JSONObject r = Api.post(this, "/api/cast", new JSONObject().put("text", text).put("mode", mode));
            if (r.optBoolean("ok")) {
                boolean web = "web".equals(r.optString("screen"));
                done(web ? "Opening on your TV" : "queue".equals(mode) ? "Added to the TV queue" : "Playing on your TV", true);
            } else {
                done(r.optString("error", "The TV couldn't play that"), false);
            }
        } catch (Exception e) {
            done("Can't reach your TV. Is it on?", false);
        }
    }

    /** "Add to TV home screen": the Pi adds the site as an app (a PWA when it has a manifest). */
    private void installApp(String text) {
        try {
            JSONObject r = Api.post(this, "/api/apps/install", new JSONObject().put("url", firstLink(text).isEmpty() ? text.trim() : firstLink(text)));
            if (r.optBoolean("ok")) {
                JSONObject app = r.optJSONObject("app");
                String name = app == null ? "It" : app.optString("name", "It");
                done("pwa".equals(r.optString("kind")) ? getString(R.string.share_app_done_pwa, name)
                        : getString(R.string.share_app_done_bookmark, name), true);
            } else {
                done(r.optString("error", getString(R.string.share_app_failed)), false);
            }
        } catch (Exception e) {
            done("Can't reach your TV. Is it on?", false);
        }
    }

    private void upload(Uri uri, String mode) {
        File tmp = null;
        try {
            // check the password first, so a big file isn't sent for nothing
            JSONObject st = Api.get(this, "/api/status");
            if (st.optBoolean("auth")) {
                done(st.optString("error"), false);
                return;
            }
            String name = "shared-file";
            long size = -1;
            try (Cursor c = getContentResolver().query(uri, null, null, null, null)) {
                if (c != null && c.moveToFirst()) {
                    int ni = c.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                    int si = c.getColumnIndex(OpenableColumns.SIZE);
                    if (ni >= 0 && c.getString(ni) != null) name = c.getString(ni);
                    if (si >= 0 && !c.isNull(si)) size = c.getLong(si);
                }
            }
            InputStream src;
            if (size <= 0) {  // unknown size: copy to the cache first so we can tell the Pi how big it is
                tmp = File.createTempFile("share", ".bin", getCacheDir());
                try (InputStream in = getContentResolver().openInputStream(uri); OutputStream out = new FileOutputStream(tmp)) {
                    copy(in, out, -1);
                }
                size = tmp.length();
                src = new FileInputStream(tmp);
            } else {
                src = getContentResolver().openInputStream(uri);
            }
            final String shown = name;
            main.post(() -> {
                subtitle.setText(shown);
                bar.setIndeterminate(false);
            });

            HttpURLConnection con = Api.open(this, "/api/upload", "POST");
            con.setDoOutput(true);
            con.setReadTimeout(120000);
            con.setRequestProperty("Content-Type", "application/octet-stream");
            con.setRequestProperty("X-Filename", URLEncoder.encode(name, "UTF-8").replace("+", "%20"));
            con.setRequestProperty("X-Mode", mode);
            con.setFixedLengthStreamingMode(size);
            try (InputStream in = src; OutputStream out = con.getOutputStream()) {
                copy(in, out, size);
            }
            JSONObject r = new JSONObject(Api.readBody(con));
            con.disconnect();
            if (r.optBoolean("ok")) done("queue".equals(mode) ? "Added to the TV queue" : "Playing on your TV", true);
            else done(r.optString("error", "Upload failed"), false);
        } catch (Exception e) {
            done("Couldn't send the file: " + e.getMessage(), false);
        } finally {
            if (tmp != null) //noinspection ResultOfMethodCallIgnored
                tmp.delete();
        }
    }

    private void copy(InputStream in, OutputStream out, long total) throws Exception {
        byte[] buf = new byte[256 * 1024];
        long sent = 0, lastUi = 0;
        int n;
        while ((n = in.read(buf)) > 0) {
            out.write(buf, 0, n);
            sent += n;
            long now = System.currentTimeMillis();
            if (total > 0 && now - lastUi > 250) {
                lastUi = now;
                int pct = (int) (sent * 100 / total);
                main.post(() -> bar.setProgress(pct));
            }
        }
    }

    private void done(String text, boolean ok) {
        main.post(() -> {
            title.setText((ok ? "✓  " : "") + text);
            title.setTextColor(Color.parseColor(ok ? "#3ddc97" : "#ff6b6b"));
            bar.setIndeterminate(false);
            bar.setProgress(ok ? 100 : 0);
            bar.setProgressTintList(ColorStateList.valueOf(Color.parseColor(ok ? "#3ddc97" : "#ff6b6b")));
            getWindow().getDecorView().performHapticFeedback(ok
                    ? (Build.VERSION.SDK_INT >= 30 ? HapticFeedbackConstants.CONFIRM : HapticFeedbackConstants.VIRTUAL_KEY)
                    : (Build.VERSION.SDK_INT >= 30 ? HapticFeedbackConstants.REJECT : HapticFeedbackConstants.LONG_PRESS));
            main.postDelayed(this::finish, ok ? 1100 : 3000);
        });
    }

    private static String firstLink(String text) {
        java.util.regex.Matcher m = java.util.regex.Pattern.compile("https?://\\S+").matcher(text);
        return m.find() ? m.group() : "";
    }

    private int dp(float v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    /** A rounded card at the bottom of the screen, over whatever app you shared from. */
    private void buildCard() {
        Window w = getWindow();
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.parseColor("#151c25"));
        bg.setCornerRadius(dp(26));
        bg.setStroke(dp(1), Color.parseColor("#1fffffff"));
        w.setBackgroundDrawable(new InsetDrawable(bg, dp(14), 0, dp(14), 0));
        w.setGravity(Gravity.BOTTOM);
        w.setLayout(WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.WRAP_CONTENT);
        WindowManager.LayoutParams lp = w.getAttributes();
        lp.y = dp(28);
        lp.dimAmount = 0.35f;
        w.setAttributes(lp);
        w.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(20), dp(18), dp(20), dp(20));

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        ImageView icon = new ImageView(this);
        icon.setImageDrawable(getApplicationInfo().loadIcon(getPackageManager()));
        row.addView(icon, new LinearLayout.LayoutParams(dp(44), dp(44)));

        LinearLayout texts = new LinearLayout(this);
        texts.setOrientation(LinearLayout.VERTICAL);
        texts.setPadding(dp(14), 0, 0, 0);
        title = new TextView(this);
        String m = mode();
        title.setText("app".equals(m) ? getString(R.string.share_app_busy)
                : "queue".equals(m) ? "Adding to your TV queue…" : "Sending to your TV…");
        title.setTextColor(Color.parseColor("#eef3f8"));
        title.setTextSize(16.5f);
        title.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        subtitle = new TextView(this);
        subtitle.setTextColor(Color.parseColor("#8d9aa8"));
        subtitle.setTextSize(13.5f);
        subtitle.setSingleLine(true);
        subtitle.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        texts.addView(title);
        texts.addView(subtitle);
        row.addView(texts, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
        box.addView(row);

        bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setIndeterminate(true);
        bar.setMax(100);
        bar.setProgressTintList(ColorStateList.valueOf(Color.parseColor("#4fb3ff")));
        bar.setIndeterminateTintList(ColorStateList.valueOf(Color.parseColor("#4fb3ff")));
        bar.setProgressBackgroundTintList(ColorStateList.valueOf(Color.parseColor("#2a3441")));
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(6));
        blp.topMargin = dp(16);
        box.addView(bar, blp);
        setContentView(box);
    }
}
