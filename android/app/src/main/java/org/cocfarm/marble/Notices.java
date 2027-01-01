package org.cocfarm.marble;

import android.app.NotificationChannel;
import android.app.NotificationChannelGroup;
import android.app.NotificationManager;
import android.content.Context;

/** The app's notifications: each kind has a switch of its own in Android's settings. */
final class Notices {
    static final String PLAYING = "cocfarm_remote";
    static final String RUNS = "cocfarm_run_alerts";
    static final String BONUS = "cocfarm_bonus";
    static final String CLOCK = "cocfarm_clock";
    private static final String BEFORE = "cocfarm_upgrades"; // one for every worker, up to 0.28

    private Notices() {}

    static void setUp(Context context) {
        NotificationManager all = context.getSystemService(NotificationManager.class);
        all.deleteNotificationChannel(BEFORE);
        all.createNotificationChannelGroup(new NotificationChannelGroup("home", "Home village"));
        all.createNotificationChannelGroup(new NotificationChannelGroup("builder", "Builder Base"));
        all.createNotificationChannelGroup(new NotificationChannelGroup("farm", "Farming"));
        add(all, "home", worker("home", "builders"), "Builder free", true);
        add(all, "home", worker("home", "lab"), "Laboratory free", true);
        add(all, "home", worker("home", "pets"), "Pet House free", true);
        add(all, "builder", worker("builder", "builders"), "Builder free", true);
        add(all, "builder", worker("builder", "lab"), "Star Laboratory free", true);
        add(all, "builder", CLOCK, "Clock Tower boost", true);
        add(all, "farm", BONUS, "Star Bonuses available", true);
        add(all, "farm", RUNS, "Run alerts", true);
        add(all, "farm", PLAYING, "Playing", false);
    }

    private static void add(NotificationManager all, String group, String id, String name, boolean heard) {
        NotificationChannel channel = new NotificationChannel(id, name,
                heard ? NotificationManager.IMPORTANCE_DEFAULT : NotificationManager.IMPORTANCE_LOW);
        channel.setGroup(group);
        all.createNotificationChannel(channel);
    }

    /** The channel for a kind of worker, by an upgrade's place and slot. */
    static String worker(String place, String slot) {
        return "cocfarm_" + place + "_" + slot;
    }
}
