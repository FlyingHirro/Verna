package com.verna.remote;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.os.IBinder;
import org.json.JSONArray;
import org.json.JSONObject;
import java.security.MessageDigest;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

public final class MonitorService extends Service {
    private static final String SESSION_CHANNEL = "verna-monitoring";
    private static final String ALERT_CHANNEL = "verna-alerts";
    private static final String STOP = "com.verna.remote.STOP_MONITOR";
    private static final int SESSION_NOTIFICATION = 81;

    static volatile MainActivity.Session session;
    static volatile boolean running;
    private ScheduledExecutorService worker;
    private NotificationManager notifications;
    private long started;

    @Override public IBinder onBind(Intent intent) { return null; }

    @Override public void onCreate() {
        super.onCreate();
        notifications = getSystemService(NotificationManager.class);
        notifications.createNotificationChannel(new NotificationChannel(SESSION_CHANNEL, "Monitoramento Verna", NotificationManager.IMPORTANCE_LOW));
        notifications.createNotificationChannel(new NotificationChannel(ALERT_CHANNEL, "Alertas da Verna", NotificationManager.IMPORTANCE_HIGH));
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
        startForeground(SESSION_NOTIFICATION, ongoing("Conectando ao computador…"));
        if (worker != null) return START_NOT_STICKY;
        running = true;
        started = System.currentTimeMillis() / 1000;
        worker = Executors.newSingleThreadScheduledExecutor();
        worker.scheduleWithFixedDelay(() -> {
            MainActivity.Session current = session;
            if (current != null) poll(current);
        }, 0, 5, TimeUnit.SECONDS);
        return START_NOT_STICKY;
    }

    private void poll(MainActivity.Session current) {
        try {
            JSONObject data = current.json("GET", "/v2/alerts", "");
            if (!running || current != session) return;
            notifications.notify(SESSION_NOTIFICATION, ongoing("Alertas de aprovações, tarefas e lembretes"));
            for (String type : new String[]{"approvals", "tasks", "reminders"}) {
                JSONArray rows = data.getJSONArray(type);
                for (int i = 0; i < rows.length(); i++) publish(current, type, rows.getJSONObject(i));
            }
        } catch (Exception error) {
            if (!running || current != session) return;
            notifications.notify(SESSION_NOTIFICATION, ongoing("Reconectando ao computador…"));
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
        if (worker != null) worker.shutdownNow();
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }
}
