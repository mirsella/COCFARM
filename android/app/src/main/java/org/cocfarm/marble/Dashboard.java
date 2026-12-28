package org.cocfarm.marble;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Typeface;
import android.text.format.DateFormat;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/** Local account view. Legacy run summaries stay in History without guessed individual scores. */
final class Dashboard {
    private static final int AQUA = 0xff80d6d0;
    private static final int RECENT = 30;
    private final Activity context;
    private final Runnable refresh;
    final LinearLayout tabs;
    ScrollView scroll;
    int page;
    private final List<JSONObject> recent = new ArrayList<>();
    private JSONObject latest;

    Dashboard(Activity context, Runnable refresh) {
        this.context = context;
        this.refresh = refresh;
        tabs = Ui.row(context);
        for (String label : new String[] {"Overview", "Plan", "History"}) {
            int position = tabs.getChildCount();
            Button tab = Ui.button(context, label, false, v -> {
                page = position;
                refresh.run();
                scroll.scrollTo(0, 0);
            });
            Ui.cell(tabs, tab, 0, 48, 0);
        }
    }

    boolean show(LinearLayout parent, File[] files) {
        for (int i = 0; i < tabs.getChildCount(); i++) {
            Button tab = (Button) tabs.getChildAt(i);
            tab.setBackgroundColor(i == page ? Ui.PANEL : Ui.BACK);
            tab.setTextColor(i == page ? Ui.LIME : Ui.MUTED);
            tab.setSelected(i == page);
        }
        if (page == 2) return true;
        recent.clear();
        latest = null;
        for (int n = 0; n < Math.min(files.length, RECENT); n++) {
            JSONObject run = Runs.read(files[n]);
            if (run == null) continue;
            JSONObject state = run.optJSONObject("progress");
            if (state == null || state.optString("player").isEmpty()) continue;
            if (latest == null) latest = state;
            String player = latest.optString("player");
            boolean include = player.equals(state.optString("player"));
            for (JSONObject total : items(run, "totals")) {
                JSONObject accounts = total.optJSONObject("accounts");
                if (accounts != null && accounts.has(player)) include = true;
            }
            if (include) recent.add(run);
        }
        if (latest == null) {
            Ui.line(parent, Ui.title(context, page == 0 ? "Home & Builder Base" : "Upcoming upgrades", 21), 22);
            note(parent, page == 0
                    ? "After the first village export, compare stars, damage and loot per minute here."
                    : "A village export supplies job times. A Build list visit adds prices and available workers.");
            if (files.length > 0) note(parent, "Earlier runs are still in History.");
        } else if (page == 0) {
            note(parent, "Latest account  ·  " + recent.size() + (recent.size() == 1 ? " recent run" : " recent runs"));
            village(parent, false);
            village(parent, true);
            if (!latest.isNull("pointsMinute"))
                note(parent, "Clan Games  ·  " + latest.optDouble("pointsMinute") + " points/min of active play");
            note(parent, "Totals include collections and conversions, before upgrades and search fees. "
                    + "Loot per minute counts gold and elixir from measured battles, including search time. "
                    + "Interrupted and unread balances are excluded.");
            learning(parent);
        } else plan(parent);
        return false;
    }

    private void note(LinearLayout parent, String text) {
        Ui.line(parent, Ui.text(context, text, 14, Ui.MUTED), 8);
    }

    private void pair(LinearLayout parent, String label, String value, int color) {
        LinearLayout row = Ui.row(context);
        row.addView(Ui.text(context, label, 15, Ui.TEXT), new LinearLayout.LayoutParams(0, -2, 1));
        TextView number = Ui.title(context, value, 15);
        number.setTextColor(color);
        number.setGravity(Gravity.END);
        number.setPadding(Ui.dp(context, 8), 0, 0, 0);
        row.addView(number);
        Ui.line(parent, row, 9);
    }

    private static List<JSONObject> items(JSONObject obj, String key) {
        List<JSONObject> items = new ArrayList<>();
        JSONArray a = obj.optJSONArray(key);
        for (int i = 0; a != null && i < a.length(); i++) {
            if (a.optJSONObject(i) != null) items.add(a.optJSONObject(i));
        }
        return items;
    }

    private static String mean(double sum, int n) {
        return n > 0 ? String.format(Locale.US, "%.2f", sum / n) : "—";
    }

    private static String number(long value) {
        return String.format(Locale.US, "%,d", value);
    }

    private static String strategy(JSONObject result) {
        JSONArray stages = result.optJSONArray("strategy");
        if (stages == null) {
            String how = result.optString("strategy", result.optString("kind", "Home"));
            if (result.optBoolean("unconfirmed")) return "Unconfirmed opening";
            return result.optInt("event") > 0 ? how + " + event" : how;
        }
        if (stages.length() == 0) return "Unrecorded entry";
        JSONObject first = stages.optJSONObject(0);
        if (first == null || first.optBoolean("fallback")) return "Fallback entry";
        return first.isNull("flank") ? "Single entry" : "Split entry";
    }

    private void village(LinearLayout parent, boolean builder) {
        String title = builder ? "Builder Base" : "Home village";
        int accent = builder ? AQUA : Ui.LIME;
        int count = 0, scored = 0, measured = 0, stars = 0, damage = 0, second = 0, timed = 0;
        long loot = 0, gold = 0, elixir = 0, dark = 0;
        int totals = 0, excluded = 0;
        double seconds = 0;
        Map<String, int[]> groups = new LinkedHashMap<>();
        for (JSONObject run : recent) {
            for (JSONObject total : items(run, "totals")) {
                if (!title.equals(total.optString("name"))) continue;
                JSONObject accounts = total.optJSONObject("accounts");
                if (accounts != null) {
                    total = accounts.optJSONObject(latest.optString("player"));
                    if (total == null) continue;
                }
                totals++;
                gold += total.optLong("gold");
                elixir += total.optLong("elixir");
                dark += total.optLong("dark");
                excluded += total.optInt("excluded");
            }
            for (JSONObject village : items(run, "villages")) {
                if (!title.equals(village.optString("name"))) continue;
                for (JSONObject r : items(village, "results")) {
                    // Earlier versions stored only the run-level identity.
                    if (r.has("player") && !latest.optString("player").equals(r.optString("player"))) continue;
                    count++;
                    if (r.optInt("stages") == 2) second++;
                    JSONArray gain = r.optJSONArray("credited");
                    double time = r.optDouble("seconds", 0) + r.optDouble("search", 0);
                    if (gain != null && time > 0) {
                        loot += gain.optLong(0) + gain.optLong(1);
                        seconds += time;
                        timed++;
                    }
                    if (!r.isNull("damage")) {
                        damage += r.optInt("damage");
                        measured++;
                    }
                    if (r.isNull("stars")) continue;
                    scored++;
                    stars += r.optInt("stars");
                    int[] group = groups.computeIfAbsent(strategy(r), name -> new int[2]);
                    group[0]++;
                    group[1] += r.optInt("stars");
                }
            }
        }
        Ui.line(parent, Ui.title(context, title, 21), 20);
        String field = builder ? "builderLevels" : "homeLevels";
        int levels = latest.optInt(field);
        if (levels > 0) {
            int previous = levels;
            for (JSONObject run : recent) {
                JSONObject state = run.optJSONObject("progress");
                if (latest.optString("player").equals(state.optString("player")) && state.optInt(field) > 0)
                    previous = state.optInt(field);
            }
            int change = levels - previous;
            note(parent, (builder ? "Builder Hall " + latest.optInt("builderHall") : "Town Hall " + latest.optInt("hall"))
                    + "  ·  " + number(levels) + (builder ? " tracked levels" : " building levels")
                    + (change == 0 ? "" : " (" + (change > 0 ? "+" : "") + change + ")"));
        }
        if (totals > 0) {
            String label = "Total across " + totals + (totals == 1 ? " run" : " runs");
            if (excluded > 0) label += "  ·  " + excluded + " unverified changes excluded";
            note(parent, label);
            Ui.line(parent, Ui.text(context, Runs.amounts(gold, elixir, dark, builder), 15, Ui.TEXT), 2);
        }
        if (count == 0) {
            note(parent, "No individual battles recorded yet.");
            return;
        }
        note(parent, count + (count == 1 ? " battle" : " battles") + (builder ? "  ·  " + second + " reached stage 2" : ""));
        LinearLayout stats = Ui.row(context);
        metric(stats, "Avg. stars", mean(stars, scored), accent);
        metric(stats, "Damage", measured == 0 ? "—" : Math.round((double) damage / measured) + "%", accent);
        metric(stats, "Loot/min", timed == 0 ? "—" : number(Math.round(loot * 60 / seconds)), accent);
        Ui.line(parent, stats, 10);
        for (var entry : groups.entrySet()) {
            int[] g = entry.getValue();
            pair(parent, entry.getKey() + "  ×" + g[0], mean(g[1], g[0]) + " stars", accent);
        }
        if (scored < count || measured < count || timed < count)
            note(parent, "Readings: stars " + scored + "/" + count + ", damage " + measured + "/" + count
                    + ", loot " + timed + "/" + count + ".");
    }

    private void metric(LinearLayout row, String label, String value, int color) {
        LinearLayout column = Ui.stack(context);
        TextView figure = Ui.title(context, value, 22);
        figure.setTextColor(color);
        figure.setTypeface(Typeface.DEFAULT_BOLD);
        Ui.line(column, figure, 0);
        Ui.line(column, Ui.text(context, label, 13, Ui.MUTED), 1);
        row.addView(column, new LinearLayout.LayoutParams(0, -2, 1));
    }

    private void plan(LinearLayout parent) {
        Ui.line(parent, Ui.title(context, "Upgrade schedule", 21), 20);
        if (latest.optLong("observed") > 0)
            note(parent, "Village export  ·  " + DateFormat.format("MMM d, HH:mm", latest.optLong("observed") * 1000));
        String day = "";
        for (JSONObject item : items(latest, "plan")) {
            long at = item.optLong("at") * 1000;
            String date = DateFormat.format("EEE, MMM d", at).toString();
            boolean home = item.optString("place").equals("home");
            boolean proposed = item.has("cost");
            if (!day.equals(date)) {
                day = date;
                Ui.line(parent, Ui.title(context, day, 17), 18);
            }
            long missing = item.optLong("missing");
            String time = DateFormat.format("HH:mm", at).toString();
            if (!proposed) {
                pair(parent, item.optString("name"), time, home ? Ui.LIME : AQUA);
                note(parent, (home ? "Home" : "Builder Base") + (item.optBoolean("paid")
                        ? "  ·  Started this run, estimated finish" : "  ·  Finish from village export"));
                continue;
            }
            String resource = item.optString("resource").replace("dark", "dark elixir");
            String cost = number(item.optLong("cost")) + " " + resource;
            String slot = item.optString("slot");
            String worker = slot.equals("lab") ? "Lab" : slot.equals("pets") ? "Pet House" : "Builder";
            if (missing > 0) {
                pair(parent, item.optString("name"), "Short " + number(missing), Ui.WARN);
                note(parent, cost + "  ·  " + worker + " free at " + time);
            } else {
                pair(parent, item.optString("name"), "Start " + time, Ui.LIME);
                note(parent, worker + "  ·  " + cost + (item.has("finish")
                        ? "  ·  Finish " + DateFormat.format("MMM d, HH:mm", item.optLong("finish") * 1000)
                        : "  ·  Duration unknown"));
            }
        }
        if (day.isEmpty()) note(parent, "No confirmed upgrade times or prices in this run.");
        note(parent, "Starts are projections using the last observed balance. Boosts can change finish times. "
                + "No future earnings are assumed.");
    }

    private void learning(LinearLayout parent) {
        String player = latest.optString("player");
        if (!player.matches("[a-f0-9]{20}")) return;
        Ui.line(parent, Ui.title(context, "Strategy learning", 18), 22);
        note(parent, latest.has("samples") ? latest.optInt("samples") + " eligible battles at the last run."
                : "No active trials at the last run.");
        Button reset = Ui.button(context, "Reset learning for this account", false, v ->
                new AlertDialog.Builder(context).setTitle("Reset strategy learning?")
                        .setMessage("Return to the standard formations and target selection. Keep your run history and settings.")
                        .setNegativeButton("Cancel", null)
                        .setPositiveButton("Reset", (dialog, which) -> reset(player)).show());
        Ui.enable(reset, !RemoteService.playing);
        reset.setMinHeight(Ui.dp(context, 48));
        Ui.line(parent, reset, 10);
    }

    private void reset(String player) {
        if (RemoteService.playing) return;
        Path dir = new File(context.getFilesDir(), "cocfarm/learning/" + player).toPath();
        try {
            Files.createDirectories(dir);
            Path tmp = dir.resolve("generation.tmp");
            Files.write(tmp, Long.toString(System.currentTimeMillis()).getBytes(java.nio.charset.StandardCharsets.UTF_8));
            Files.move(tmp, dir.resolve("generation"), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            Toast.makeText(context, "Standard strategies will apply next run.", Toast.LENGTH_LONG).show();
        } catch (IOException e) {
            Toast.makeText(context, "Learning could not be reset.", Toast.LENGTH_LONG).show();
        }
    }

    void details(LinearLayout parent, JSONObject run) {
        JSONObject p = run.optJSONObject("progress");
        if (p == null) return;
        List<JSONObject> transfers = items(p, "transfers");
        if (!transfers.isEmpty()) Ui.line(parent, Ui.title(context, "Collections and conversions", 15), 12);
        for (JSONObject item : transfers) {
            JSONArray gain = item.optJSONArray("credited");
            String source = item.optString("source");
            boolean builder = item.optBoolean("builder") || "Elixir cart".equals(source) || "Builder collectors".equals(source);
            note(parent, source + "  ·  " + (gain == null ? "Change unverified"
                    : Runs.amounts(gain.optLong(0), gain.optLong(1), gain.optLong(2), builder)));
        }
        for (JSONObject v : items(run, "villages")) {
            for (JSONObject r : items(v, "results")) {
                String score = (r.isNull("stars") ? "?" : r.optString("stars")) + "★  "
                        + (r.isNull("damage") ? "?" : r.optString("damage")) + "%";
                String label = r.isNull("strategy") ? v.optString("name") : strategy(r);
                pair(parent, label, score, Ui.TEXT);
                note(parent, (r.isNull("seconds") ? "Duration unknown" : Math.round(r.optDouble("seconds")) + "s fighting")
                        + (r.has("search") ? "  ·  " + Math.round(r.optDouble("search")) + "s searching" : "")
                        + (r.isNull("credited") ? "  ·  Loot excluded" : ""));
                int n = 0;
                for (JSONObject s : items(r, "strategy")) {
                    note(parent, "Stage " + (++n) + "  ·  " + s.optString("entry") + (s.optBoolean("fallback") ? " fallback" : "")
                            + (s.isNull("flank") ? "" : " + flank") + (s.isNull("hero") ? "" : "  ·  " + s.optString("hero"))
                            + (s.has("survivors") ? "  ·  " + s.optInt("survivors") + " survived" : "")
                            + (s.isNull("seconds") ? "" : "  ·  " + Math.round(s.optDouble("seconds")) + "s")
                            + (s.isNull("stars") ? "" : "  ·  " + s.optInt("stars") + "★")
                            + (s.isNull("damage") ? "" : "  " + s.optInt("damage") + "%"));
                }
            }
        }
    }
}
