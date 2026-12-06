package com.verna.remote;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.net.ConnectivityManager;
import android.net.Network;
import android.os.IBinder;
import org.json.JSONArray;
import org.json.JSONObject;
import java.security.MessageDigest;
import java.util.concurrent.TimeUnit;

public final class MonitorService extends Service {
    private static final String SESSION_CHANNEL = "verna-monitoring";
    private static final String ALERT_CHANNEL = "verna-alerts";
    private static final String STOP = "com.verna.remote.STOP_MONITOR";
    private static final int SESSION_NOTIFICATION = 81;

    static volatile MainActivity.Session session;
    static volatile boolean running;
    // Battery: a PC with long-poll support holds each request until an alert changes,
    // so the radio wakes about every 18 s at most instead of every 5 s. Older PCs are
    // polled every 10 s, backing off to 30 s while nothing changes. Failures back off
    // to a minute, and nothing is sent while the phone has no network.
    private static final long MIN_GAP = 2000, LEGACY_FAST = 10000, LEGACY_SLOW = 30000, FAILURE_MAX = 60000;
    private Thread worker;
    private NotificationManager notifications;
    private ConnectivityManager connectivity;
    private final Object network = new Object();
    private volatile boolean online = true;
    private volatile String shown;
    private long started;
    private final ConnectivityManager.NetworkCallback watcher = new ConnectivityManager.NetworkCallback() {
        @Override public void onAvailable(Network value) { synchronized (network) { online = true; network.notifyAll(); } }
        @Override public void onLost(Network value) { online = connectivity.getActiveNetwork() != null; }
    };

    @Override public IBinder onBind(Intent intent) { return null; }

    @Override public void onCreate() {
        super.onCreate();
        notifications = getSystemService(NotificationManager.class);
        notifications.createNotificationChannel(new NotificationChannel(SESSION_CHANNEL, "Monitoramento Verna", NotificationManager.IMPORTANCE_LOW));
        notifications.createNotificationChannel(new NotificationChannel(ALERT_CHANNEL, "Alertas da Verna", NotificationManager.IMPORTANCE_HIGH));
        connectivity = getSystemService(ConnectivityManager.class);
        online = connectivity.getActiveNetwork() != null;
        try { connectivity.registerDefaultNetworkCallback(watcher); } catch (RuntimeException ignored) { online = true; }
    }

    private void status(String text) {
        // Reposting an identical notification still costs an IPC and a redraw.
        if (text.equals(shown)) return;
        shown = text;
        notifications.notify(SESSION_NOTIFICATION, ongoing(text));
    }

    private PendingIntent open(String target, int id) {
        Intent intent = new Intent(this, MainActivity.class).setFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        if (target != null) intent.putExtra("alert_target", target);
        return PendingIntent.getActivity(this, id, intent, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private Notification ongoing(String text) {
        PendingIntent stop = PendingIntent.getService(this, 0, new Intent(this, MonitorService.class).setAction(STOP),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        return new Notification.Builder(this, SESSION_CHANNEL).setSmallIcon(R.drawable.ic_verna)
                .setContentTitle("Acompanhando a Verna no PC").setContentText(text)
                .setContentIntent(open(null, SESSION_NOTIFICATION)).setOngoing(true)
                .addAction(new Notification.Action.Builder(null, "Parar monitoramento", stop).build()).build();
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent == null || STOP.equals(intent.getAction()) || session == null) {
            stopSelf();
            return START_NOT_STICKY;
        }
        shown = "Conectando ao computador…";
        startForeground(SESSION_NOTIFICATION, ongoing(shown));
        if (worker != null) return START_NOT_STICKY;
        running = true;
        started = System.currentTimeMillis() / 1000;
        worker = new Thread(this::watch, "verna-monitor");
        worker.start();
        return START_NOT_STICKY;
    }

    private void watch() {
        String digest = null, previous = null;
        long legacy = LEGACY_FAST, failure = 0;
        while (running) {
            try {
                synchronized (network) {
                    while (running && !online) {
                        status("Sem rede. Aguardando conexão…");
                        network.wait(TimeUnit.MINUTES.toMillis(5));
                        online = online || connectivity.getActiveNetwork() != null;
                    }
                }
                MainActivity.Session current = session;
                if (!running || current == null) break;
                long sent = System.currentTimeMillis();
                long pause;
                try {
                    JSONObject data = current.json("GET", "/v2/alerts" + (digest == null ? "" : "?wait=" + digest), "");
                    if (!running || current != session) continue;
                    failure = 0;
                    status("Alertas de aprovações, tarefas e lembretes");
                    for (String type : new String[]{"approvals", "tasks", "reminders"}) {
                        JSONArray rows = data.getJSONArray(type);
                        for (int i = 0; i < rows.length(); i++) publish(current, type, rows.getJSONObject(i));
                    }
                    String next = data.optString("digest", "");
                    if (!next.isEmpty()) {
                        digest = next;
                        pause = MIN_GAP - (System.currentTimeMillis() - sent);
                    } else {
                        // An older PC answers at once: poll, slower while nothing changes.
                        String body = data.toString();
                        legacy = body.equals(previous) ? Math.min(LEGACY_SLOW, legacy * 3 / 2) : LEGACY_FAST;
                        previous = body;
                        pause = legacy;
                    }
                } catch (Exception error) {
                    if (!running || current != session) continue;
                    digest = null;
                    status("Reconectando ao computador…");
                    failure = failure == 0 ? 5000 : Math.min(FAILURE_MAX, failure * 2);
                    pause = failure;
                }
                if (pause > 0) synchronized (network) { network.wait(pause); }
            } catch (InterruptedException stop) {
                break;
            }
        }
    }

    private void publish(MainActivity.Session current, String type, JSONObject item) throws Exception {
        boolean approval = type.equals("approvals");
        if (!approval && item.getDouble("at") < started) return;
        String id = item.optString(type.equals("tasks") ? "task_id" : "id");
        String key = String.join("|", current.endpoint(), current.token(), type, id, item.optString("kind"),
                item.optString("instance"), item.optString("task_id"), item.optString("revision"), item.optString("at"));
        String digest = android.util.Base64.encodeToString(MessageDigest.getInstance("SHA-256")
                .digest(key.getBytes(java.nio.charset.StandardCharsets.UTF_8)), android.util.Base64.NO_WRAP);
        var prefs = getSharedPreferences("notification_history", MODE_PRIVATE);
        if (prefs.contains(digest)) return;
        var editor = prefs.edit();
        long now = System.currentTimeMillis();
        for (var entry : prefs.getAll().entrySet()) {
            if (entry.getValue() instanceof Long stamp && now - stamp > TimeUnit.DAYS.toMillis(7)) editor.remove(entry.getKey());
        }
        editor.putLong(digest, now).apply();
        String text = approval ? "A Verna precisa de você" : type.equals("tasks") ? "Uma tarefa mudou de status" : "Um lembrete chegou";
        String target = approval ? type + ":" + id + ":" + item.optString("instance") : type + ":" + id;
        int notification = digest.hashCode();
        notifications.notify(notification, new Notification.Builder(this, ALERT_CHANNEL)
                .setSmallIcon(R.drawable.ic_verna).setContentTitle(text)
                .setVisibility(Notification.VISIBILITY_PRIVATE).setContentIntent(open(target, notification))
                .setAutoCancel(true).build());
    }

    @Override public void onTimeout(int startId, int foregroundServiceType) {
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf(startId);
    }

    @Override public void onDestroy() {
        running = false;
        session = null;
        if (worker != null) worker.interrupt();
        try { connectivity.unregisterNetworkCallback(watcher); } catch (RuntimeException ignored) { }
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }
}
