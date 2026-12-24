package org.cocfarm.marble;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.content.res.Configuration;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.Process;
import android.os.SystemClock;
import android.provider.Settings;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.text.TextUtils;
import android.util.Log;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.SurfaceControl;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.Iterator;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import org.lsposed.hiddenapibypass.HiddenApiBypass;

/**
 * The bot's controls over the game. The bot itself (farmbot/panel.py) runs in this app (LocalBot), or on
 * a computer, over adb.
 * It knows nothing of the game: it shows what the bot says, and tells it what was tapped. Both
 * talk in lines of JSON, over a local socket only the app, root and adb's shell may use.
 */
public final class RemoteService extends Service {
    static final String SHOW = "org.cocfarm.marble.REMOTE_SHOW";
    /** SHOW, with the bot in this app. */
    static final String HERE = "org.cocfarm.marble.REMOTE_HERE";
    private static final String DO = "org.cocfarm.marble.REMOTE_DO";
    private static final String TAG = "CocfarmRemote";
    private static final String SOCKET = "cocfarm-panel";
    /** The window's name, by which the bot's touch check knows it. */
    private static final String WINDOW = "org.cocfarm.marble/remote";
    private static final String CHANNEL = "cocfarm_remote";
    private static final String ALERTS = "cocfarm_run_alerts";
    private static final int NOTIFICATION = 43;
    private static final int ALERT = 44;
    private static final int COMPACT_WIDTH = 236;
    private static final int EXPANDED_WIDTH = 342;
    /** Between the player's name and a battle's clock, where no screen of the game has anything. */
    private static final int LEFT = 170;
    private static final int TOP = 3;
    /** Android lets a touch through to the game only under a window this see-through. */
    private static final float SEE_THROUGH = .8f;
    private static final long ASIDE_AT_MOST = 15_000;
    private static final long ALONE = 120_000;
    /** A run closed just before gets this long to end: until then its bot has the socket. */
    private static final long LAST_RUN = 60_000;
    /** Unfolded controls hold the run: left alone this long, they fold themselves. */
    private static final long LEFT_OPEN = 60_000;
    private static final int FLAGS = WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
            | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN;

    /** Whether the bot is playing now, in this app or on a computer: the Builder Base runner keeps off. */
    static volatile boolean playing;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService sender = Executors.newSingleThreadExecutor();
    private final Runnable backInPlace = () -> aside(false);
    private final Runnable alone = this::stopSelf;
    private final Runnable fold = () -> expand(false);
    private final JSONObject told = new JSONObject();
    private WindowManager windows;
    private NotificationManager notifications;
    private SharedPreferences prefs;
    private WindowManager.LayoutParams layout;
    private LinearLayout panel;
    private LinearLayout compact;
    private LinearLayout full;
    private View signal;
    private Button quick;
    private TextView summary;
    private TextView stateLabel;
    private TextView detail;
    private TextView facts;
    private Button action;
    private Button pause;
    private LinearLayout settings;
    private String shownSettings = "";
    private final Rect sentBounds = new Rect();

    private LocalBot bot;
    private PowerManager.WakeLock awake;
    private volatile LocalServerSocket server;
    private volatile OutputStream out;
    private volatile boolean closed;
    private boolean connected;
    private boolean expanded;
    private boolean hidden;
    private boolean triedHiding;

    @Override public void onCreate() {
        super.onCreate();
        windows = getSystemService(WindowManager.class);
        notifications = getSystemService(NotificationManager.class);
        prefs = getSharedPreferences("remote", MODE_PRIVATE);
        notifications.createNotificationChannel(new NotificationChannel(CHANNEL, "Playing",
                NotificationManager.IMPORTANCE_LOW));
        notifications.createNotificationChannel(new NotificationChannel(ALERTS, "Run alerts",
                NotificationManager.IMPORTANCE_DEFAULT));
    }

    @Override public int onStartCommand(Intent command, int flags, int startId) {
        String asked = command == null ? null : command.getAction();
        if (DO.equals(asked)) {
            if ("close".equals(command.getStringExtra("do"))) {
                stopSelf();
            } else if ("show".equals(command.getStringExtra("do"))) {
                hidden = false;
                render();
            } else {
                say("do", command.getStringExtra("do"));
            }
            return START_NOT_STICKY;
        }
        startForeground(NOTIFICATION, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        boolean here = HERE.equals(asked);
        if (!here && !SHOW.equals(asked) || !Settings.canDrawOverlays(this)) {
            Log.w(TAG, "Not allowed to show over the game");
            stopSelf();
            return START_NOT_STICKY;
        }
        stopService(new Intent(this, OverlayService.class)); // one bot at a time
        if (panel == null) {
            showPanel();
            new Thread(this::serve, "cocfarm-remote").start();
            if (here) {
                awake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "cocfarm:bot");
                awake.acquire(); // its waits are real time, screen off or not
                bot = new LocalBot(this, problem -> main.post(() -> {
                    if (closed) return;
                    alert("Stopped by a problem", problem == null ? "See the app's log" : problem);
                    stopSelf();
                }));
                bot.start();
                render();
            }
        } else if (here && bot == null) {
            Toast.makeText(this, "A computer is playing. Stop it there first.", Toast.LENGTH_LONG).show();
        }
        return START_NOT_STICKY;
    }

    // The bot at the other end.

    private LocalServerSocket bind() throws IOException {
        long until = SystemClock.elapsedRealtime() + LAST_RUN;
        while (true) {
            try {
                return new LocalServerSocket(SOCKET);
            } catch (IOException e) {
                if (closed || SystemClock.elapsedRealtime() > until) throw e;
                SystemClock.sleep(500);
            }
        }
    }

    private void serve() {
        try (LocalServerSocket listening = bind()) {
            server = listening;
            main.post(() -> main.postDelayed(alone, ALONE));
            while (!closed) {
                try (LocalSocket peer = listening.accept()) {
                    int uid = peer.getPeerCredentials().getUid();
                    if (uid != Process.myUid() && uid != Process.ROOT_UID && uid != Process.SHELL_UID) {
                        Log.w(TAG, "Refused a connection from uid " + uid);
                        continue;
                    }
                    listen(peer);
                } catch (IOException e) {
                    if (!closed) Log.i(TAG, "The bot's connection ended: " + e.getMessage());
                }
            }
        } catch (IOException e) {
            Log.e(TAG, "Couldn't listen for the bot", e);
            main.post(() -> {
                if (closed) return;
                alert("Stopped by a problem", "The run before hasn't ended. Start again in a moment.");
                stopSelf();
            });
        }
    }

    private void listen(LocalSocket peer) throws IOException {
        BufferedReader in = new BufferedReader(new InputStreamReader(peer.getInputStream(), StandardCharsets.UTF_8));
        out = peer.getOutputStream();
        main.post(() -> {
            connected = true;
            sentBounds.setEmpty();
            main.removeCallbacks(alone);
            render();
            say("open", expanded);
            sendBounds();
        });
        try {
            for (String line; (line = in.readLine()) != null; ) {
                JSONObject said = new JSONObject(line);
                JSONObject state = said.optJSONObject("state");
                JSONObject run = state == null ? null : state.optJSONObject("run");
                if (run != null) keep(run); // here, not in hear(): after Close, the run's end still comes
                main.post(() -> hear(said));
            }
        } catch (JSONException e) {
            throw new IOException("Not JSON: " + e.getMessage(), e);
        } finally {
            out = null;
            main.post(() -> {
                connected = false;
                aside(false);
                render();
                main.postDelayed(alone, ALONE);
            });
        }
    }

    private void hear(JSONObject said) {
        if (panel == null) return;
        if (said.has("bye")) {
            stopSelf();
            return;
        }
        if (said.has("aside")) aside(said.optBoolean("aside"));
        JSONObject alert = said.optJSONObject("alert");
        if (alert != null) alert(alert.optString("title"), alert.optString("text"));
        JSONObject state = said.optJSONObject("state");
        if (state == null) return;
        for (Iterator<String> names = state.keys(); names.hasNext(); ) {
            String name = names.next();
            try {
                told.put(name, state.opt(name));
            } catch (JSONException e) {
                Log.w(TAG, "Couldn't keep " + name, e);
            }
        }
        render();
    }

    /** Keeps the run for {@link RunsActivity}, from its start on: one that's cut short is there too. */
    private void keep(JSONObject run) {
        Path folder = RunsActivity.folder(this).toPath();
        Path written = folder.resolve(run.optLong("start") + ".new");
        try {
            Files.createDirectories(folder);
            Files.write(written, run.toString().getBytes(StandardCharsets.UTF_8));
            Files.move(written, folder.resolve(run.optLong("start") + ".json"), StandardCopyOption.ATOMIC_MOVE);
        } catch (IOException e) {
            Log.w(TAG, "Couldn't keep the run", e);
        }
    }

    private void say(String what, Object value) {
        JSONObject message = new JSONObject();
        try {
            message.put(what, value);
        } catch (JSONException e) {
            Log.w(TAG, "Couldn't say " + what, e);
            return;
        }
        byte[] line = (message + "\n").getBytes(StandardCharsets.UTF_8);
        sender.execute(() -> {
            OutputStream to = out;
            if (to == null) return;
            try {
                to.write(line);
                to.flush();
            } catch (IOException e) {
                Log.i(TAG, "The bot didn't get '" + what + "': " + e.getMessage());
            }
        });
    }

    // The controls.

    private String phase() {
        return connected ? told.optString("phase", "waiting") : "offline";
    }

    private String waiting() {
        return bot == null ? "Waiting for the computer" : "Getting the bot ready";
    }

    private void showPanel() {
        panel = new LinearLayout(this) {
            @Override public boolean dispatchTouchEvent(MotionEvent event) {
                if (event.getActionMasked() == MotionEvent.ACTION_OUTSIDE) {
                    expand(false);
                    return true;
                }
                if (expanded) foldLater();
                return super.dispatchTouchEvent(event);
            }
        };
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setBackground(Ui.surface(this, Ui.BACK, Ui.EDGE, 8));

        compact = Ui.row(this);
        compact.setPadding(Ui.dp(this, 2), Ui.dp(this, 2), Ui.dp(this, 6), Ui.dp(this, 2));
        quick = Ui.button(this, "", true, v -> say("do", quickAction()));
        quick.setPadding(0, 0, 0, 0);
        Ui.cell(compact, quick, 40, 34, 0);
        LinearLayout handle = Ui.row(this);
        movable(handle, () -> expand(true));
        signal = new View(this);
        Ui.cell(handle, signal, 6, 6, 8);
        summary = Ui.text(this, "", 12, Ui.TEXT, false);
        summary.setGravity(Gravity.CENTER_VERTICAL);
        summary.setSingleLine();
        summary.setEllipsize(TextUtils.TruncateAt.END);
        Ui.cell(handle, summary, 0, 34, 7);
        Ui.cell(handle, caret(), 12, 34, 3);
        Ui.cell(compact, handle, 0, 34, 0);
        Ui.line(panel, compact, 0);

        full = Ui.stack(this);
        int pad = Ui.dp(this, 9);
        full.setPadding(pad, pad, pad, pad);
        Ui.line(panel, full, 0);
        LinearLayout top = Ui.row(this);
        TextView title = Ui.text(this, "≡  COCFARM", 12, Ui.LIME, true);
        title.setGravity(Gravity.CENTER_VERTICAL);
        title.setContentDescription("Collapse the controls. Drag to move.");
        movable(title, () -> expand(false));
        Ui.cell(top, title, 0, 36, 0);
        Button hide = Ui.button(this, "Hide", false, v -> {
            hidden = true;
            expand(false);
        });
        hide.setContentDescription("Hide the controls. The notification brings them back.");
        Ui.cell(top, hide, 60, 36, 4);
        Ui.line(full, top, 0);
        stateLabel = Ui.text(this, "", 11, Ui.LIME, true);
        Ui.line(full, stateLabel, 6);
        detail = Ui.text(this, "", 15, Ui.TEXT, false);
        detail.setMaxLines(3);
        Ui.line(full, detail, 2);
        LinearLayout controls = Ui.row(this);
        action = Ui.button(this, "", true, v -> {
            boolean start = !active();
            say("do", start ? "start" : "stop");
            if (start) expand(false); // unfolded, they'd hold the run they just started
        });
        pause = Ui.button(this, "", false, v -> {
            say("do", active() ? quickAction() : "continue");
            expand(false);
        });
        Ui.cell(controls, action, 0, 44, 0);
        Ui.cell(controls, pause, 0, 44, 6);
        Ui.line(full, controls, 8);
        LinearLayout more = Ui.stack(this);
        facts = Ui.text(this, "", 13, Ui.TEXT, false);
        Ui.line(more, facts, 4);
        settings = Ui.stack(this);
        Ui.line(more, settings, 0);
        ScrollView scroll = new ScrollView(this) {
            @Override protected void onMeasure(int width, int height) {
                int room = windows.getCurrentWindowMetrics().getBounds().height() - Ui.dp(RemoteService.this, 200);
                super.onMeasure(width, MeasureSpec.makeMeasureSpec(Math.max(room, Ui.dp(RemoteService.this, 80)),
                        MeasureSpec.AT_MOST));
            }
        };
        scroll.addView(more);
        Ui.line(full, scroll, 4);

        layout = new WindowManager.LayoutParams(Ui.dp(this, COMPACT_WIDTH), -2,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY, FLAGS, PixelFormat.TRANSLUCENT);
        layout.setTitle(WINDOW);
        layout.gravity = Gravity.TOP | Gravity.LEFT;
        layout.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS;
        layout.setFitInsetsTypes(0);
        layout.alpha = SEE_THROUGH;
        layout.x = prefs.getInt("x", Ui.dp(this, LEFT));
        layout.y = prefs.getInt("y", Ui.dp(this, TOP));
        panel.getViewTreeObserver().addOnPreDrawListener(() -> {
            keepOutOfPictures();
            sendBounds();
            return true;
        });
        render();
        windows.addView(panel, layout);
    }

    private TextView caret() {
        TextView caret = Ui.text(this, "▾", 13, Ui.MUTED, false);
        caret.setGravity(Gravity.CENTER);
        caret.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        return caret;
    }

    private void movable(View handle, Runnable click) {
        int slop = ViewConfiguration.get(this).getScaledTouchSlop();
        handle.setOnClickListener(v -> click.run());
        handle.setOnTouchListener(new View.OnTouchListener() {
            float x;
            float y;
            int left;
            int top;
            boolean moving;

            @Override public boolean onTouch(View view, MotionEvent event) {
                switch (event.getActionMasked()) {
                    case MotionEvent.ACTION_DOWN -> {
                        x = event.getRawX();
                        y = event.getRawY();
                        left = layout.x;
                        top = layout.y;
                        moving = false;
                    }
                    case MotionEvent.ACTION_MOVE -> {
                        float dx = event.getRawX() - x;
                        float dy = event.getRawY() - y;
                        moving |= Math.abs(dx) + Math.abs(dy) > slop;
                        if (moving) {
                            layout.x = left + Math.round(dx);
                            layout.y = top + Math.round(dy);
                            place();
                        }
                    }
                    case MotionEvent.ACTION_UP -> {
                        if (moving) prefs.edit().putInt("x", layout.x).putInt("y", layout.y).apply();
                        else view.performClick();
                    }
                    default -> { }
                }
                return true;
            }
        });
    }

    private boolean active() {
        return switch (phase()) {
            case "playing", "paused", "away" -> true;
            default -> false;
        };
    }

    /** The last run ended because the storages were full: the next can go on all the same. */
    private boolean endedFull() {
        JSONObject run = told.optJSONObject("run");
        return phase().equals("waiting") && run != null && run.optBoolean("full");
    }

    private String quickAction() {
        return switch (phase()) {
            case "playing", "away" -> "pause";
            case "paused" -> "resume";
            default -> "start";
        };
    }

    private void expand(boolean open) {
        if (expanded != open) {
            expanded = open;
            say("open", open);
        }
        if (open) foldLater();
        else main.removeCallbacks(fold);
        render();
    }

    private void foldLater() {
        main.removeCallbacks(fold);
        main.postDelayed(fold, LEFT_OPEN);
    }

    private void render() {
        if (panel == null) return;
        String phase = phase();
        String text = connected ? told.optString("text") : waiting();
        boolean calm = phase.equals("playing");
        int tint = calm ? Ui.LIME : phase.equals("offline") ? Ui.MUTED : Ui.WARN;
        boolean show = !hidden && told.optBoolean("show", true);
        panel.setVisibility(show ? View.VISIBLE : View.GONE);
        compact.setVisibility(expanded ? View.GONE : View.VISIBLE);
        full.setVisibility(expanded ? View.VISIBLE : View.GONE);
        signal.setBackground(Ui.surface(this, tint, 0, 3));
        summary.setText(text);
        String next = quickAction();
        quick.setText(next.equals("pause") ? "❚❚" : "▶\uFE0E");
        quick.setContentDescription(next);
        Ui.primaryFill(quick, calm ? Ui.LIME : Ui.WARN);
        stateLabel.setText(phase.equals("offline") ? (bot == null ? "COMPUTER NOT CONNECTED" : "STARTING") : phase.toUpperCase(java.util.Locale.ROOT));
        stateLabel.setTextColor(tint);
        detail.setText(text);
        JSONObject run = told.optJSONObject("run");
        String more = run == null ? "" : RunsActivity.lines(run);
        facts.setText(more);
        facts.setVisibility(more.isEmpty() ? View.GONE : View.VISIBLE);
        action.setText(active() ? "Stop" : "Start");
        Ui.primaryFill(action, active() ? Ui.WARN : Ui.LIME);
        pause.setText(endedFull() ? "Continue" : next.equals("resume") ? "Resume" : "Pause");
        pause.setVisibility(active() || endedFull() ? View.VISIBLE : View.GONE);
        for (Button button : new Button[]{quick, action, pause}) button.setEnabled(connected);
        renderSettings();
        int flags = (layout.flags & WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE) | FLAGS
                | (expanded ? WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH : 0)
                | (bot != null && calm ? WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON : 0);
        int width = Ui.dp(this, expanded ? EXPANDED_WIDTH : COMPACT_WIDTH);
        float alpha = expanded ? 1f : SEE_THROUGH;
        if (layout.flags != flags || layout.width != width || layout.alpha != alpha) {
            layout.flags = flags;
            layout.width = width;
            layout.alpha = alpha;
            place();
        }
        playing = connected && active();
        notifications.notify(NOTIFICATION, notification());
    }

    /** One button for each setting the bot offers, going round its choices. */
    private void renderSettings() {
        JSONArray offered = told.optJSONArray("settings");
        String now = offered == null ? "" : offered.toString();
        if (now.equals(shownSettings)) return;
        shownSettings = now;
        settings.removeAllViews();
        for (int n = 0; offered != null && n < offered.length(); n++) {
            JSONObject setting = offered.optJSONObject(n);
            JSONArray choices = setting == null ? null : setting.optJSONArray("choices");
            if (choices == null || choices.length() == 0) continue;
            int at = -1;
            for (int i = 0; i < choices.length(); i++) {
                if (choices.optJSONArray(i).optString(0).equals(setting.optString("value"))) at = i;
            }
            String after = choices.optJSONArray((at + 1) % choices.length()).optString(0);
            LinearLayout row = Ui.row(this);
            TextView label = Ui.text(this, setting.optString("label"), 13, Ui.MUTED, false);
            label.setGravity(Gravity.CENTER_VERTICAL);
            Ui.cell(row, label, 0, 38, 0);
            Button value = Ui.button(this, at < 0 ? setting.optString("value") : choices.optJSONArray(at).optString(1),
                    false, v -> {
                        JSONObject change = new JSONObject();
                        try {
                            change.put("key", setting.optString("key")).put("value", after);
                        } catch (JSONException e) {
                            Log.w(TAG, "Couldn't change a setting", e);
                            return;
                        }
                        say("set", change);
                    });
            value.setContentDescription(setting.optString("label") + ": " + value.getText());
            Ui.cell(row, value, 150, 38, 6);
            Ui.line(settings, row, 4);
        }
    }

    /** While the bot taps something under the controls, they let its touch through. */
    private void aside(boolean step) {
        main.removeCallbacks(backInPlace);
        if (step) main.postDelayed(backInPlace, ASIDE_AT_MOST);
        if (panel == null) return;
        int flag = WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE;
        int flags = step ? layout.flags | flag : layout.flags & ~flag;
        if (flags == layout.flags) return;
        layout.flags = flags;
        place();
    }

    private void place() {
        if (panel == null || !panel.isAttachedToWindow()) return;
        Rect screen = windows.getCurrentWindowMetrics().getBounds();
        int height = expanded ? Math.min(panel.getHeight(), screen.height()) : panel.getHeight();
        layout.x = Math.max(0, Math.min(layout.x, screen.width() - layout.width));
        layout.y = Math.max(0, Math.min(layout.y, screen.height() - height));
        windows.updateViewLayout(panel, layout);
        panel.invalidate();
    }

    /** Tells the bot where the controls lie, so it can ask them aside. */
    private void sendBounds() {
        if (panel.getWidth() <= 0) return;
        int[] origin = new int[2];
        panel.getLocationOnScreen(origin);
        Rect now = new Rect(origin[0], origin[1], origin[0] + panel.getWidth(), origin[1] + panel.getHeight());
        if (now.equals(sentBounds) || out == null) return;
        sentBounds.set(now);
        say("bounds", new JSONArray(java.util.List.of(now.left, now.top, now.right, now.bottom)));
    }

    /**
     * The bot looks at the game through screen captures: without this, the controls would hide what's
     * under them. Android has the switch (its own rounded corners use it) but no public way to it.
     */
    private void keepOutOfPictures() {
        try {
            Object root = panel.getRootSurfaceControl();
            if (root == null) return;
            SurfaceControl surface = (SurfaceControl) HiddenApiBypass.invoke(root.getClass(), root, "getSurfaceControl");
            if (surface == null || !surface.isValid()) return;
            try (SurfaceControl.Transaction change = new SurfaceControl.Transaction()) {
                HiddenApiBypass.invoke(SurfaceControl.Transaction.class, change, "setSkipScreenshot", surface, true);
                change.apply();
            }
            if (!triedHiding) say("unseen", true);
        } catch (ReflectiveOperationException | RuntimeException | LinkageError e) {
            if (!triedHiding) {
                Log.w(TAG, "The controls will show in the bot's pictures", e);
                say("unseen", false);
            }
        }
        triedHiding = out != null;
    }

    // Notifications.

    private Notification notification() {
        String text = connected ? told.optString("text") : waiting();
        Notification.Builder builder = new Notification.Builder(this, CHANNEL)
                .setColor(Ui.LIME).setSmallIcon(R.drawable.ic_status)
                .setContentTitle(getString(R.string.app_name) + " · " + phase())
                .setContentText(text).setOnlyAlertOnce(true).setOngoing(true)
                .setContentIntent(press("show"));
        if (connected) {
            String next = quickAction();
            builder.addAction(new Notification.Action.Builder(null,
                    next.substring(0, 1).toUpperCase(java.util.Locale.ROOT) + next.substring(1), press(next)).build());
            if (endedFull()) builder.addAction(new Notification.Action.Builder(null, "Continue", press("continue")).build());
            if (active()) builder.addAction(new Notification.Action.Builder(null, "Stop", press("stop")).build());
        }
        if (bot != null) builder.addAction(new Notification.Action.Builder(null, "Close", press("close")).build());
        return builder.build();
    }

    private void alert(String title, String text) {
        notifications.notify(ALERT, new Notification.Builder(this, ALERTS)
                .setColor(Ui.LIME).setSmallIcon(R.drawable.ic_status)
                .setContentTitle(getString(R.string.app_name) + " · " + title).setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text)).setAutoCancel(true)
                .setContentIntent(press("show")).build());
    }

    private PendingIntent press(String what) {
        return PendingIntent.getService(this, what.hashCode(),
                new Intent(this, RemoteService.class).setAction(DO).putExtra("do", what), PendingIntent.FLAG_IMMUTABLE);
    }

    @Override public void onConfigurationChanged(Configuration configuration) {
        super.onConfigurationChanged(configuration);
        if (panel != null) panel.post(this::place);
    }

    @Override public void onDestroy() {
        closed = true;
        playing = false;
        if (bot != null) bot.leave();
        if (awake != null) awake.release();
        main.removeCallbacksAndMessages(null);
        sender.shutdown();
        LocalServerSocket listening = server;
        if (listening != null) {
            try {
                Os.shutdown(listening.getFileDescriptor(), OsConstants.SHUT_RDWR); // close() doesn't wake accept()
            } catch (ErrnoException e) {
                Log.d(TAG, "Nobody was being listened for", e);
            }
        }
        if (panel != null && panel.isAttachedToWindow()) windows.removeViewImmediate(panel);
        panel = null;
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
