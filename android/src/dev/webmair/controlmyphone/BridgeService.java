package dev.webmair.controlmyphone;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Path;
import android.graphics.Rect;
import android.graphics.drawable.GradientDrawable;
import android.media.AudioManager;
import android.net.Uri;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.provider.Settings;
import android.util.Base64;
import android.util.DisplayMetrics;
import android.view.Display;
import android.view.Gravity;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.OutputStream;
import java.security.SecureRandom;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

/**
 * The accessibility service is the whole engine: it reads the screen, performs
 * gestures and runs a tiny local web API that ControlMyPhone AI on the computer talks to.
 * Nothing works until the user turns the service on, and only computers the user
 * approves with "Allow" receive a token.
 */
public class BridgeService extends AccessibilityService {
    public static final String VERSION = "0.3.0";
    public static final int PORT = 8765;
    public static volatile BridgeService instance;

    private HttpServer server;
    private NsdManager nsd;
    private NsdManager.RegistrationListener nsdListener;
    private SharedPreferences prefs;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Object pairLock = new Object();
    private long lastPairAt = 0;

    // ------------------------------------------------------------------ lifecycle
    @Override
    protected void onServiceConnected() {
        instance = this;
        prefs = getSharedPreferences("bridge", MODE_PRIVATE);
        server = new HttpServer(this::route);
        try {
            server.start(PORT);
            advertise(server.port);
        } catch (Exception e) {
            server = null;
        }
        KeepAliveService.start(this);
        MainActivity.refreshIfOpen();
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) { }

    @Override
    public void onInterrupt() { }

    @Override
    public void onDestroy() {
        instance = null;
        KeepAliveService.stop(this);
        if (server != null) server.stop();
        try { if (nsd != null && nsdListener != null) nsd.unregisterService(nsdListener); } catch (Exception ignored) { }
        MainActivity.refreshIfOpen();
        super.onDestroy();
    }

    public int port() { return server == null ? 0 : server.port; }

    public Set<String> pairedNames() {
        return new HashSet<>(prefs.getStringSet("names", new HashSet<>()));
    }

    public void forgetAll() {
        prefs.edit().remove("tokens").remove("names").apply();
    }

    private void advertise(int port) {
        try {
            nsd = (NsdManager) getSystemService(Context.NSD_SERVICE);
            NsdServiceInfo info = new NsdServiceInfo();
            info.setServiceName("ControlMyPhone " + Build.MODEL);
            info.setServiceType("_controlmyphone._tcp");
            info.setPort(port);
            info.setAttribute("model", Build.MODEL);
            info.setAttribute("v", VERSION);
            nsdListener = new NsdManager.RegistrationListener() {
                public void onRegistrationFailed(NsdServiceInfo s, int e) { }
                public void onUnregistrationFailed(NsdServiceInfo s, int e) { }
                public void onServiceRegistered(NsdServiceInfo s) { }
                public void onServiceUnregistered(NsdServiceInfo s) { }
            };
            nsd.registerService(info, NsdManager.PROTOCOL_DNS_SD, nsdListener);
        } catch (Exception ignored) { }
    }

    // --------------------------------------------------------------------- routing
    private boolean authorised(HttpServer.Request req) {
        String token = req.headers.get("x-token");
        if (token == null) token = req.query.get("token");
        return token != null && prefs.getStringSet("tokens", new HashSet<>()).contains(token);
    }

    private static HttpServer.Response ok(JSONObject o) { return HttpServer.Response.json(200, o.toString()); }

    private static HttpServer.Response ok(String message) {
        try { return ok(new JSONObject().put("ok", true).put("message", message)); }
        catch (Exception e) { return HttpServer.Response.json(200, "{\"ok\":true}"); }
    }

    private static HttpServer.Response err(int code, String message) {
        return HttpServer.Response.json(code, "{\"error\":" + Json.quote(message) + "}");
    }

    private JSONObject body(HttpServer.Request req) {
        try { return req.body.length == 0 ? new JSONObject() : new JSONObject(req.bodyText()); }
        catch (Exception e) { return new JSONObject(); }
    }

    private HttpServer.Response route(HttpServer.Request req) throws Exception {
        String p = req.path;
        if (p.equals("/hello")) {
            return ok(new JSONObject().put("app", "controlmyphone").put("version", VERSION)
                    .put("model", Build.MODEL).put("brand", Build.MANUFACTURER)
                    .put("paired", authorised(req)));
        }
        if (p.equals("/pair") && req.method.equals("POST")) return pair(req);
        if (!authorised(req)) return err(401, "Not paired. Connect from ControlMyPhone AI on your computer and tap Allow on the phone.");
        JSONObject b = body(req);
        switch (p) {
            case "/info": return ok(info());
            case "/ui": return ok(new JSONObject().put("package", currentPackage()).put("elements", uiTree()));
            case "/screenshot": return screenshot(req.query.containsKey("max") ? Integer.parseInt(req.query.get("max")) : 1280);
            case "/tap": return gesture(stroke(b.getInt("x"), b.getInt("y"), b.getInt("x"), b.getInt("y"), 60)) ? ok("tapped") : err(500, "tap failed");
            case "/longpress": return gesture(stroke(b.getInt("x"), b.getInt("y"), b.getInt("x"), b.getInt("y"), b.optInt("ms", 800))) ? ok("pressed") : err(500, "long press failed");
            case "/swipe": return gesture(stroke(b.getInt("x1"), b.getInt("y1"), b.getInt("x2"), b.getInt("y2"), b.optInt("ms", 300))) ? ok("swiped") : err(500, "swipe failed");
            case "/type": return type(b.getString("text"), b.optBoolean("submit", false));
            case "/clear": return setFocusedText("") ? ok("cleared") : err(400, "Tap a text field first.");
            case "/key": return key(b.getString("key"));
            case "/apps": return ok(new JSONObject().put("apps", apps()));
            case "/open_app": return openApp(b.getString("app"));
            case "/open_url": return openUrl(b.getString("url"));
            case "/current": return ok(new JSONObject().put("package", currentPackage()));
            case "/upload": return upload(req);
            default: return err(404, "unknown endpoint " + p);
        }
    }

    // ---------------------------------------------------------------------- pairing
    private HttpServer.Response pair(HttpServer.Request req) throws Exception {
        String name = body(req).optString("name", "a computer");
        if (name.length() > 60) name = name.substring(0, 60);
        synchronized (pairLock) {
            if (System.currentTimeMillis() - lastPairAt < 3000) return err(429, "Wait a moment and try again.");
            lastPairAt = System.currentTimeMillis();
            CountDownLatch done = new CountDownLatch(1);
            AtomicBoolean allowed = new AtomicBoolean(false);
            final String who = name + " (" + req.remote + ")";
            main.post(() -> showAllowCard(who, allowed, done));
            done.await(90, TimeUnit.SECONDS);
            if (!allowed.get()) return err(403, "Not allowed on the phone (or no answer within 90 seconds).");
            byte[] raw = new byte[24];
            new SecureRandom().nextBytes(raw);
            String token = Base64.encodeToString(raw, Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING);
            Set<String> tokens = new HashSet<>(prefs.getStringSet("tokens", new HashSet<>()));
            tokens.add(token);
            Set<String> names = pairedNames();
            names.add(name);
            prefs.edit().putStringSet("tokens", tokens).putStringSet("names", names).apply();
            MainActivity.refreshIfOpen();
            return ok(new JSONObject().put("token", token).put("model", Build.MODEL));
        }
    }

    private void showAllowCard(String who, AtomicBoolean allowed, CountDownLatch done) {
        WindowManager wm = (WindowManager) getSystemService(WINDOW_SERVICE);
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(20);
        card.setPadding(pad, pad, pad, pad);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.WHITE);
        bg.setCornerRadius(dp(22));
        card.setBackground(bg);
        card.setElevation(dp(12));

        TextView title = new TextView(this);
        title.setText("Allow this computer to control your phone?");
        title.setTextSize(19);
        title.setTextColor(Color.rgb(29, 36, 51));
        title.setTypeface(null, android.graphics.Typeface.BOLD);
        card.addView(title);

        TextView sub = new TextView(this);
        sub.setText(who + "\n\nIt will be able to see your screen and tap and type for you. Only allow your own computer.");
        sub.setTextSize(15);
        sub.setTextColor(Color.rgb(102, 112, 133));
        sub.setPadding(0, dp(8), 0, dp(16));
        card.addView(sub);

        LinearLayout row = new LinearLayout(this);
        row.setGravity(Gravity.END);
        Button deny = new Button(this);
        deny.setText("Don't allow");
        Button allow = new Button(this);
        allow.setText("Allow");
        allow.setTextColor(Color.WHITE);
        GradientDrawable abg = new GradientDrawable();
        abg.setColor(Color.rgb(59, 91, 219));
        abg.setCornerRadius(dp(12));
        allow.setBackground(abg);
        row.addView(deny);
        row.addView(allow);
        card.addView(row);

        WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_DIM_BEHIND, android.graphics.PixelFormat.TRANSLUCENT);
        lp.dimAmount = 0.5f;
        lp.gravity = Gravity.CENTER;
        lp.x = 0;
        int margin = dp(16);
        card.setLayoutParams(new LinearLayout.LayoutParams(-1, -2));
        LinearLayout holder = new LinearLayout(this);
        holder.setPadding(margin, 0, margin, 0);
        holder.addView(card);

        AtomicBoolean closed = new AtomicBoolean(false);
        Runnable close = () -> {
            if (closed.compareAndSet(false, true)) {
                try { wm.removeView(holder); } catch (Exception ignored) { }
                done.countDown();
            }
        };
        allow.setOnClickListener(v -> { allowed.set(true); close.run(); });
        deny.setOnClickListener(v -> close.run());
        try {
            wm.addView(holder, lp);
            main.postDelayed(close, 90000);
        } catch (Exception e) {
            done.countDown();
        }
    }

    private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }

    // ------------------------------------------------------------------------- info
    private int[] screenSize() {
        WindowManager wm = (WindowManager) getSystemService(WINDOW_SERVICE);
        if (Build.VERSION.SDK_INT >= 30) {
            Rect r = wm.getCurrentWindowMetrics().getBounds();
            return new int[]{r.width(), r.height()};
        }
        DisplayMetrics dm = new DisplayMetrics();
        wm.getDefaultDisplay().getRealMetrics(dm);
        return new int[]{dm.widthPixels, dm.heightPixels};
    }

    private JSONObject info() throws Exception {
        int[] s = screenSize();
        BatteryManager bm = (BatteryManager) getSystemService(BATTERY_SERVICE);
        return new JSONObject().put("brand", Build.MANUFACTURER).put("model", Build.MODEL)
                .put("android", Build.VERSION.RELEASE).put("sdk", Build.VERSION.SDK_INT)
                .put("width", s[0]).put("height", s[1])
                .put("battery", bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY))
                .put("app_version", VERSION);
    }

    private String currentPackage() {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        return root == null || root.getPackageName() == null ? "unknown" : root.getPackageName().toString();
    }

    // ------------------------------------------------------------------------ screen
    private JSONArray uiTree() throws Exception {
        JSONArray out = new JSONArray();
        List<AccessibilityWindowInfo> windows = getWindows();
        boolean any = false;
        if (windows != null) {
            for (AccessibilityWindowInfo w : windows) {
                AccessibilityNodeInfo root = w.getRoot();
                if (root != null) { walk(root, out, 0); any = true; }
            }
        }
        if (!any) {
            AccessibilityNodeInfo root = getRootInActiveWindow();
            if (root != null) walk(root, out, 0);
        }
        return out;
    }

    private void walk(AccessibilityNodeInfo n, JSONArray out, int depth) throws Exception {
        if (n == null || depth > 60 || out.length() > 1500) return;
        if (n.isVisibleToUser()) {
            Rect r = new Rect();
            n.getBoundsInScreen(r);
            JSONObject o = new JSONObject();
            o.put("text", n.getText() == null ? "" : n.getText().toString());
            if (Build.VERSION.SDK_INT >= 26 && n.isShowingHintText()) o.put("text", "");
            o.put("desc", n.getContentDescription() == null ? "" : n.getContentDescription().toString());
            o.put("id", n.getViewIdResourceName() == null ? "" : n.getViewIdResourceName());
            o.put("cls", n.getClassName() == null ? "" : n.getClassName().toString());
            o.put("pkg", n.getPackageName() == null ? "" : n.getPackageName().toString());
            o.put("b", new JSONArray().put(r.left).put(r.top).put(r.right).put(r.bottom));
            o.put("click", n.isClickable() || n.isLongClickable());
            o.put("scroll", n.isScrollable());
            o.put("edit", n.isEditable());
            if (n.isCheckable()) o.put("checked", n.isChecked());
            o.put("focused", n.isFocused());
            o.put("enabled", n.isEnabled());
            o.put("password", n.isPassword());
            out.put(o);
        }
        for (int i = 0; i < n.getChildCount(); i++) walk(n.getChild(i), out, depth + 1);
    }

    private HttpServer.Response screenshot(int maxSide) throws Exception {
        if (Build.VERSION.SDK_INT < 30) return err(501, "Screenshots need Android 11 or newer in Easy Mode. Use get_ui_elements instead.");
        AtomicReference<Bitmap> result = new AtomicReference<>();
        AtomicReference<String> failure = new AtomicReference<>();
        for (int attempt = 0; attempt < 4 && result.get() == null; attempt++) {
            CountDownLatch latch = new CountDownLatch(1);
            failure.set(null);
            takeScreenshot(Display.DEFAULT_DISPLAY, getMainExecutor(), new TakeScreenshotCallback() {
                @Override
                public void onSuccess(ScreenshotResult s) {
                    try {
                        Bitmap hw = Bitmap.wrapHardwareBuffer(s.getHardwareBuffer(), s.getColorSpace());
                        if (hw != null) result.set(hw.copy(Bitmap.Config.ARGB_8888, false));
                        s.getHardwareBuffer().close();
                    } catch (Exception e) { failure.set(String.valueOf(e)); }
                    latch.countDown();
                }

                @Override
                public void onFailure(int code) {
                    failure.set("code " + code);
                    latch.countDown();
                }
            });
            latch.await(5, TimeUnit.SECONDS);
            if (result.get() == null) Thread.sleep(400); // Android limits screenshot rate
        }
        Bitmap bmp = result.get();
        if (bmp == null) return err(500, "Screenshot failed (" + failure.get() + "). Some apps block screenshots.");
        int w = bmp.getWidth(), h = bmp.getHeight();
        float scale = Math.min(1f, maxSide / (float) Math.max(w, h));
        if (scale < 1f) bmp = Bitmap.createScaledBitmap(bmp, Math.round(w * scale), Math.round(h * scale), true);
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        bmp.compress(Bitmap.CompressFormat.JPEG, 80, bytes);
        HttpServer.Response r = HttpServer.Response.bytes("image/jpeg", bytes.toByteArray());
        return r;
    }

    // ------------------------------------------------------------------------ input
    private static GestureDescription stroke(int x1, int y1, int x2, int y2, int ms) {
        Path path = new Path();
        path.moveTo(Math.max(0, x1), Math.max(0, y1));
        if (x1 != x2 || y1 != y2) path.lineTo(Math.max(0, x2), Math.max(0, y2));
        else path.lineTo(Math.max(0, x1) + 1, Math.max(0, y1));
        return new GestureDescription.Builder()
                .addStroke(new GestureDescription.StrokeDescription(path, 0, Math.max(1, ms))).build();
    }

    private boolean gesture(GestureDescription g) throws InterruptedException {
        CountDownLatch latch = new CountDownLatch(1);
        AtomicBoolean ok = new AtomicBoolean(false);
        main.post(() -> {
            boolean sent = dispatchGesture(g, new GestureResultCallback() {
                @Override public void onCompleted(GestureDescription d) { ok.set(true); latch.countDown(); }
                @Override public void onCancelled(GestureDescription d) { latch.countDown(); }
            }, null);
            if (!sent) latch.countDown();
        });
        latch.await(10, TimeUnit.SECONDS);
        return ok.get();
    }

    private AccessibilityNodeInfo focusedInput() {
        AccessibilityNodeInfo f = findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if (f != null && f.isEditable()) return f;
        AccessibilityNodeInfo root = getRootInActiveWindow();
        return root == null ? null : root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
    }

    private boolean setFocusedText(String text) {
        AccessibilityNodeInfo n = focusedInput();
        if (n == null) return false;
        Bundle args = new Bundle();
        args.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text);
        return n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args);
    }

    private String currentText(AccessibilityNodeInfo n) {
        if (n == null || n.getText() == null) return "";
        if (Build.VERSION.SDK_INT >= 26 && n.isShowingHintText()) return "";
        return n.getText().toString();
    }

    private HttpServer.Response type(String text, boolean submit) {
        AccessibilityNodeInfo n = focusedInput();
        if (n == null) return err(400, "No text field is selected. Tap the text box first, then type.");
        if (!setFocusedText(currentText(n) + text)) return err(500, "This field did not accept text.");
        if (submit) pressEnter();
        return ok("typed " + text.length() + " characters");
    }

    private boolean pressEnter() {
        AccessibilityNodeInfo n = focusedInput();
        if (n == null || Build.VERSION.SDK_INT < 30) return false;
        return n.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId());
    }

    private HttpServer.Response key(String name) {
        String k = name.toLowerCase(Locale.ROOT).trim();
        boolean done;
        switch (k) {
            case "back": done = performGlobalAction(GLOBAL_ACTION_BACK); break;
            case "home": done = performGlobalAction(GLOBAL_ACTION_HOME); break;
            case "recents": case "app_switch": done = performGlobalAction(GLOBAL_ACTION_RECENTS); break;
            case "notifications": done = performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS); break;
            case "quick_settings": done = performGlobalAction(GLOBAL_ACTION_QUICK_SETTINGS); break;
            case "power": done = performGlobalAction(GLOBAL_ACTION_POWER_DIALOG); break;
            case "lock": case "sleep": done = Build.VERSION.SDK_INT >= 28 && performGlobalAction(GLOBAL_ACTION_LOCK_SCREEN); break;
            case "screenshot": done = Build.VERSION.SDK_INT >= 28 && performGlobalAction(GLOBAL_ACTION_TAKE_SCREENSHOT); break;
            case "enter": done = pressEnter(); break;
            case "delete": case "backspace": {
                AccessibilityNodeInfo n = focusedInput();
                String t = currentText(n);
                done = n != null && !t.isEmpty() && setFocusedText(t.substring(0, t.length() - 1));
                break;
            }
            case "volume_up": case "volume_down": {
                AudioManager am = (AudioManager) getSystemService(AUDIO_SERVICE);
                am.adjustStreamVolume(AudioManager.STREAM_MUSIC,
                        k.equals("volume_up") ? AudioManager.ADJUST_RAISE : AudioManager.ADJUST_LOWER,
                        AudioManager.FLAG_SHOW_UI);
                done = true;
                break;
            }
            default:
                return err(400, "Key '" + name + "' is not available in Easy Mode. Use back, home, recents, enter, delete, notifications, quick_settings, volume_up, volume_down, lock, power.");
        }
        return done ? ok("pressed " + k) : err(500, "Could not press " + k);
    }

    // ------------------------------------------------------------------------- apps
    private JSONArray apps() throws Exception {
        PackageManager pm = getPackageManager();
        Intent main = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        JSONArray out = new JSONArray();
        for (ResolveInfo ri : pm.queryIntentActivities(main, 0)) {
            out.put(new JSONObject().put("package", ri.activityInfo.packageName)
                    .put("label", String.valueOf(ri.loadLabel(pm))));
        }
        return out;
    }

    private HttpServer.Response openApp(String app) throws Exception {
        PackageManager pm = getPackageManager();
        String q = app.toLowerCase(Locale.ROOT).replace(" ", "");
        String best = null;
        Intent main = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        for (ResolveInfo ri : pm.queryIntentActivities(main, 0)) {
            String pkg = ri.activityInfo.packageName;
            String label = String.valueOf(ri.loadLabel(pm)).toLowerCase(Locale.ROOT).replace(" ", "");
            if (pkg.equalsIgnoreCase(app) || label.equals(q)) { best = pkg; break; }
            if (best == null && (label.contains(q) || pkg.toLowerCase(Locale.ROOT).contains(q))) best = pkg;
        }
        if (best == null) return err(404, "No installed app matches '" + app + "'.");
        Intent launch = pm.getLaunchIntentForPackage(best);
        if (launch == null) return err(404, best + " cannot be opened.");
        launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        startActivity(launch);
        return ok(new JSONObject().put("ok", true).put("package", best));
    }

    private HttpServer.Response openUrl(String url) {
        Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try {
            startActivity(i);
            return ok("opened " + url);
        } catch (Exception e) {
            return err(404, "No app can open " + url);
        }
    }

    // ------------------------------------------------------------------------ files
    private HttpServer.Response upload(HttpServer.Request req) throws Exception {
        String name = req.query.getOrDefault("name", "file");
        name = name.replaceAll("[\\\\/:*?\"<>|]", "_");
        String lower = name.toLowerCase(Locale.ROOT);
        boolean image = lower.matches(".*\\.(jpg|jpeg|png|webp|gif|heic)$");
        boolean video = lower.matches(".*\\.(mp4|mov|3gp|mkv|webm)$");
        String mime = image ? (lower.endsWith(".png") ? "image/png" : lower.endsWith(".webp") ? "image/webp" : "image/jpeg")
                : video ? "video/mp4" : "application/octet-stream";
        if (Build.VERSION.SDK_INT < 29) return err(501, "Sending files needs Android 10 or newer in Easy Mode.");
        ContentResolver cr = getContentResolver();
        ContentValues v = new ContentValues();
        v.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
        v.put(MediaStore.MediaColumns.MIME_TYPE, mime);
        Uri collection;
        if (image) {
            v.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/ControlMyPhone");
            collection = MediaStore.Images.Media.EXTERNAL_CONTENT_URI;
        } else if (video) {
            v.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_MOVIES + "/ControlMyPhone");
            collection = MediaStore.Video.Media.EXTERNAL_CONTENT_URI;
        } else {
            v.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/ControlMyPhone");
            collection = MediaStore.Downloads.EXTERNAL_CONTENT_URI;
        }
        Uri uri = cr.insert(collection, v);
        if (uri == null) return err(500, "Could not create the file on the phone.");
        try (OutputStream os = cr.openOutputStream(uri)) {
            os.write(req.body);
        }
        String where = (image ? "Pictures" : video ? "Movies" : "Download") + "/ControlMyPhone/" + name;
        return ok(new JSONObject().put("ok", true).put("path", where));
    }

    public static boolean isEnabled(Context c) {
        String list = Settings.Secure.getString(c.getContentResolver(), Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
        return list != null && list.toLowerCase(Locale.ROOT).contains(c.getPackageName().toLowerCase(Locale.ROOT) + "/");
    }
}
