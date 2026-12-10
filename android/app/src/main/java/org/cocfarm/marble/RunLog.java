package org.cocfarm.marble;

import android.content.Context;
import android.graphics.Bitmap;
import android.os.Process;
import android.util.Log;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Private rolling run diagnostics in files/diagnostics: JSON lines plus PNG frames kept for
 * diagnosis. The oldest files go first once the folder exceeds 500 MB. Not backed up.
 * A logging failure never stops a run; it is reported to logcat once.
 */
final class RunLog implements AutoCloseable {
    static final long BUDGET = 500L * 1024 * 1024;
    private static final long FILE_LIMIT = 8L * 1024 * 1024;
    private static final String TAG = "MarbleRunner";

    private final File directory;
    private final File frames;
    private final ExecutorService images = Executors.newSingleThreadExecutor(task -> {
        Thread thread = new Thread(() -> {
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND);
            task.run();
        }, "cocfarm-snapshots");
        thread.setDaemon(true);
        return thread;
    });
    private final AtomicBoolean imagePending = new AtomicBoolean();
    private Writer output;
    private File current;
    private long written;
    private boolean failed;
    private boolean closed;
    private String lastStatus;

    RunLog(Context context) {
        directory = new File(context.getFilesDir(), "diagnostics");
        frames = new File(directory, "frames");
    }

    static JSONObject fields(Object... pairs) {
        JSONObject fields = new JSONObject();
        try {
            for (int i = 0; i < pairs.length; i += 2) fields.put((String) pairs[i], pairs[i + 1]);
        } catch (JSONException e) {
            throw new IllegalArgumentException("Invalid diagnostics field " + Arrays.toString(pairs), e);
        }
        return fields;
    }

    void start(BuilderRun.Options options, long installedAt) {
        write("session", fields("mode", options.mode().name(), "verify", options.verify(),
                "limit", options.limit(), "stage_two", options.secondStage(), "hero", options.hero(),
                "card_offset", options.cardOffset(), "strategy", options.strategy().name(),
                "overcharge", options.overcharge().name(), "cart_every", options.cartEvery(),
                "storage_goal", String.valueOf(options.storageGoal()),
                "installed", new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ssZ", Locale.ROOT).format(new Date(installedAt))));
    }

    void battle(BattleScore.Entry entry) {
        var result = entry.result();
        write("battle", fields("plan", entry.plan() == null ? "none" : entry.plan().label(),
                "stages", entry.stages(), "duration_ms", entry.durationMs(), "hero_powers", entry.heroPowers(),
                "hero_stages", BattleScore.heroStages(entry.heroStages()),
                "partial", entry.partial(), "damage", String.valueOf(result.damage()),
                "gold", String.valueOf(result.gold()), "trophies", String.valueOf(result.trophies())));
    }

    /** Writes one JSON line with the wall-clock time and type first. */
    synchronized void write(String type, JSONObject fields) {
        // A snapshot queued before close() may still finish; it must not reopen a log.
        if (closed) return;
        try {
            JSONObject line = new JSONObject();
            line.put("at", stamp("yyyy-MM-dd'T'HH:mm:ss.SSSZ"));
            line.put("type", type);
            for (var keys = fields.keys(); keys.hasNext();) {
                String key = keys.next();
                line.put(key, fields.get(key));
            }
            String text = line + "\n";
            long bytes = text.getBytes(StandardCharsets.UTF_8).length;
            if (output == null || written + bytes > FILE_LIMIT) open();
            output.write(text);
            output.flush();
            written += bytes;
        } catch (IOException | JSONException | RuntimeException e) {
            report(e);
        }
    }

    /**
     * Logs one runner step from the run thread. Battle phases include the hero-card reading and
     * the ready cards, which costs extra vision work, so other phases log only when the status changes.
     */
    void frame(BuilderRun.Diagnostic before, BuilderRun.Diagnostic after, BuilderVision.Frame board,
               BuilderRun.Status status, long captureMs, long stepMs) {
        boolean battle = "DEPLOY".equals(after.phase()) || "WATCH".equals(after.phase())
                || "DEPLOY".equals(before.phase()) || "WATCH".equals(before.phase());
        String text = status == null ? null : status.text();
        boolean changed = !before.phase().equals(after.phase()) || (text != null && !text.equals(lastStatus));
        if (text != null) lastStatus = text;
        if (!battle && !changed) return;
        try {
            JSONObject line = new JSONObject()
                    .put("phase", after.phase())
                    .put("from", before.phase())
                    .put("battle", after.battle())
                    .put("stage", after.stage())
                    .put("capture_ms", captureMs)
                    .put("step_ms", stepMs);
            if (status != null) line.put("status", status.text()).put("delay_ms", status.delayMs());
            if (battle) {
                line.put("selected", point(after.selected()))
                        .put("attempted", point(after.attempted()))
                        .put("drop", point(after.drop()))
                        .put("deployed", points(after.deployed()))
                        .put("hero_misses", after.heroMisses())
                        .put("hero_recovery", after.heroRecovery())
                        .put("lane", after.lane())
                        .put("hero_stages", BattleScore.heroStages(after.heroStages()));
                var hero = board.heroReading();
                line.put("hero", new JSONObject()
                        .put("state", hero.state().name())
                        .put("machine", Math.round(hero.machineScore() * 1000) / 1000.0)
                        .put("copter", Math.round(hero.copterScore() * 1000) / 1000.0)
                        .put("slot", point(hero.nominalSlot()))
                        .put("portrait", point(hero.portraitCenter()))
                        .put("top", hero.portraitTop() == null ? JSONObject.NULL : hero.portraitTop())
                        .put("saturation", hero.saturation() == null ? JSONObject.NULL : hero.saturation())
                        .put("health_bar", hero.healthBar()));
                line.put("ready", points(board.ready()));
            }
            write("frame", line);
        } catch (JSONException | RuntimeException e) {
            report(e);
        }
    }

    private static Object point(BuilderRun.Point point) {
        return point == null ? JSONObject.NULL : point.x() + "," + point.y();
    }

    private static JSONArray points(List<BuilderRun.Point> points) {
        var array = new JSONArray();
        for (var point : points) array.put(point(point));
        return array;
    }

    /** Saves the capture as a PNG off the run thread. Drops the request while another frame is encoding. */
    void snapshot(String reason, byte[] capture) {
        if (capture == null || !imagePending.compareAndSet(false, true)) return;
        String name = stamp("yyyyMMdd-HHmmss-SSS") + "-" + reason.replaceAll("[^a-z0-9-]", "_") + ".png";
        images.execute(() -> {
            try {
                File file = new File(frames, name);
                save(capture, file);
                write("snapshot", fields("reason", reason, "file", "frames/" + name));
                synchronized (this) { prune(); }
            } catch (IOException | RuntimeException e) {
                report(e);
            } finally {
                imagePending.set(false);
            }
        });
    }

    private static void save(byte[] capture, File file) throws IOException {
        ScreenPixels size = ScreenPixels.readHeader(capture);
        Bitmap image = Bitmap.createBitmap(size.width(), size.height(), Bitmap.Config.ARGB_8888);
        try (var stream = new FileOutputStream(file)) {
            // Android's ARGB_8888 buffer is RGBA in memory, the same byte order as screencap.
            image.copyPixelsFromBuffer(ByteBuffer.wrap(capture, ScreenPixels.HEADER_BYTES,
                    capture.length - ScreenPixels.HEADER_BYTES));
            if (!image.compress(Bitmap.CompressFormat.PNG, 100, stream)) throw new IOException("Couldn't encode " + file);
        } catch (IOException | RuntimeException e) {
            if (file.exists() && !file.delete()) Log.w(TAG, "Couldn't remove a partial snapshot " + file);
            throw e;
        } finally {
            image.recycle();
        }
    }

    private void open() throws IOException {
        if (output != null) output.close();
        if (!frames.isDirectory() && !frames.mkdirs()) throw new IOException("Couldn't create " + frames);
        current = new File(directory, "run-" + stamp("yyyyMMdd-HHmmss-SSS") + ".jsonl");
        output = new BufferedWriter(new OutputStreamWriter(new FileOutputStream(current, true), StandardCharsets.UTF_8));
        written = current.length();
        prune();
    }

    /** Deletes the oldest logs and frames until the folder fits the budget. Keeps the open log. */
    private void prune() {
        List<File> files = new ArrayList<>();
        for (File folder : new File[]{directory, frames}) {
            File[] listed = folder.listFiles(File::isFile);
            if (listed != null) files.addAll(Arrays.asList(listed));
        }
        long total = files.stream().mapToLong(File::length).sum();
        files.sort(Comparator.comparingLong(File::lastModified));
        for (File file : files) {
            if (total <= BUDGET) break;
            if (file.equals(current)) continue;
            long length = file.length();
            if (file.delete()) total -= length;
            else Log.w(TAG, "Couldn't prune diagnostics file " + file);
        }
    }

    private synchronized void report(Exception e) {
        if (failed) return;
        failed = true;
        Log.w(TAG, "Diagnostics logging failed; later failures are not reported and runs continue.", e);
    }

    private static String stamp(String pattern) {
        return new SimpleDateFormat(pattern, Locale.ROOT).format(new Date());
    }

    @Override public synchronized void close() {
        closed = true;
        images.shutdown();
        try {
            if (output != null) output.close();
        } catch (IOException e) {
            report(e);
        }
        output = null;
    }
}
