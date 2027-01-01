package org.cocfarm.marble;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.service.notification.StatusBarNotification;
import android.text.format.DateFormat;
import android.text.format.DateUtils;

import java.io.File;
import java.util.ArrayList;
import java.util.Date;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

import org.json.JSONObject;

/**
 * Says when an upgrade has ended and its builder, laboratory or Pet House is free, when the Clock Tower's free
 * boost is there, and when both villages have a Star Bonus to earn, by the times the last run read. Nothing
 * runs meanwhile: Android wakes the app for the next one.
 */
public final class UpgradeAlarm extends BroadcastReceiver {
    /** Told apart by their channel, as their tag. */
    private static final int NOTIFICATION = 45;
    /** Runs looked through for the last one that read the village. */
    private static final int RECENT = 30;
    /** After the timer's end, so that upgrades ending together are told together. */
    private static final long AFTER = 30_000;
    private static final String TOLD = "upgradesTold";
    private static final String[] COUNTS = {"no", "one", "two", "three", "four", "five", "six"};

    @Override public void onReceive(Context context, Intent intent) {
        check(context);
    }

    /** Tells what has come up since the last run, once, and sets the alarm for what comes next. */
    static synchronized void check(Context context) {
        Notices.setUp(context);
        long now = System.currentTimeMillis();
        long since = 0;
        Map<String, Long> ready = Map.of();
        List<JSONObject> jobs = new ArrayList<>();
        List<JSONObject> plan = new ArrayList<>();
        File[] files = Runs.newestFirst(context);
        for (int n = 0; n < Math.min(files.length, RECENT); n++) {
            JSONObject run = Runs.read(files[n]);
            JSONObject progress = run == null ? null : run.optJSONObject("progress");
            if (progress == null || progress.optLong("observed") == 0) continue;
            since = run.optLong("end");
            jobs = jobs(progress);
            plan = Dashboard.items(progress, "plan");
            ready = Map.of(Notices.CLOCK, progress.optLong("clock") * 1000, Notices.BONUS, bonus(progress));
            break;
        }
        SharedPreferences prefs = context.getSharedPreferences("remote", Context.MODE_PRIVATE);
        long told = prefs.getLong(TOLD, 0);
        List<JSONObject> done = new ArrayList<>();
        Set<String> news = new LinkedHashSet<>();
        long next = Long.MAX_VALUE;
        for (Map.Entry<String, Long> thing : ready.entrySet()) {
            long tell = thing.getValue() + AFTER;
            if (tell > now) next = Math.min(next, thing.getValue());
            else if (thing.getValue() > 0 && tell > told) news.add(thing.getKey());
        }
        for (JSONObject job : jobs) { // the soonest first
            long tell = ends(job) + AFTER;
            if (tell > now) {
                next = Math.min(next, ends(job));
                break;
            }
            if (ends(job) <= since) continue;
            done.add(job);
            if (tell > told) news.add(channel(job));
        }
        AlarmManager alarms = context.getSystemService(AlarmManager.class);
        PendingIntent wake = PendingIntent.getBroadcast(context, 0, new Intent(context, UpgradeAlarm.class),
                PendingIntent.FLAG_IMMUTABLE);
        if (next == Long.MAX_VALUE) alarms.cancel(wake);
        else alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, next + AFTER, wake);
        if (news.isEmpty() || RemoteService.playing) return; // a run going starts the next upgrades itself
        for (String channel : news) {
            if (channel.equals(Notices.BONUS)) {
                tell(context, channel, "Star Bonuses available", "In your Home village and Builder Base",
                        action(context, "Full farm", "start"));
                continue;
            }
            if (channel.equals(Notices.CLOCK)) {
                tell(context, channel, "Clock Tower boost ready", "Free, for your Builder Base upgrades",
                        action(context, "Boost now", "queue"), action(context, "Full farm", "start"));
                continue;
            }
            List<JSONObject> free = new ArrayList<>(done);
            free.removeIf(job -> !channel(job).equals(channel));
            tell(context, channel, free, wanted(free, plan));
        }
        prefs.edit().putLong(TOLD, now).apply();
    }

    /** When both villages have a Star Bonus to earn, 0 while that isn't known of both. */
    private static long bonus(JSONObject progress) {
        JSONObject starts = progress.optJSONObject("bonus");
        if (starts == null || !starts.has("home") || !starts.has("builder")) return 0;
        return Math.max(starts.optLong("home"), starts.optLong("builder")) * 1000;
    }

    /** What the last run planned for the workers that are free now, one upgrade each. */
    private static List<JSONObject> wanted(List<JSONObject> done, List<JSONObject> plan) {
        List<JSONObject> wanted = new ArrayList<>();
        for (JSONObject job : done) {
            for (JSONObject next : plan) {
                if (!next.has("cost") || wanted.contains(next) || ends(next) != ends(job)
                        || !worker(next).equals(worker(job))) continue;
                wanted.add(next);
                break;
            }
        }
        return wanted;
    }

    /** "Pet House, 9M elixir", or "Pet House, 3M elixir short" by what the last run left. */
    static String cost(JSONObject next) {
        long missing = next.optLong("missing");
        return next.optString("name") + ", " + Runs.brief(missing > 0 ? missing : next.optLong("cost")) + " "
                + next.optString("resource").replace("dark", "dark elixir") + (missing > 0 ? " short" : "");
    }

    /** The workers of one kind that are free now, {@code done} with these. */
    private static void tell(Context context, String channel, List<JSONObject> done, List<JSONObject> wanted) {
        List<String> names = new ArrayList<>();
        for (JSONObject job : done) names.add(job.optString("name"));
        String title = capital(the(worker(done.get(0)), done.size())) + (done.size() == 1 ? " is free" : " are free");
        String text = "Finished: " + String.join(", ", names);
        boolean farm = !wanted.isEmpty(); // nothing can start before there's more loot
        List<String> costs = new ArrayList<>();
        for (JSONObject upgrade : wanted) {
            costs.add(cost(upgrade));
            farm &= upgrade.optLong("missing") > 0;
        }
        if (!costs.isEmpty()) text += "\nNext: " + String.join("; ", costs);
        Notification.Action queue = action(context, "Queue upgrades", "queue");
        Notification.Action full = action(context, "Full farm", "start");
        tell(context, channel, title, text, farm ? full : queue, farm ? queue : full);
    }

    private static void tell(Context context, String channel, String title, String text, Notification.Action... actions) {
        Notification.Builder shown = new Notification.Builder(context, channel)
                .setColor(Ui.GOLD).setSmallIcon(R.drawable.ic_status)
                .setContentTitle(title).setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text)).setAutoCancel(true)
                .setContentIntent(PendingIntent.getActivity(context, 0, new Intent(context, MainActivity.class),
                        PendingIntent.FLAG_IMMUTABLE));
        for (Notification.Action action : actions) shown.addAction(action);
        context.getSystemService(NotificationManager.class).notify(channel, NOTIFICATION, shown.build());
    }

    private static Notification.Action action(Context context, String label, String how) {
        Intent launch = new Intent(context, LaunchActivity.class).putExtra(LaunchActivity.HOW, how)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return new Notification.Action.Builder(null, label, PendingIntent.getActivity(context, label.hashCode(), launch,
                PendingIntent.FLAG_IMMUTABLE)).build();
    }

    /** A run has started: what was told is being dealt with, the Star Bonuses only by one that {@code farms}. */
    static void dismiss(Context context, boolean farms) {
        NotificationManager notifications = context.getSystemService(NotificationManager.class);
        for (StatusBarNotification told : notifications.getActiveNotifications()) {
            if (told.getId() == NOTIFICATION && (farms || !Notices.BONUS.equals(told.getTag())))
                notifications.cancel(told.getTag(), NOTIFICATION);
        }
    }

    private static String channel(JSONObject job) {
        return Notices.worker(job.optString("place"), job.optString("slot"));
    }

    /** The upgrades under way, the soonest to end first. The plan's own suggestions aren't. */
    static List<JSONObject> jobs(JSONObject progress) {
        List<JSONObject> jobs = Dashboard.items(progress, "plan");
        jobs.removeIf(job -> job.has("cost"));
        return jobs;
    }

    static long ends(JSONObject job) {
        return job.optLong("at") * 1000;
    }

    static boolean home(JSONObject job) {
        return job.optString("place").equals("home");
    }

    static String worker(JSONObject job) {
        return switch (job.optString("slot")) {
            case "lab" -> home(job) ? "laboratory" : "Star Laboratory";
            case "pets" -> "Pet House";
            default -> home(job) ? "builder" : "Builder Base builder";
        };
    }

    /** "a builder", "two builders", "the laboratory". */
    static String the(String worker, int count) {
        if (!worker.endsWith("builder")) return "the " + worker;
        return count == 1 ? "a " + worker
                : (count < COUNTS.length ? COUNTS[count] : String.valueOf(count)) + " " + worker + "s";
    }

    static String capital(String words) {
        return words.substring(0, 1).toUpperCase(Locale.ROOT) + words.substring(1);
    }

    /** "17:27", or "Thu 17:27" on another day, on the phone's own 12 or 24-hour clock. */
    static String when(Context context, long time) {
        String clock = DateFormat.getTimeFormat(context).format(new Date(time));
        return DateUtils.isToday(time) ? clock : DateFormat.format("EEE", time) + "\u00a0" + clock;
    }
}
