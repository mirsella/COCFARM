package org.cocfarm.marble;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Bundle;
import android.provider.Settings;
import android.text.format.DateFormat;
import android.text.format.DateUtils;
import android.util.Log;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Date;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.TimeUnit;

import org.json.JSONObject;

/** Starts the bot over the game, and shows its runs. */
public final class MainActivity extends Activity {
    private static final String TAG = "Cocfarm";
    private static final int PAGE_SIZE = 10;
    private static final long MINUTE = 60_000;
    private Dashboard dashboard;
    private LinearLayout setup;
    private LinearLayout upgrades;
    private LinearLayout loot;
    private LinearLayout runs;
    private Button more;
    private Button queue;
    private Button farm;
    /** What to start once the player has answered whether the app may notify. */
    private String starting;
    /** The last run ended because the storages were full: the next can go on all the same. */
    private boolean endedFull;
    private boolean rooted;
    private boolean rootMissing;
    private int wanted = PAGE_SIZE;
    /** The runs opened in the history, by their start. */
    private final Set<Long> opened = new HashSet<>();
    /** The times left go down while they're looked at. */
    private final Runnable tick = new Runnable() {
        @Override public void run() {
            dashboard.upgrades(upgrades);
            upgrades.postDelayed(this, MINUTE);
        }
    };

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout page = Ui.stack(this);
        page.setBackgroundColor(Ui.BACK);
        getWindow().setDecorFitsSystemWindows(false);
        page.setOnApplyWindowInsetsListener((view, insets) -> {
            var system = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            view.setPadding(system.left, system.top, system.right, system.bottom);
            return insets;
        });
        int side = Ui.dp(this, 20);

        dashboard = new Dashboard(this);
        Pages pages = new Pages(this);
        LinearLayout first = pages.add("Upgrades");
        setup = Ui.stack(this);
        upgrades = Ui.stack(this);
        Ui.line(first, setup, 0);
        Ui.line(first, upgrades, 0);
        loot = pages.add("Loot");
        LinearLayout history = pages.add("History");
        runs = Ui.stack(this);
        Ui.line(history, runs, 0);
        more = Ui.button(this, "Show more", false, v -> {
            wanted += PAGE_SIZE;
            showRuns(Runs.newestFirst(this));
        });
        more.setMinHeight(Ui.dp(this, 44));
        Ui.line(history, more, 24);

        LinearLayout top = Ui.row(this);
        top.setPadding(side, Ui.dp(this, 8), side, Ui.dp(this, 4));
        ImageView logo = new ImageView(this);
        logo.setImageResource(R.drawable.ic_logo);
        Ui.cell(top, logo, 18, 28, 0);
        Ui.cell(top, pages.tabs, 0, 48, 20);
        Ui.line(page, top, 0);
        page.addView(pages, new LinearLayout.LayoutParams(-1, 0, 1));

        LinearLayout bar = Ui.row(this);
        bar.setPadding(side, Ui.dp(this, 12), side, Ui.dp(this, 16));
        queue = Ui.button(this, "", false, v -> {
            if (RemoteService.playing) RemoteService.press(this, "stop");
            else start("queue");
        });
        farm = Ui.button(this, "", true, v -> {
            if (RemoteService.playing) LaunchActivity.openGame(this);
            else start(endedFull ? "continue" : "start");
        });
        for (Button button : new Button[]{queue, farm}) button.setTextSize(16);
        Ui.cell(bar, queue, 0, 56, 0);
        Ui.cell(bar, farm, 0, 56, 10);
        Ui.line(page, bar, 0);
        setContentView(page);
    }

    @Override public void onResume() {
        super.onResume();
        RemoteService.watcher = this::refresh;
        if (!rooted) checkRoot();
        UpgradeAlarm.check(this);
        refresh();
        upgrades.postDelayed(tick, MINUTE);
    }

    @Override public void onPause() {
        RemoteService.watcher = null;
        upgrades.removeCallbacks(tick);
        super.onPause();
    }

    private void refresh() {
        boolean overlay = Settings.canDrawOverlays(this);
        setup.removeAllViews();
        if (!overlay || rootMissing) {
            Ui.line(setup, Ui.heading(this, "Before playing", 24), 12);
            if (rootMissing) Ui.line(setup, Ui.text(this, "Grant TwinHalls root access in your root manager.", 15, Ui.TEXT), 12);
            if (!overlay) {
                LinearLayout row = Ui.row(this);
                row.addView(Ui.text(this, "Let its controls show over the game.", 15, Ui.TEXT),
                        new LinearLayout.LayoutParams(0, -2, 1));
                Ui.cell(row, Ui.button(this, "Allow", false, v -> startActivity(new Intent(
                        Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName())))), 80, 44, 12);
                Ui.line(setup, row, 8);
            }
            Ui.line(setup, Ui.text(this, "Set the game's language to English.", 15, Ui.TEXT), 12);
            Ui.line(setup, Ui.text(this, "Supercell can ban accounts that use a bot.", 15, Ui.WARN), 12);
            setup.setPadding(0, 0, 0, Ui.dp(this, 20));
        }
        File[] files = Runs.newestFirst(this);
        dashboard.read(files);
        dashboard.upgrades(upgrades);
        dashboard.loot(loot);
        showRuns(files);
        boolean playing = RemoteService.playing;
        farm.setText(playing ? "Back to the game" : endedFull ? "Farm anyway" : "Full farm");
        queue.setText(playing ? "Stop" : "Queue upgrades");
        Ui.enable(farm, playing || overlay && !rootMissing); // (a computer's bot needs no root here)
        Ui.enable(queue, farm.isEnabled());
    }

    private void showRuns(File[] files) {
        runs.removeAllViews();
        endedFull = false;
        String day = "";
        for (int n = 0; n < Math.min(files.length, wanted); n++) {
            JSONObject run = Runs.read(files[n]);
            if (run == null) continue;
            if (n == 0) endedFull = run.optBoolean("full");
            String on = day(run.optLong("start"));
            if (!on.equals(day)) Ui.line(runs, Ui.heading(this, on, 20), day.isEmpty() ? 12 : 28);
            Ui.line(runs, run(run, n == 0 && RemoteService.playing), on.equals(day) ? 6 : 12);
            day = on;
        }
        if (files.length == 0) Ui.line(runs, Ui.text(this, "Your runs show here.", 14, Ui.MUTED), 16);
        more.setVisibility(wanted < files.length ? View.VISIBLE : View.GONE);
    }

    private String day(long time) {
        if (DateUtils.isToday(time)) return "Today";
        if (DateUtils.isToday(time + DateUtils.DAY_IN_MILLIS)) return "Yesterday";
        return DateUtils.formatDateTime(this, time, DateUtils.FORMAT_SHOW_WEEKDAY | DateUtils.FORMAT_SHOW_DATE);
    }

    private View run(JSONObject run, boolean going) {
        LinearLayout shown = Ui.stack(this);
        long start = run.optLong("start");
        boolean open = opened.contains(start);
        LinearLayout top = Ui.row(this);
        top.addView(Ui.title(this, DateFormat.getTimeFormat(this).format(new Date(start)), 16));
        TextView length = Ui.text(this, going ? "Playing now" : Runs.length(run), 14, going ? Ui.GOLD : Ui.MUTED);
        length.setPadding(Ui.dp(this, 10), 0, 0, 0);
        top.addView(length, new LinearLayout.LayoutParams(0, -2, 1));
        Ui.line(shown, top, 0);
        Runs.loot(shown, run);
        String ended = run.optString("ended");
        boolean wrong = ended.isEmpty() || ended.startsWith("Stopped by a problem");
        // Why it ended, when that isn't plain from what it brought.
        boolean plain = !going && !wrong && shown.getChildCount() > 1;
        if (!going && (!plain || open))
            Ui.line(shown, Ui.text(this, ended.isEmpty() ? "Cut short" : ended, 14, wrong ? Ui.WARN : Ui.MUTED), 6);
        LinearLayout details = Ui.stack(this);
        Runs.details(details, run);
        if (open) Ui.line(shown, details, 0);
        int side = Ui.dp(this, 14);
        shown.setPadding(side, Ui.dp(this, 12), side, Ui.dp(this, 14));
        shown.setBackground(Ui.pressable(this, Ui.PANEL));
        if (!plain && details.getChildCount() == 0) return shown; // nothing to open
        ImageView arrow = Ui.image(this, R.drawable.ic_open, Ui.MUTED);
        arrow.setRotation(open ? 180 : 0);
        Ui.cell(top, arrow, 22, 22, 0);
        shown.setOnClickListener(v -> {
            if (!opened.remove(start)) opened.add(start);
            showRuns(Runs.newestFirst(this));
        });
        shown.setStateDescription(open ? "Open" : "Closed");
        return shown;
    }

    /** Has the bot play ({@code how}: see RemoteService.THEN), asking first whether the app may notify. */
    private void start(String how) {
        SharedPreferences prefs = getPreferences(MODE_PRIVATE);
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
                && !prefs.getBoolean("notificationAsked", false)) {
            prefs.edit().putBoolean("notificationAsked", true).apply(); // asked a single time
            starting = how;
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
            return;
        }
        LaunchActivity.play(this, how);
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(request, permissions, grants);
        if (starting != null) start(starting);
        starting = null;
    }

    private void checkRoot() {
        new Thread(() -> {
            boolean found = hasRoot();
            runOnUiThread(() -> {
                if (isDestroyed()) return;
                rooted = found;
                rootMissing = !found;
                refresh();
            });
        }, "cocfarm-root-check").start();
    }

    private static boolean hasRoot() {
        Process su = null;
        try {
            su = new ProcessBuilder("su", "-c", "id -u").start();
            return su.waitFor(15, TimeUnit.SECONDS) // it may be asking the player
                    && new String(su.getInputStream().readAllBytes(), StandardCharsets.UTF_8).trim().equals("0");
        } catch (IOException | InterruptedException e) {
            Log.i(TAG, "No root: " + e.getMessage());
            return false;
        } finally {
            if (su != null) su.destroy();
        }
    }
}
