package org.cocfarm.marble;

import android.content.Context;
import android.content.res.ColorStateList;
import android.util.Log;
import android.view.Gravity;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.Arrays;
import java.util.Comparator;
import java.util.Locale;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The bot's runs, as farmbot/panel.py describes them: a file each, named by the run's start. */
final class Runs {
    private static final String TAG = "CocfarmRuns";
    private static final int FIGURE_WIDTH = 60;

    private Runs() {}

    private static File folder(Context context) {
        return new File(context.getFilesDir(), "cocfarm/runs");
    }

    static void keep(Context context, JSONObject run) {
        Path folder = folder(context).toPath();
        Path written = folder.resolve(run.optLong("start") + ".new");
        try {
            Files.createDirectories(folder);
            Files.write(written, run.toString().getBytes(StandardCharsets.UTF_8));
            Files.move(written, folder.resolve(run.optLong("start") + ".json"), StandardCopyOption.ATOMIC_MOVE);
        } catch (IOException e) {
            Log.w(TAG, "Couldn't keep the run", e);
        }
    }

    static File[] newestFirst(Context context) {
        File[] files = folder(context).listFiles((folder, name) -> name.matches("\\d+\\.json"));
        if (files == null) return new File[0];
        Arrays.sort(files, Comparator.comparingLong(Runs::start).reversed());
        return files;
    }

    private static long start(File file) {
        return Long.parseLong(file.getName().replace(".json", ""));
    }

    /** The run in {@code file}; null if it doesn't read. */
    static JSONObject read(File file) {
        try {
            return new JSONObject(new String(Files.readAllBytes(file.toPath()), StandardCharsets.UTF_8));
        } catch (IOException | JSONException e) {
            Log.w(TAG, "Couldn't read " + file, e);
            return null;
        }
    }

    static String length(JSONObject run) {
        long minutes = (run.optLong("end") - run.optLong("start")) / 60_000;
        return minutes < 60 ? minutes + " min" : minutes / 60 + " h " + minutes % 60 + " min";
    }

    static String amounts(long gold, long elixir, long dark, boolean builder) {
        String basic = String.format(Locale.US, "%+,d gold  ·  %+,d elixir", gold, elixir);
        return builder ? basic : basic + String.format(Locale.US, "  ·  %+,d dark", dark);
    }

    /** Totals include collections and both sides of conversions. Keep the battle rows for comparison. */
    private static void totals(LinearLayout parent, JSONArray totals) {
        Context context = parent.getContext();
        int excluded = 0;
        for (int i = 0; i < totals.length(); i++) {
            JSONObject v = totals.optJSONObject(i);
            if (v == null) continue;
            boolean builder = "Builder Base".equals(v.optString("name"));
            Ui.line(parent, Ui.title(context, v.optString("name") + " total", 16), 10);
            Ui.line(parent, Ui.text(context, amounts(v.optLong("gold"), v.optLong("elixir"),
                    v.optLong("dark"), builder), 14, Ui.TEXT), 2);
            excluded += v.optInt("excluded");
        }
        String note = "Before upgrades and search fees";
        if (excluded > 0) note += "  ·  " + excluded + " unverified changes excluded";
        Ui.line(parent, Ui.text(context, note, 13, Ui.MUTED), 5);
    }

    /** Lays out what the run did: its villages with their loot, then the rest. */
    static void show(LinearLayout parent, JSONObject run) {
        Context context = parent.getContext();
        JSONArray villages = run.optJSONArray("villages");
        JSONArray sums = run.optJSONArray("totals");
        if (sums != null && sums.length() > 0) {
            totals(parent, sums);
            if (villages != null && villages.length() > 0)
                Ui.line(parent, Ui.title(context, "Battle loot", 15), 14);
        }
        for (int n = 0; villages != null && n < villages.length(); n++) {
            JSONObject village = villages.optJSONObject(n);
            LinearLayout row = Ui.row(context);
            row.addView(Ui.text(context, village.optString("name"), 14, Ui.TEXT), new LinearLayout.LayoutParams(0, -2, 1));
            figure(row, village.optLong("gold"), "gold", R.drawable.ic_coin, 0xffffd54a);
            figure(row, village.optLong("elixir"), "elixir", R.drawable.ic_drop, 0xfff58be6);
            figure(row, village.optLong("dark"), "dark elixir", R.drawable.ic_drop, 0xffa99bff);
            Ui.line(parent, row, 8);
            int battles = village.optInt("battles");
            String summary = battles + (battles == 1 ? " battle" : " battles");
            if (!village.isNull("stars")) summary += "  ·  " + village.optDouble("stars") + " stars";
            if (!village.isNull("damage")) summary += "  ·  " + village.optInt("damage") + "% damage";
            Ui.line(parent, Ui.text(context, summary, 13, Ui.MUTED), 0);
        }
        JSONObject games = run.optJSONObject("games");
        if (games != null && games.optInt("gained") > 0) {
            LinearLayout row = Ui.row(context);
            row.addView(Ui.text(context, "Clan Games", 14, Ui.TEXT), new LinearLayout.LayoutParams(0, -2, 1));
            row.addView(Ui.text(context, String.format(Locale.US, "+%,d points", games.optInt("gained")), 14, Ui.TEXT),
                    new LinearLayout.LayoutParams(Ui.dp(context, 3 * FIGURE_WIDTH), -2)); // under the loot
            Ui.line(parent, row, 8);
            Ui.line(parent, Ui.text(context, String.format(Locale.US, "%,d in total", games.optInt("score")), 13, Ui.MUTED), 0);
        }
        JSONObject progress = run.optJSONObject("progress");
        JSONArray jobs = progress == null ? null : progress.optJSONArray("started");
        if (jobs != null && jobs.length() > 0) {
            Ui.line(parent, Ui.title(context, "Upgrade spending", 15), 12);
            for (int i = 0; i < jobs.length(); i++) {
                JSONObject job = jobs.optJSONObject(i);
                if (job != null) Ui.line(parent, Ui.text(context, String.format(Locale.US, "%s  ·  %,d %s",
                        job.optString("name"), job.optLong("cost"), job.optString("resource").replace("dark", "dark elixir")),
                        14, Ui.TEXT), 4);
            }
        }
        // "lines": how the runs before version 0.11 said all of it.
        for (String name : new String[]{"other", "lines"}) {
            JSONArray lines = run.optJSONArray(name);
            for (int n = 0; lines != null && n < lines.length(); n++) {
                if (!lines.optString(n).contains("Ran for")) Ui.line(parent, Ui.text(context, lines.optString(n), 13, Ui.MUTED), 4);
            }
        }
    }

    /** One of a row's figures. Nothing gained leaves its place empty, so that rows line up. */
    private static void figure(LinearLayout row, long amount, String of, int icon, int color) {
        Context context = row.getContext();
        TextView figure = Ui.text(context, amount == 0 ? "" : brief(amount), 14, Ui.TEXT);
        figure.setGravity(Gravity.CENTER_VERTICAL);
        if (amount != 0) {
            figure.setCompoundDrawablesRelativeWithIntrinsicBounds(icon, 0, 0, 0);
            figure.setCompoundDrawableTintList(ColorStateList.valueOf(color));
            figure.setCompoundDrawablePadding(Ui.dp(context, 4));
            figure.setContentDescription(String.format(Locale.US, "%,d %s", amount, of));
        }
        row.addView(figure, new LinearLayout.LayoutParams(Ui.dp(context, FIGURE_WIDTH), -2));
    }

    private static String brief(long amount) {
        if (Math.abs(amount) >= 1_000_000) return String.format(Locale.US, "%.1fM", amount / 1e6);
        if (Math.abs(amount) >= 1_000) return amount / 1_000 + "K";
        return String.valueOf(amount);
    }
}
