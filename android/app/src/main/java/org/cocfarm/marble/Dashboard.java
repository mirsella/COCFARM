package org.cocfarm.marble;

import android.app.Activity;
import android.content.res.ColorStateList;
import android.text.format.DateUtils;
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

/** What the last runs say of the account played last: what's next and its loot. */
final class Dashboard {
    private static final int RECENT = 30;
    private static final long HOUR = 3_600_000L;
    private static final long OLD = 24 * HOUR;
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
                if (taker == null && !worker.job.optString("name").isEmpty() // (that one has nothing planned)
                        && worker.ends == UpgradeAlarm.ends(next)
                        && UpgradeAlarm.worker(worker.job).equals(UpgradeAlarm.worker(next))) taker = worker;
            }
            if (taker == null) workers.add(new Worker(next, next));
            else if (workers.contains(taker)) taker.next = next;
            later.remove(taker);
            if (next.has("finish")) later.add(new Worker(after(next), null));
        }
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

    /** Something to come back for: {@code name} until then, {@code then} once it's there. */
    private record Due(String name, String then, String ready, String where, int icon, long at, long full,
                       JSONObject next) {
        boolean now() {
            return at <= System.currentTimeMillis();
        }

        /** Whether it's there but for the loot. */
        boolean poor() {
            return now() && next != null && next.optLong("missing") > 0;
        }

        /** The share of the wait that's over, 0 where the last run couldn't tell how long it is in all. */
        float come() {
            return full <= 0 ? 0 : Math.max(0, 1 - (float) (at - System.currentTimeMillis()) / full);
        }
    }

    /** Everything to come back for in both villages, what's there already first. */
    private List<Due> backlog() {
        List<Due> all = new ArrayList<>();
        for (Worker worker : workers()) {
            String slot = worker.job.optString("slot");
            all.add(new Due(worker.job.optString("name").replace(" research →", " →") // its icon says so
                    .replace("→ ", "→\u00a0"), // a level never stands on a line of its own
                    UpgradeAlarm.capital(UpgradeAlarm.worker(worker.job)), "Free",
                    UpgradeAlarm.home(worker.job) ? null : "Builder Base",
                    slot.equals("lab") ? R.drawable.ic_lab : slot.equals("pets") ? R.drawable.ic_pet : R.drawable.ic_builder,
                    worker.ends, worker.job.optLong("full") * 1000, worker.next));
        }
        wait(all, "Clock Tower boost", R.drawable.ic_clock, latest.optLong("clock"), 22);
        JSONObject bonus = latest.optJSONObject("bonus");
        if (bonus != null) {
            wait(all, "Home Star Bonus", R.drawable.ic_star, bonus.optLong("home"), 24);
            wait(all, "Builder Base Star Bonus", R.drawable.ic_star, bonus.optLong("builder"), 22);
        }
        all.sort(Comparator.comparing(Due::now).reversed().thenComparing(Due::poor).thenComparingLong(Due::at));
        return all;
    }

    /** What the game gives again every so many {@code hours}, next at {@code at} (0: not known). */
    private static void wait(List<Due> all, String name, int icon, long at, int hours) {
        if (at > 0) all.add(new Due(name, name, "Ready", null, icon, at * 1000, hours * HOUR, null));
    }

    void upgrades(LinearLayout parent) {
        parent.removeAllViews();
        List<Due> all = latest == null ? List.of() : backlog();
        if (all.isEmpty()) {
            note(parent, "What to do next shows here after the first run.", 16);
            return;
        }
        String day = null;
        for (Due due : all) {
            String its = due.now() ? "Now" : DateUtils.isToday(due.at) ? "Today"
                    : DateUtils.isToday(due.at - DateUtils.DAY_IN_MILLIS) ? "Tomorrow" : "Later";
            if (!its.equals(day)) Ui.line(parent, Ui.heading(context, its, 20), day == null ? 12 : 24);
            row(parent, due, its.equals(day) ? 6 : 10);
            day = its;
        }
        long read = latest.optLong("observed") * 1000;
        if (read > 0 && System.currentTimeMillis() - read > OLD)
            note(parent, "Read " + UpgradeAlarm.when(context, read), 20);
    }

    /** Filled by how much of the wait is over, and lit once there's something to do. */
    private void row(LinearLayout parent, Due due, int margin) {
        boolean now = due.now();
        int strong = now ? Ui.BACK : Ui.TEXT;
        LinearLayout words = Ui.stack(context);
        LinearLayout top = Ui.row(context);
        top.setBaselineAligned(true);
        top.setGravity(Gravity.NO_GRAVITY);
        TextView name = Ui.title(context, now ? due.then : due.name, 16);
        name.setTextColor(strong);
        top.addView(name, new LinearLayout.LayoutParams(0, -2, 1));
        TextView time = Ui.title(context, now ? due.ready : span(due.at - System.currentTimeMillis()), 16);
        time.setTextColor(strong);
        time.setPadding(Ui.dp(context, 12), 0, 0, 0);
        top.addView(time);
        Ui.line(words, top, 0);
        if (due.where != null && !now) Ui.line(words, Ui.text(context, due.where, 14, Ui.MUTED), 2); // (a free one's name says it)
        if (due.next != null) Ui.line(words, Ui.text(context, "Next: " + UpgradeAlarm.cost(due.next), 14,
                now ? Ui.BACK : due.next.optLong("missing") > 0 ? Ui.WARN : Ui.SOFT), 2);
        LinearLayout row = Ui.row(context);
        row.setMinimumHeight(Ui.dp(context, 52));
        row.setPadding(Ui.dp(context, 14), Ui.dp(context, 10), Ui.dp(context, 14), Ui.dp(context, 10));
        row.setBackground(Ui.band(context, now ? Ui.GOLD : Ui.PANEL, Ui.PICKED, now ? 0 : due.come()));
        Ui.cell(row, Ui.image(context, due.icon, strong), 20, 20, 0);
        Ui.cell(row, words, 0, 0, 14);
        words.getLayoutParams().height = -2;
        Ui.line(parent, row, margin);
    }

    private static String span(long time) {
        long minutes = Math.max(1, (time + 59_999) / 60_000);
        if (minutes < 60) return minutes + " min";
        if (minutes < 24 * 60) return minutes / 60 + " h " + minutes % 60 + " min";
        return minutes / (24 * 60) + " d " + minutes / 60 % 24 + " h";
    }
}
