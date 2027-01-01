package org.cocfarm.marble;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Bundle;
import android.text.format.DateFormat;
import android.text.format.DateUtils;
import android.view.WindowInsets;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.File;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;

import org.json.JSONArray;
import org.json.JSONObject;

/** One Home village battle, as farmbot/mobile/battles.py kept it: how it went, why, and its pictures. */
public final class BattleActivity extends Activity {
    private static final String START = "start";

    private static File folder(Context context, long start) {
        return new File(context.getFilesDir(), "cocfarm/battles/" + start);
    }

    /** Only the latest battles are kept. */
    static boolean kept(Context context, long start) {
        return new File(folder(context, start), "battle.json").isFile();
    }

    static void open(Activity from, long start) {
        from.startActivity(new Intent(from, BattleActivity.class).putExtra(START, start));
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        File folder = folder(this, getIntent().getLongExtra(START, 0));
        JSONObject battle = Runs.read(new File(folder, "battle.json"));
        if (battle == null) {
            finish();
            return;
        }
        LinearLayout page = Ui.stack(this);
        int side = Ui.dp(this, 20);
        page.setPadding(side, side, side, side);
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Ui.BACK);
        scroll.addView(page);
        getWindow().setDecorFitsSystemWindows(false);
        scroll.setOnApplyWindowInsetsListener((view, insets) -> {
            var system = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            view.setPadding(system.left, system.top, system.right, system.bottom);
            return insets;
        });
        setContentView(scroll);

        boolean over = battle.has("seconds");
        Ui.line(page, Ui.title(this, over ? Runs.score(battle) : "Not finished", 28), 4);
        long start = battle.optLong("start");
        String day = DateUtils.isToday(start) ? "" : DateUtils.formatDateTime(this, start, DateUtils.FORMAT_SHOW_DATE) + ", ";
        Ui.line(page, Ui.text(this, battle.optString("mode") + " attack, " + day
                + DateFormat.getTimeFormat(this).format(new Date(start)), 14, Ui.MUTED), 2);
        JSONArray why = battle.optJSONArray("why");
        for (int n = 0; why != null && n < why.length(); n++) {
            Ui.line(page, Ui.text(this, why.optString(n), 16, Ui.TEXT), n == 0 ? 16 : 6);
        }

        List<File> files = new ArrayList<>();
        List<ImageView> views = new ArrayList<>();
        for (JSONObject picture : Dashboard.items(battle, "pictures")) {
            files.add(new File(folder, picture.optString("file")));
            views.add(shown(page, picture));
        }
        load(files, views);
    }

    private ImageView shown(LinearLayout page, JSONObject picture) {
        String shows = picture.optString("shows");
        boolean fight = shows.equals("Battle");
        LinearLayout caption = Ui.row(this);
        int at = (int) picture.optDouble("at");
        String time = String.format(Locale.US, "%d:%02d", at / 60, at % 60);
        caption.addView(Ui.title(this, fight ? time : shows, 14), new LinearLayout.LayoutParams(0, -2, 1));
        if (shows.equals("Plan")) {
            mark(caption, "Air Defense", 0xff3cc8ff);
            mark(caption, "Strong defense", 0xffff3c3c);
        } else if (fight && !picture.isNull("damage")) {
            caption.addView(Ui.text(this, picture.optInt("damage") + "%", 14, Ui.GOLD));
        }
        Ui.line(page, caption, 20);
        ImageView view = new ImageView(this);
        view.setAdjustViewBounds(true);
        view.setBackground(Ui.surface(this, Ui.PANEL, 8));
        view.setClipToOutline(true);
        view.setMinimumHeight(Ui.dp(this, 140)); // until it's read
        view.setContentDescription(fight ? "The battle at " + time : shows);
        Ui.line(page, view, 6);
        return view;
    }

    /** What one of the plan's circles stands for. */
    private void mark(LinearLayout caption, String words, int color) {
        TextView mark = Ui.text(this, words, 13, color);
        mark.setPadding(Ui.dp(this, 12), 0, 0, 0);
        caption.addView(mark);
    }

    private void load(List<File> files, List<ImageView> views) {
        new Thread(() -> {
            BitmapFactory.Options small = new BitmapFactory.Options();
            small.inPreferredConfig = Bitmap.Config.RGB_565; // (half the memory: there are two dozen)
            for (int n = 0; n < files.size() && !isDestroyed(); n++) {
                Bitmap picture = BitmapFactory.decodeFile(files.get(n).getPath(), small);
                ImageView view = views.get(n);
                runOnUiThread(() -> {
                    view.setMinimumHeight(0);
                    view.setImageBitmap(picture);
                });
            }
        }, "cocfarm-battle-pictures").start();
    }
}
