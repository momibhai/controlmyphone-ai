package dev.webmair.controlmyphone;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Bundle;
import android.os.PowerManager;
import android.provider.Settings;
import android.view.Gravity;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.lang.ref.WeakReference;
import java.util.Locale;
import java.util.Set;

/** One screen, one big button. Built in code so the app has no dependencies. */
public class MainActivity extends Activity {
    private static WeakReference<MainActivity> current = new WeakReference<>(null);
    private LinearLayout box;

    public static void refreshIfOpen() {
        MainActivity a = current.get();
        if (a != null) a.runOnUiThread(a::render);
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.rgb(246, 247, 251));
        box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(24);
        box.setPadding(pad, dp(40), pad, pad);
        scroll.addView(box);
        setContentView(scroll);
    }

    @Override
    protected void onResume() {
        super.onResume();
        current = new WeakReference<>(this);
        if (BridgeService.instance != null) {
            KeepAliveService.start(this);   // in case the phone refused it from the background
            askNotificationsOnce();
        }
        render();
    }

    /** Android 13+: the "ControlMyPhone AI is on" notification needs permission to show. */
    private void askNotificationsOnce() {
        if (Build.VERSION.SDK_INT < 33) return;
        if (checkSelfPermission("android.permission.POST_NOTIFICATIONS") == android.content.pm.PackageManager.PERMISSION_GRANTED) return;
        android.content.SharedPreferences p = getSharedPreferences("ui", MODE_PRIVATE);
        if (p.getBoolean("asked_notifications", false)) return;
        p.edit().putBoolean("asked_notifications", true).apply();
        requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 1);
    }

    @Override
    protected void onPause() {
        super.onPause();
        current = new WeakReference<>(null);
    }

    private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }

    private TextView text(String s, int size, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(size);
        t.setTextColor(color);
        if (bold) t.setTypeface(null, Typeface.BOLD);
        t.setPadding(0, dp(6), 0, dp(6));
        box.addView(t);
        return t;
    }

    private Button bigButton(String label, int color, Runnable action) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(19);
        b.setTextColor(Color.WHITE);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(color);
        bg.setCornerRadius(dp(16));
        b.setBackground(bg);
        b.setPadding(dp(16), dp(18), dp(16), dp(18));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(14);
        b.setLayoutParams(lp);
        b.setOnClickListener(v -> action.run());
        box.addView(b);
        return b;
    }

    private Button smallButton(String label, Runnable action) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setOnClickListener(v -> action.run());
        box.addView(b);
        return b;
    }

    private void render() {
        if (box == null) return;
        box.removeAllViews();
        int ink = Color.rgb(29, 36, 51), mute = Color.rgb(102, 112, 133);
        int blue = Color.rgb(59, 91, 219), green = Color.rgb(18, 161, 80);
        TextView title = text("📱 ControlMyPhone AI", 30, ink, true);
        title.setGravity(Gravity.START);
        text("Let the AI on your own computer use this phone for you.", 16, mute, false);

        boolean on = BridgeService.isEnabled(this);
        BridgeService svc = BridgeService.instance;
        if (!on || svc == null) {
            text("Step 1 of 1", 14, blue, true);
            text("How it works: ControlMyPhone AI uses Android's Accessibility service to read what is on your "
                    + "screen and to tap, swipe and type for you. This happens only when the AI on a computer you "
                    + "approved asks for it, only on your Wi-Fi. Nothing is sent to us or any server. "
                    + "You can switch it off at any time.", 14, mute, false);
            text("Tap the button, find \"ControlMyPhone AI\" in the list and switch it ON.", 18, ink, false);
            bigButton("Turn on ControlMyPhone AI", blue, this::openAccessibility);
            if (Build.VERSION.SDK_INT >= 33) {
                text("\nSwitch is grey or says \"Restricted setting\"?\nTap below → tap ⋮ (top right) → \"Allow restricted settings\" → come back and tap the blue button again.", 15, mute, false);
                smallButton("Allow restricted settings", this::openAppInfo);
            }
            return;
        }

        text("✅ Ready", 26, green, true);
        text("On your computer, open ControlMyPhone AI and click \"Connect\". Then tap \"Allow\" here.", 18, ink, false);
        String ip = wifiIp();
        text("Phone address: " + (ip == null ? "connect to Wi-Fi" : ip + ":" + svc.port()), 15, mute, false);
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        if (pm != null && !pm.isIgnoringBatteryOptimizations(getPackageName())) {
            text("\n⚠️ Your phone may stop ControlMyPhone AI to save battery.", 15, Color.rgb(181, 71, 8), true);
            bigButton("Keep ControlMyPhone AI running", Color.rgb(181, 71, 8), this::askBattery);
        }
        Set<String> names = svc.pairedNames();
        if (!names.isEmpty()) {
            text("\nAllowed computers: " + String.join(", ", names), 15, ink, false);
            smallButton("Remove all computers", () -> { svc.forgetAll(); render(); });
        }
        text("\nTo stop: open ControlMyPhone AI settings and switch it off.", 14, mute, false);
        smallButton("Open settings", this::openAccessibility);
    }

    private void openAccessibility() {
        Intent i = new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS);
        String component = new ComponentName(this, BridgeService.class).flattenToString();
        Bundle args = new Bundle();
        args.putString(":settings:fragment_args_key", component);
        i.putExtra(":settings:fragment_args_key", component);
        i.putExtra(":settings:show_fragment_args", args);
        startActivity(i);
    }

    private void askBattery() {
        try {
            startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:" + getPackageName())));
        } catch (Exception e) {
            startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
        }
    }

    private void openAppInfo() {
        Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName()));
        startActivity(i);
    }

    @SuppressWarnings("deprecation")
    private String wifiIp() {
        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
            int ip = wm.getConnectionInfo().getIpAddress();
            if (ip == 0) return null;
            return String.format(Locale.ROOT, "%d.%d.%d.%d", ip & 0xff, (ip >> 8) & 0xff, (ip >> 16) & 0xff, (ip >> 24) & 0xff);
        } catch (Exception e) {
            return null;
        }
    }
}
