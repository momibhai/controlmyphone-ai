package dev.webmair.controlmyphone;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

/**
 * Keeps ControlMyPhone AI reachable while the screen is off or the app is in the
 * background. Many phones (Tecno/Infinix HiOS, Xiaomi, Oppo, Vivo...) freeze background
 * apps; a visible foreground notification plus a Wi-Fi lock stops that, so the
 * computer can still reach the phone. It runs only while the accessibility switch is ON.
 */
public class KeepAliveService extends Service {
    private static final String CHANNEL = "running";
    private static final int NOTIFICATION_ID = 8765;
    // ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE (API 34)
    private static final int TYPE_SPECIAL_USE = 0x40000000;

    private PowerManager.WakeLock wake;
    private WifiManager.WifiLock wifi;

    public static void start(Context c) {
        try {
            Intent i = new Intent(c, KeepAliveService.class);
            if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(i);
            else c.startService(i);
        } catch (Exception ignored) {
            // Some phones refuse; the accessibility service still works while in use.
        }
    }

    public static void stop(Context c) {
        try { c.stopService(new Intent(c, KeepAliveService.class)); } catch (Exception ignored) { }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        try {
            Notification n = buildNotification();
            if (Build.VERSION.SDK_INT >= 34) startForeground(NOTIFICATION_ID, n, TYPE_SPECIAL_USE);
            else startForeground(NOTIFICATION_ID, n);
        } catch (Exception e) {
            stopSelf();
            return START_NOT_STICKY;
        }
        acquireLocks();
        return START_STICKY;
    }

    private Notification buildNotification() {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (Build.VERSION.SDK_INT >= 26 && nm != null && nm.getNotificationChannel(CHANNEL) == null) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, "ControlMyPhone AI running",
                    NotificationManager.IMPORTANCE_LOW);
            ch.setDescription("Shown while your computer's AI can use this phone.");
            ch.setShowBadge(false);
            nm.createNotificationChannel(ch);
        }
        Intent open = new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        PendingIntent pi = PendingIntent.getActivity(this, 0, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, CHANNEL) : new Notification.Builder(this);
        b.setContentTitle("ControlMyPhone AI is on")
                .setContentText("Your approved computer can use this phone. Tap to manage.")
                .setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentIntent(pi)
                .setOngoing(true)
                .setShowWhen(false);
        if (Build.VERSION.SDK_INT >= 31) b.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE);
        return b.build();
    }

    @SuppressWarnings("deprecation")
    private void acquireLocks() {
        try {
            if (wifi == null) {
                WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
                if (wm != null) {
                    wifi = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "controlmyphone:wifi");
                    wifi.setReferenceCounted(false);
                    wifi.acquire();
                }
            }
        } catch (Exception ignored) { }
        try {
            if (wake == null) {
                PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
                if (pm != null) {
                    // Light CPU lock so the phone still answers the computer with the screen off.
                    wake = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "controlmyphone:server");
                    wake.setReferenceCounted(false);
                    wake.acquire();
                }
            }
        } catch (Exception ignored) { }
    }

    @Override
    public void onDestroy() {
        try { if (wifi != null && wifi.isHeld()) wifi.release(); } catch (Exception ignored) { }
        try { if (wake != null && wake.isHeld()) wake.release(); } catch (Exception ignored) { }
        wifi = null;
        wake = null;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }
}
