package org.cocfarm.marble;

import android.app.Activity;
import android.content.Context;
import android.os.Bundle;
import android.util.Log;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.text.DateFormat;
import java.util.Arrays;
import java.util.Comparator;
import java.util.Date;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The runs of "Farm everything", newest first, as RemoteService kept them: a file each, named by its start. */
public final class RunsActivity extends Activity {
    private static final int PAGE_SIZE = 20;
    private LinearLayout runs;
    private Button more;
    private File[] files;
    private int shown;

    static File folder(Context context) {
        return new File(context.getFilesDir(), "cocfarm/runs");
    }

    /** What the bot says the run did. */
    static String lines(JSONObject run) {
        JSONArray lines = run.optJSONArray("lines");
        StringBuilder text = new StringBuilder();
        for (int n = 0; lines != null && n < lines.length(); n++) {
            text.append(n == 0 ? "" : "\n").append(lines.optString(n));
        }
        return text.toString();
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout content = Ui.page(this);
        Ui.line(content, Ui.text(this, "History", 34, Ui.TEXT, false), 4);
        runs = Ui.stack(this);
        Ui.line(content, runs, 12);
        more = Ui.button(this, "Load older runs", false, v -> load());
        Ui.line(content, more, 8);
    }

    @Override public void onResume() {
        super.onResume();
        files = folder(this).listFiles((folder, name) -> name.matches("\\d+\\.json"));
        if (files == null) files = new File[0];
        Arrays.sort(files, Comparator.comparingLong(RunsActivity::start).reversed());
        runs.removeAllViews();
        shown = 0;
        load();
        if (files.length == 0) Ui.line(runs, Ui.text(this, "No runs yet.", 15, Ui.MUTED, false), 0);
    }

    private static long start(File file) {
        return Long.parseLong(file.getName().replace(".json", ""));
    }

    private void load() {
        for (int until = Math.min(files.length, shown + PAGE_SIZE); shown < until; shown++) {
            try {
                show(new JSONObject(new String(Files.readAllBytes(files[shown].toPath()), StandardCharsets.UTF_8)));
            } catch (IOException | JSONException e) {
                Log.w("CocfarmRuns", "Couldn't read " + files[shown], e);
            }
        }
        more.setVisibility(shown < files.length ? View.VISIBLE : View.GONE);
    }

    private void show(JSONObject run) {
        DateFormat day = DateFormat.getDateInstance(DateFormat.MEDIUM);
        DateFormat hour = DateFormat.getTimeInstance(DateFormat.SHORT);
        Date start = new Date(run.optLong("start"));
        LinearLayout card = Ui.card(runs, day.format(start) + "  " + hour.format(start) + " – "
                + hour.format(new Date(run.optLong("end"))));
        String ended = run.optString("ended");
        boolean going = ended.isEmpty() && shown == 0 && RemoteService.playing;
        Ui.line(card, Ui.text(this, going ? "Playing now" : ended.isEmpty() ? "Cut short" : ended,
                14, going ? Ui.LIME : Ui.WARN, false), 3);
        Ui.line(card, Ui.text(this, lines(run), 14, Ui.MUTED, false), 3);
    }
}
