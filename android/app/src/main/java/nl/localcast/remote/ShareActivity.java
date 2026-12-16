package nl.localcast.remote;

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
import android.view.WindowManager;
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
    private TextView message;
    private ProgressBar bar;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        if (Api.base(this) == null) {
            Toast.makeText(this, "Open the Local.Cast app once to find your TV", Toast.LENGTH_LONG).show();
            startActivity(new Intent(this, MainActivity.class));
            finish();
            return;
        }
        setFinishOnTouchOutside(false);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int p = Math.round(20 * getResources().getDisplayMetrics().density);
        box.setPadding(p, p, p, p);
        message = new TextView(this);
        message.setTextSize(16);
        message.setText("Sending to your TV…");
        box.addView(message);
        bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setIndeterminate(true);
        bar.setMax(100);
        box.addView(bar);
        setContentView(box);

        String mode = mode();
        Intent in = getIntent();
        Uri stream = streamOf(in);
        String type = in.getType() == null ? "" : in.getType();
        if (stream != null && !type.startsWith("text/")) {
            new Thread(() -> upload(stream, mode)).start();
        } else {
            String text = in.getStringExtra(Intent.EXTRA_TEXT);
            if (text == null) text = in.getStringExtra(Intent.EXTRA_SUBJECT);
            String t = text == null ? "" : text;
            new Thread(() -> castText(t, mode)).start();
        }
    }

    /** "now" for "Play on TV", "queue" for "Add to TV queue". */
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

    private void upload(Uri uri, String mode) {
        File tmp = null;
        try {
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
                message.setText("Sending " + shown + " to your TV…");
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
            message.setText(text);
            bar.setIndeterminate(false);
            bar.setProgress(ok ? 100 : 0);
            main.postDelayed(this::finish, ok ? 900 : 2800);
        });
    }
}
