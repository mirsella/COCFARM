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
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Date;
import java.util.concurrent.TimeUnit;

import org.json.JSONObject;

/** Starts the bot over the game, and shows its runs. */
public final class MainActivity extends Activity {
    private static final String TAG = "Cocfarm";
    private static final String GAME = "com.supercell.clashofclans";
    private static final int PAGE_SIZE = 10;
    private LinearLayout setup;
    private LinearLayout runs;
    private Dashboard dashboard;
    private Button more;
    private Button second;
    private Button first;
    /** What to start once the player has answered whether the app may notify. */
    private String starting;
    private boolean rooted;
    private boolean rootMissing;
    private int wanted = PAGE_SIZE;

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

        LinearLayout heading = Ui.row(this);
        heading.setPadding(side, Ui.dp(this, 10), side, Ui.dp(this, 4));
        android.widget.ImageView logo = new android.widget.ImageView(this);
        logo.setImageResource(R.drawable.ic_marble);
        Ui.cell(heading, logo, 36, 36, 0);
        Ui.cell(heading, Ui.title(this, getString(R.string.app_name), 22), 0, 38, 8);
        Ui.line(page, heading, 0);
        dashboard = new Dashboard(this, this::showRuns);
        Ui.line(page, dashboard.tabs, 0);

        LinearLayout content = Ui.stack(this);
        content.setPadding(side, 0, side, side);
        setup = Ui.stack(this);
        runs = Ui.stack(this);
        Ui.line(content, runs, 0);
        Ui.line(content, setup, 0);
        more = Ui.button(this, "Show more", false, v -> {
            wanted += PAGE_SIZE;
            showRuns();
        });
        more.setMinHeight(Ui.dp(this, 44));
        Ui.line(content, more, 24);
        ScrollView scroll = new ScrollView(this);
        dashboard.scroll = scroll;
        scroll.addView(content);
        page.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));

        LinearLayout bar = Ui.row(this);
        bar.setPadding(side, Ui.dp(this, 12), side, Ui.dp(this, 16));
        second = Ui.button(this, "", false, v -> {
            if (RemoteService.playing) RemoteService.press(this, "stop");
            else start("continue");
        });
        first = Ui.button(this, "", true, v -> {
            if (RemoteService.playing) openGame();
            else start("start");
        });
        for (Button button : new Button[]{second, first}) button.setTextSize(16);
        Ui.cell(bar, second, 0, 56, 0);
        Ui.cell(bar, first, 0, 56, 0);
        Ui.line(page, bar, 0);
        setContentView(page);
    }

    @Override public void onResume() {
        super.onResume();
        RemoteService.watcher = this::refresh;
        if (!rooted) checkRoot();
        refresh();
    }

    @Override public void onPause() {
        RemoteService.watcher = null;
        super.onPause();
    }

    private void refresh() {
        boolean overlay = Settings.canDrawOverlays(this);
        setup.removeAllViews();
        if (!overlay || rootMissing) {
            Ui.line(setup, Ui.title(this, "Before playing", 18), 24);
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
        }
        showRuns();
        Ui.enable(first, RemoteService.playing || overlay && !rootMissing); // (a computer's bot needs no root here)
        Ui.enable(second, first.isEnabled());
    }

    private void showRuns() {
        runs.removeAllViews();
        File[] files = Runs.newestFirst(this);
        boolean history = dashboard.show(runs, files);
        setup.setVisibility(files.length == 0 || dashboard.page == 0 ? View.VISIBLE : View.GONE);
        boolean endedFull = false;
        String day = "";
        for (int n = 0; n < Math.min(files.length, history ? wanted : 1); n++) {
            JSONObject run = Runs.read(files[n]);
            if (run == null) continue;
            if (n == 0) endedFull = run.optBoolean("full");
            if (!history) break;
            String on = day(run.optLong("start"));
            if (!on.equals(day)) Ui.line(runs, Ui.title(this, on, 20), day.isEmpty() ? 16 : 32);
            Ui.line(runs, run(run, n == 0 && RemoteService.playing), on.equals(day) ? 24 : 10);
            day = on;
        }
        if (files.length == 0 && history) Ui.line(runs, Ui.text(this, "Your runs will appear here.", 15, Ui.MUTED), 24);
        more.setVisibility(history && wanted < files.length ? View.VISIBLE : View.GONE);

        boolean playing = RemoteService.playing;
        first.setText(playing ? "Back to the game" : "Start");
        second.setText(playing ? "Stop" : "Continue");
        second.setVisibility(playing || endedFull ? View.VISIBLE : View.GONE);
        ((LinearLayout.LayoutParams) first.getLayoutParams()).leftMargin =
                second.getVisibility() == View.VISIBLE ? Ui.dp(this, 12) : 0;
    }

    private String day(long time) {
        if (DateUtils.isToday(time)) return "Today";
        if (DateUtils.isToday(time + DateUtils.DAY_IN_MILLIS)) return "Yesterday";
        return DateUtils.formatDateTime(this, time, DateUtils.FORMAT_SHOW_WEEKDAY | DateUtils.FORMAT_SHOW_DATE);
    }

    private View run(JSONObject run, boolean going) {
        LinearLayout shown = Ui.stack(this);
        LinearLayout top = Ui.row(this);
        top.addView(Ui.title(this, DateFormat.getTimeFormat(this).format(new Date(run.optLong("start"))), 16));
        TextView length = Ui.text(this, Runs.length(run), 14, Ui.MUTED);
        length.setPadding(Ui.dp(this, 10), 0, 0, 0);
        top.addView(length);
        Ui.line(shown, top, 0);
        String ended = run.optString("ended");
        boolean wrong = ended.isEmpty() || ended.startsWith("Stopped by a problem");
        Ui.line(shown, Ui.text(this, going ? "Playing now" : ended.isEmpty() ? "Cut short" : ended, 14,
                going ? Ui.LIME : wrong ? Ui.WARN : Ui.MUTED), 0);
        Runs.show(shown, run);
        dashboard.details(shown, run);
        return shown;
    }

    /** Opens the game with the controls over it, and has the bot play: "start" or "continue". */
    private void start(String how) {
        SharedPreferences prefs = getPreferences(MODE_PRIVATE);
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
                && !prefs.getBoolean("notificationAsked", false)) {
            prefs.edit().putBoolean("notificationAsked", true).apply(); // asked a single time
            starting = how;
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
            return;
        }
        try {
            startForegroundService(new Intent(this, RemoteService.class).setAction(RemoteService.HERE)
                    .putExtra(RemoteService.THEN, how));
        } catch (RuntimeException e) {
            Log.e(TAG, "Couldn't start the controls", e);
            Toast.makeText(this, "Couldn't show the controls. Reopen TwinHalls and try again.", Toast.LENGTH_LONG).show();
            return;
        }
        openGame();
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(request, permissions, grants);
        if (starting != null) start(starting);
        starting = null;
    }

    private void openGame() {
        Intent game = getPackageManager().getLaunchIntentForPackage(GAME);
        if (game == null) Toast.makeText(this, "Clash of Clans isn't installed.", Toast.LENGTH_LONG).show();
        else startActivity(game);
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
