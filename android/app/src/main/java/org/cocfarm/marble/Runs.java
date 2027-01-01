package org.cocfarm.marble;

import android.app.Activity;
import android.content.Context;
import android.content.res.ColorStateList;
import android.util.Log;
import android.view.Gravity;
import android.widget.ImageView;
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
import java.util.List;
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
        long time = run.optLong("end") - run.optLong("start");
        long minutes = time / 60_000;
        if (minutes == 0) return time / 1000 + " s";
        return minutes < 60 ? minutes + " min" : minutes / 60 + " h " + minutes % 60 + " min";
    }

    private static String amounts(JSONArray gain) {
        StringBuilder all = new StringBuilder();
        String[] of = {" gold", " elixir", " dark elixir"};
        for (int n = 0; n < of.length; n++) {
            if (gain.optLong(n) != 0) all.append(all.length() == 0 ? "" : ", ").append(brief(gain.optLong(n))).append(of[n]);
        }
        return all.length() == 0 ? "nothing" : all.toString();
    }

    /** What each village gained: collections and both sides of conversions too, or the battles alone in older runs. */
    static void loot(LinearLayout parent, JSONObject run) {
        JSONArray sums = run.optJSONArray("totals");
        boolean whole = sums != null && sums.length() > 0;
        if (!whole) sums = run.optJSONArray("villages");
        for (int n = 0; sums != null && n < sums.length(); n++) {
            JSONObject village = sums.optJSONObject(n);
            if (village != null) gained(parent, village);
        }
    }

    private static void gained(LinearLayout parent, JSONObject village) {
        Context context = parent.getContext();
        LinearLayout row = Ui.row(context);
        row.addView(Ui.text(context, village.optString("name"), 14, Ui.TEXT), new LinearLayout.LayoutParams(0, -2, 1));
        figure(row, village.optLong("gold"), "gold", R.drawable.ic_coin, Ui.GOLD);
        figure(row, village.optLong("elixir"), "elixir", R.drawable.ic_drop, Ui.ELIXIR);
        figure(row, village.optLong("dark"), "dark elixir", R.drawable.ic_drop, Ui.DARK);
        Ui.line(parent, row, 8);
    }

    /** What the row doesn't say of the run: its battles, collections and upgrades. */
    static void details(LinearLayout parent, JSONObject run) {
        JSONObject progress = run.optJSONObject("progress");
        if (progress == null) progress = new JSONObject();
        int excluded = 0;
        for (JSONObject village : Dashboard.items(run, "totals")) excluded += village.optInt("excluded");
        if (excluded > 0) line(parent, "Not counted", excluded + (excluded == 1 ? " unclear change" : " unclear changes"));

        List<JSONObject> villages = Dashboard.items(run, "villages");
        List<JSONObject> records = Dashboard.items(progress, "battles");
        if (!villages.isEmpty() || !records.isEmpty()) part(parent, "Battles");
        for (JSONObject battle : records) // (the one being fought has no result yet)
            if (!battle.isNull("stars") || !run.optString("ended").isEmpty()) battle(parent, battle);
        for (JSONObject village : villages) {
            List<JSONObject> results = Dashboard.items(village, "results");
            if (village.optString("name").equals("Home village") && !records.isEmpty() && records.size() >= results.size())
                continue; // the same battles
            for (JSONObject battle : results) line(parent, village.optString("name"), score(battle));
            if (results.isEmpty()) line(parent, village.optString("name"), String.valueOf(village.optInt("battles")));
        }
        List<JSONObject> transfers = Dashboard.items(progress, "transfers");
        if (!transfers.isEmpty()) part(parent, "Collected");
        for (JSONObject item : transfers) {
            JSONArray gain = item.optJSONArray("credited");
            line(parent, item.optString("source"), gain == null ? "unclear" : amounts(gain));
        }
        List<JSONObject> jobs = Dashboard.items(progress, "started");
        if (!jobs.isEmpty()) part(parent, "Upgrades started");
        for (JSONObject job : jobs) line(parent, job.optString("name"),
                brief(job.optLong("cost")) + " " + job.optString("resource").replace("dark", "dark elixir"));
        JSONObject games = run.optJSONObject("games");
        if (games != null && games.optInt("gained") > 0) {
            part(parent, "Clan Games");
            line(parent, "Points", String.format(Locale.US, "+%,d, %,d in all", games.optInt("gained"), games.optInt("score")));
        }
        // "lines": how the runs before version 0.11 said all of it.
        for (String name : new String[]{"other", "lines"}) {
            JSONArray lines = run.optJSONArray(name);
            for (int n = 0; lines != null && n < lines.length(); n++) {
                if (!lines.optString(n).contains("Ran for"))
                    Ui.line(parent, Ui.text(parent.getContext(), lines.optString(n), 14, Ui.SOFT), 6);
            }
        }
    }

    /** A Home village battle, which opens its pictures while they're kept. */
    private static void battle(LinearLayout parent, JSONObject battle) {
        LinearLayout row = line(parent, battle.optString("mode") + " attack", score(battle));
        long start = battle.optLong("start");
        if (!(parent.getContext() instanceof Activity from) || !BattleActivity.kept(from, start)) return;
        ImageView arrow = Ui.image(from, R.drawable.ic_open, Ui.MUTED);
        arrow.setRotation(-90);
        Ui.cell(row, arrow, 22, 22, 6);
        row.setMinimumHeight(Ui.dp(from, 44));
        row.setBackground(Ui.pressable(from, Ui.PANEL));
        row.setOnClickListener(v -> BattleActivity.open(from, start));
    }

    static String score(JSONObject battle) {
        String stars = battle.isNull("stars") ? "" : battle.optInt("stars") + (battle.optInt("stars") == 1 ? " star" : " stars");
        String damage = battle.isNull("damage") ? "" : battle.optInt("damage") + "%";
        if (stars.isEmpty() && damage.isEmpty()) return "result not read";
        return stars + (stars.isEmpty() || damage.isEmpty() ? "" : ", ") + damage;
    }

    private static void part(LinearLayout parent, String title) {
        Ui.line(parent, Ui.title(parent.getContext(), title, 14), 16);
    }

    private static LinearLayout line(LinearLayout parent, String name, String value) {
        Context context = parent.getContext();
        LinearLayout row = Ui.row(context);
        row.addView(Ui.text(context, name, 14, Ui.SOFT), new LinearLayout.LayoutParams(0, -2, 1));
        TextView figure = Ui.text(context, value, 14, Ui.TEXT);
        figure.setPadding(Ui.dp(context, 12), 0, 0, 0);
        row.addView(figure);
        Ui.line(parent, row, 6);
        return row;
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

    static String brief(long amount) {
        if (Math.abs(amount) >= 1_000_000) return String.format(Locale.US, "%.1fM", amount / 1e6).replace(".0M", "M");
        if (Math.abs(amount) >= 1_000) return amount / 1_000 + "K";
        return String.valueOf(amount);
    }
}
