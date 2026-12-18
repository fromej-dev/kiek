package nl.kiek.remote;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.widget.Toast;

import org.json.JSONObject;

/**
 * No screen of its own: turns the TV off, or back on when it is off, and says so
 * in a toast. Started by the launcher shortcut and the home screen widget.
 */
public class PowerActivity extends Activity {
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        toggle(this);
        finish();
    }

    static void toggle(Context ctx) {
        Context c = ctx.getApplicationContext();
        if (Api.base(c) == null) {
            Toast.makeText(c, "Open the Kiek app once to find your TV", Toast.LENGTH_LONG).show();
            Intent i = new Intent(c, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            c.startActivity(i);
            return;
        }
        Handler main = new Handler(Looper.getMainLooper());
        new Thread(() -> {
            String msg;
            try {
                JSONObject now = Api.get(c, "/api/tv_power");
                if (now.optBoolean("auth")) {
                    msg = now.optString("error");
                } else {
                    String action = "standby".equals(now.optString("power")) ? "on" : "off";
                    JSONObject r = Api.post(c, "/api/tv_power", new JSONObject().put("action", action));
                    msg = !r.optBoolean("ok") ? r.optString("error", "The TV didn’t respond")
                            : "on".equals(action) ? "Turning the TV on" : "Turning the TV off";
                }
            } catch (Exception e) {
                msg = "Can’t reach your TV at " + Api.base(c).replace("http://", "");
            }
            String m = msg;
            main.post(() -> Toast.makeText(c, m, Toast.LENGTH_SHORT).show());
        }).start();
    }
}
