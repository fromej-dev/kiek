package nl.kiek.remote;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLDecoder;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Talks to the Kiek server on the Pi. Call from a background thread. */
final class Api {
    private static final String PREFS = "kiek";

    private Api() {}

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    /** e.g. "http://192.168.1.50:8080", or null when no TV is set up yet. */
    static String base(Context c) {
        return prefs(c).getString("base", null);
    }

    static String token(Context c) {
        return prefs(c).getString("token", "");
    }

    static void save(Context c, String base, String token) {
        prefs(c).edit().putString("base", normalize(base)).putString("token", token == null ? "" : token.trim()).apply();
    }

    static String normalize(String s) {
        s = s.trim();
        // keep only scheme://host:port (the TV's QR code links to http://<tv>:8080/#token=...)
        int start = s.indexOf("://") < 0 ? 0 : s.indexOf("://") + 3;
        for (char ch : new char[] {'/', '?', '#'}) {
            int i = s.indexOf(ch, start);
            if (i >= 0) s = s.substring(0, i);
        }
        if (!s.startsWith("http://") && !s.startsWith("https://")) s = "http://" + s;
        // add the default port when only an address was typed
        String rest = s.substring(s.indexOf("://") + 3);
        if (!rest.contains(":") && !rest.contains("/")) s = s + ":8080";
        return s;
    }

    /** The password in a pasted or scanned link like http://192.168.1.50:8080/#token=abc (or ?token=abc), else null. */
    static String tokenIn(String link) {
        if (link == null) return null;
        Matcher m = Pattern.compile("[#?&]token=([^&#\\s]+)").matcher(link);
        if (!m.find()) return null;
        try {
            return URLDecoder.decode(m.group(1), "UTF-8").trim();
        } catch (Exception e) {
            return m.group(1);
        }
    }

    /**
     * URL for the remote page inside the app. Passes the token once, after the #
     * (so it isn't sent to the server or logged); the page remembers it.
     */
    static String remoteUrl(Context c) {
        String t = token(c);
        String u = base(c) + "/?app=android";
        if (t != null && !t.isEmpty()) {
            try {
                u += "#token=" + URLEncoder.encode(t, "UTF-8");
            } catch (IOException ignored) {
            }
        }
        return u;
    }

    static HttpURLConnection open(Context c, String path, String method) throws IOException {
        HttpURLConnection con = (HttpURLConnection) new URL(base(c) + path).openConnection();
        con.setRequestMethod(method);
        con.setConnectTimeout(4000);
        con.setReadTimeout(20000);
        String t = token(c);
        if (t != null && !t.isEmpty()) con.setRequestProperty("X-Kiek-Token", t);
        return con;
    }

    static JSONObject get(Context c, String path) throws Exception {
        HttpURLConnection con = open(c, path, "GET");
        try {
            return new JSONObject(readBody(con));
        } finally {
            con.disconnect();
        }
    }

    static JSONObject post(Context c, String path, JSONObject body) throws Exception {
        HttpURLConnection con = open(c, path, "POST");
        try {
            byte[] data = body.toString().getBytes(StandardCharsets.UTF_8);
            con.setDoOutput(true);
            con.setRequestProperty("Content-Type", "application/json");
            con.setFixedLengthStreamingMode(data.length);
            try (OutputStream os = con.getOutputStream()) {
                os.write(data);
            }
            return new JSONObject(readBody(con));
        } finally {
            con.disconnect();
        }
    }

    static String readBody(HttpURLConnection con) throws IOException {
        int code = con.getResponseCode();
        if (code == 401) return "{\"ok\":false,\"auth\":true,\"error\":\"Your TV needs its password. Open the Kiek app to enter it.\"}";
        InputStream in = code >= 400 ? con.getErrorStream() : con.getInputStream();
        if (in == null) return "{\"ok\":false,\"error\":\"HTTP " + code + "\"}";
        try (InputStream is = in) {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
            String s = bos.toString("UTF-8");
            return s.isEmpty() ? "{\"ok\":" + (code < 400) + "}" : s;
        }
    }

    /** Fire-and-forget POST on a background thread. */
    static void postAsync(Context c, String path, JSONObject body) {
        Context app = c.getApplicationContext();
        new Thread(() -> {
            try {
                post(app, path, body);
            } catch (Exception ignored) {
            }
        }).start();
    }
}
