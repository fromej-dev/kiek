package nl.localcast.remote;

import android.content.Context;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.net.wifi.WifiManager;
import android.os.Handler;
import android.os.Looper;

import java.net.Inet6Address;
import java.net.InetAddress;
import java.util.ArrayDeque;
import java.util.LinkedHashMap;
import java.util.Map;

/** Finds Local.Cast TVs on the Wi-Fi (the Pi announces "_localcast._tcp" with mDNS). */
final class Discovery {
    interface Listener {
        /** name -> base URL, called on the main thread whenever the list changes. */
        void onFound(Map<String, String> tvs);

        void onFinished(Map<String, String> tvs);
    }

    private static final String TYPE = "_localcast._tcp";

    private final NsdManager nsd;
    private final WifiManager.MulticastLock lock;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Map<String, String> found = new LinkedHashMap<>();
    private final ArrayDeque<NsdServiceInfo> toResolve = new ArrayDeque<>();
    private boolean resolving = false;
    private boolean running = false;
    private Listener listener;

    private final NsdManager.DiscoveryListener discoveryListener = new NsdManager.DiscoveryListener() {
        @Override public void onStartDiscoveryFailed(String t, int e) { main.post(Discovery.this::finish); }
        @Override public void onStopDiscoveryFailed(String t, int e) { }
        @Override public void onDiscoveryStarted(String t) { }
        @Override public void onDiscoveryStopped(String t) { }
        @Override public void onServiceLost(NsdServiceInfo s) { }

        @Override
        public void onServiceFound(NsdServiceInfo s) {
            main.post(() -> {
                toResolve.add(s);
                resolveNext();
            });
        }
    };

    Discovery(Context c) {
        Context app = c.getApplicationContext();
        nsd = (NsdManager) app.getSystemService(Context.NSD_SERVICE);
        WifiManager wifi = (WifiManager) app.getSystemService(Context.WIFI_SERVICE);
        lock = wifi.createMulticastLock("localcast-discovery");
        lock.setReferenceCounted(false);
    }

    /** Searches for a few seconds. */
    void start(Listener l, long millis) {
        stop();
        listener = l;
        found.clear();
        toResolve.clear();
        running = true;
        try {
            lock.acquire();
        } catch (Exception ignored) {
        }
        try {
            nsd.discoverServices(TYPE, NsdManager.PROTOCOL_DNS_SD, discoveryListener);
        } catch (Exception e) {
            finish();
            return;
        }
        main.postDelayed(this::finish, millis);
    }

    void stop() {
        if (!running) return;
        running = false;
        main.removeCallbacksAndMessages(null);
        try {
            nsd.stopServiceDiscovery(discoveryListener);
        } catch (Exception ignored) {
        }
        try {
            lock.release();
        } catch (Exception ignored) {
        }
    }

    private void finish() {
        if (!running) return;
        stop();
        if (listener != null) listener.onFinished(new LinkedHashMap<>(found));
    }

    @SuppressWarnings("deprecation")
    private void resolveNext() {
        if (resolving || toResolve.isEmpty() || !running) return;
        resolving = true;
        NsdServiceInfo s = toResolve.poll();
        nsd.resolveService(s, new NsdManager.ResolveListener() {
            @Override
            public void onResolveFailed(NsdServiceInfo info, int err) {
                main.post(() -> {
                    resolving = false;
                    resolveNext();
                });
            }

            @Override
            public void onServiceResolved(NsdServiceInfo info) {
                InetAddress host = info.getHost();
                String addr = host.getHostAddress();
                if (host instanceof Inet6Address) {
                    int pct = addr.indexOf('%');
                    if (pct >= 0) addr = addr.substring(0, pct);
                    addr = "[" + addr + "]";
                }
                String base = "http://" + addr + ":" + info.getPort();
                String name = info.getServiceName();
                main.post(() -> {
                    resolving = false;
                    if (running) {
                        // prefer an IPv4 address when a TV shows up twice
                        if (!found.containsKey(name) || found.get(name).contains("[")) found.put(name, base);
                        if (listener != null) listener.onFound(new LinkedHashMap<>(found));
                    }
                    resolveNext();
                });
            }
        });
    }
}
