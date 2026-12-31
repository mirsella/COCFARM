package org.cocfarm.marble;

import android.app.Activity;
import android.content.res.ColorStateList;
import android.view.Gravity;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;

/** What the last runs say of the account played last: its upgrades and its loot. */
final class Dashboard {
    private static final int RECENT = 30;
    private static final long OLD = 24 * 3_600_000L;
    private final Activity context;
    private final List<JSONObject> recent = new ArrayList<>();
    private JSONObject latest;

    Dashboard(Activity context) {
        this.context = context;
    }

    void read(File[] files) {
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
    }

    static List<JSONObject> items(JSONObject obj, String key) {
        List<JSONObject> items = new ArrayList<>();
        JSONArray a = obj.optJSONArray(key);
        for (int i = 0; a != null && i < a.length(); i++) {
            if (a.optJSONObject(i) != null) items.add(a.optJSONObject(i));
        }
        return items;
    }

    private void note(LinearLayout parent, String text, int margin) {
        Ui.line(parent, Ui.text(context, text, 14, Ui.MUTED), margin);
    }

    private TextView pair(LinearLayout parent, String label, String value, int size, int margin) {
        LinearLayout row = Ui.row(context);
        TextView name = Ui.text(context, label, 16, Ui.TEXT);
        row.addView(name, new LinearLayout.LayoutParams(0, -2, 1));
        row.addView(Ui.title(context, value, size));
        Ui.line(parent, row, margin);
        return name;
    }

    // Loot.

    void loot(LinearLayout parent) {
        parent.removeAllViews();
        if (latest == null) {
            note(parent, "Your loot shows here after the first run.", 16);
            return;
        }
        village(parent, "Home village", 12);
        village(parent, "Builder Base", 40);
        note(parent, recent.size() == 1 ? "From the last run" : "From the last " + recent.size() + " runs", 28);
    }

    private void village(LinearLayout parent, String title, int margin) {
        long gold = 0, elixir = 0, dark = 0;
        int count = 0, scored = 0, measured = 0, stars = 0, damage = 0;
        String player = latest.optString("player");
        for (JSONObject run : recent) {
            for (JSONObject total : items(run, "totals")) {
                if (!title.equals(total.optString("name"))) continue;
                JSONObject accounts = total.optJSONObject("accounts");
                if (accounts != null) total = accounts.optJSONObject(player);
                if (total == null) continue;
                gold += total.optLong("gold");
                elixir += total.optLong("elixir");
                dark += total.optLong("dark");
            }
            for (JSONObject village : items(run, "villages")) {
                if (!title.equals(village.optString("name"))) continue;
                for (JSONObject battle : items(village, "results")) {
                    // Earlier versions stored only the run-level identity.
                    if (battle.has("player") && !player.equals(battle.optString("player"))) continue;
                    count++;
                    if (!battle.isNull("damage")) {
                        damage += battle.optInt("damage");
                        measured++;
                    }
                    if (!battle.isNull("stars")) {
                        stars += battle.optInt("stars");
                        scored++;
                    }
                }
            }
        }
        if (gold == 0 && elixir == 0 && dark == 0 && count == 0) return;
        Ui.line(parent, Ui.heading(context, title, 24), margin);
        earned(parent, "Gold", gold, R.drawable.ic_coin, Ui.GOLD);
        earned(parent, "Elixir", elixir, R.drawable.ic_drop, Ui.ELIXIR);
        if (dark != 0) earned(parent, "Dark elixir", dark, R.drawable.ic_drop, Ui.DARK);
        if (count == 0) return;
        pair(parent, "Battles", String.valueOf(count), 16, 24);
        if (scored > 0) pair(parent, "Average stars", String.format(Locale.US, "%.1f", (double) stars / scored), 16, 10);
        if (measured > 0) pair(parent, "Average damage", Math.round((double) damage / measured) + "%", 16, 10);
    }

    private void earned(LinearLayout parent, String label, long amount, int icon, int color) {
        TextView name = pair(parent, label, String.format(Locale.US, "%,d", amount), 22, 12);
        name.setCompoundDrawablesRelativeWithIntrinsicBounds(icon, 0, 0, 0);
        name.setCompoundDrawableTintList(ColorStateList.valueOf(color));
        name.setCompoundDrawablePadding(Ui.dp(context, 10));
    }

    // Upgrades.

    /** Somebody who upgrades: what they're on, and what the plan gives them next. */
    private static final class Worker {
        final JSONObject job;
        final long ends;
        JSONObject next;

        /** {@code next}: planned for somebody free since the run, or null for one at work on {@code job}. */
        Worker(JSONObject job, JSONObject next) {
            this.job = job;
            this.next = next;
            ends = UpgradeAlarm.ends(job);
        }

        boolean free() {
            return ends <= System.currentTimeMillis();
        }
    }

    private List<Worker> workers() {
        List<Worker> workers = new ArrayList<>();
        for (JSONObject job : UpgradeAlarm.jobs(latest)) workers.add(new Worker(job, null));
        // The plan goes on: what somebody does after their next upgrade is told by when that one ends.
        List<Worker> later = new ArrayList<>(workers);
        for (JSONObject next : items(latest, "plan")) {
            if (!next.has("cost")) continue;
            Worker taker = null;
            for (Worker worker : later) {
                if (taker == null && worker.ends == UpgradeAlarm.ends(next)
                        && UpgradeAlarm.worker(worker.job).equals(UpgradeAlarm.worker(next))) taker = worker;
            }
            if (taker == null) workers.add(new Worker(next, next));
            else if (workers.contains(taker)) taker.next = next;
            later.remove(taker);
            if (next.has("finish")) later.add(new Worker(after(next), null));
        }
        workers.sort(Comparator.comparingLong(worker -> worker.ends));
        return workers;
    }

    /** {@code next} as a job under way, ending when it's planned to. */
    private static JSONObject after(JSONObject next) {
        try {
            return new JSONObject(next.toString()).put("at", next.optLong("finish"));
        } catch (org.json.JSONException e) {
            throw new IllegalStateException(e); // (it's one already)
        }
    }

    void upgrades(LinearLayout parent) {
        parent.removeAllViews();
        List<Worker> home = new ArrayList<>();
        List<Worker> away = new ArrayList<>();
        if (latest != null) for (Worker worker : workers()) (UpgradeAlarm.home(worker.job) ? home : away).add(worker);
        if (home.isEmpty() && away.isEmpty()) {
            note(parent, "Your builders show here after the first run.", 16);
            return;
        }
        if (!home.isEmpty()) rows(parent, home, true);
        if (!away.isEmpty()) {
            Ui.line(parent, Ui.heading(context, "Builder Base", 20), home.isEmpty() ? 12 : 28);
            rows(parent, away, false);
        }
        long read = latest.optLong("observed") * 1000;
        if (read > 0 && System.currentTimeMillis() - read > OLD)
            note(parent, "Read " + UpgradeAlarm.when(context, read), 20);
    }

    /** A row each, filled by how far its upgrade has come. */
    private void rows(LinearLayout parent, List<Worker> workers, boolean home) {
        long now = System.currentTimeMillis();
        int margin = 12;
        for (Worker worker : workers) {
            boolean free = worker.free();
            boolean act = free && home; // what the bot can start is lit
            int strong = act ? Ui.BACK : Ui.TEXT;
            String job = worker.job.optString("name").replace(" research →", " →") // its icon says so
                    .replace("→ ", "→\u00a0"); // a level never stands on a line of its own
            LinearLayout words = Ui.stack(context);
            LinearLayout top = Ui.row(context);
            top.setBaselineAligned(true);
            top.setGravity(Gravity.NO_GRAVITY);
            TextView name = Ui.title(context, free ? UpgradeAlarm.capital(UpgradeAlarm.worker(worker.job)) : job, 16);
            name.setTextColor(strong);
            top.addView(name, new LinearLayout.LayoutParams(0, -2, 1));
            TextView time = Ui.title(context, free ? "Free" : span(worker.ends - now), 16);
            time.setTextColor(free && !home ? Ui.GOLD : strong);
            time.setPadding(Ui.dp(context, 12), 0, 0, 0);
            top.addView(time);
            Ui.line(words, top, 0);
            if (worker.next != null) Ui.line(words, Ui.text(context, "Next: " + UpgradeAlarm.cost(worker.next), 14,
                    act ? Ui.BACK : worker.next.optLong("missing") > 0 ? Ui.WARN : Ui.SOFT), 2);
            LinearLayout row = Ui.row(context);
            row.setMinimumHeight(Ui.dp(context, 52));
            row.setPadding(Ui.dp(context, 14), Ui.dp(context, 10), Ui.dp(context, 14), Ui.dp(context, 10));
            row.setBackground(Ui.band(context, act ? Ui.GOLD : Ui.PANEL, Ui.PICKED,
                    act ? 0 : free ? 1 : come(worker, now)));
            int icon = switch (worker.job.optString("slot")) {
                case "lab" -> R.drawable.ic_lab;
                case "pets" -> R.drawable.ic_pet;
                default -> R.drawable.ic_builder;
            };
            Ui.cell(row, Ui.image(context, icon, strong), 20, 20, 0);
            Ui.cell(row, words, 0, 0, 14);
            words.getLayoutParams().height = -2;
            Ui.line(parent, row, margin);
            margin = 6;
        }
    }

    /** The share of its upgrade that's done, 0 where the last run couldn't tell how long that takes in all. */
    private static float come(Worker worker, long now) {
        long full = worker.job.optLong("full") * 1000;
        return full <= 0 ? 0 : Math.max(0, 1 - (float) (worker.ends - now) / full);
    }

    private static String span(long time) {
        long minutes = Math.max(1, (time + 59_999) / 60_000);
        if (minutes < 60) return minutes + " min";
        if (minutes < 24 * 60) return minutes / 60 + " h " + minutes % 60 + " min";
        return minutes / (24 * 60) + " d " + minutes / 60 % 24 + " h";
    }
}
