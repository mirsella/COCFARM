package org.cocfarm.marble;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Rect;
import android.util.Log;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import com.google.android.gms.tasks.Tasks;
import com.google.mlkit.vision.common.InputImage;
import com.google.mlkit.vision.text.Text;
import com.google.mlkit.vision.text.TextRecognition;
import com.google.mlkit.vision.text.TextRecognizer;
import com.google.mlkit.vision.text.latin.TextRecognizerOptions;

import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileVisitResult;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.SimpleFileVisitor;
import java.nio.file.StandardCopyOption;
import java.nio.file.attribute.BasicFileAttributes;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** The computer's bot (farmbot/onphone.py) in the app's own Python, talking to RemoteService's controls. */
final class LocalBot {
    private static final String TAG = "CocfarmBot";
    private static final String SETTINGS = "farmbot.toml";
    /** This version's own settings: farmbot/onphone.py adds the new ones to the player's. */
    private static final String SHIPPED = "shipped.toml";
    private static final String UNPACKED = "unpacked.txt";

    private final Context context;
    private final Consumer<String> ended;
    private PyObject run;
    private boolean left;

    /** {@code ended} is told why the bot can't go on, on the bot's thread. */
    LocalBot(Context context, Consumer<String> ended) {
        this.context = context.getApplicationContext();
        this.ended = ended;
    }

    void start() {
        new Thread(this::play, "cocfarm-bot").start();
    }

    /** Ends the bot, wherever it is. */
    void leave() {
        PyObject playing;
        synchronized (this) {
            left = true;
            playing = run;
        }
        if (playing != null) new Thread(() -> playing.callAttr("leave"), "cocfarm-bot-leave").start();
    }

    private void play() {
        try (Reader reader = new Reader()) {
            Path home = unpack();
            if (!Python.isStarted()) Python.start(new AndroidPlatform(context));
            Python python = Python.getInstance();
            PyObject path = python.getModule("sys").get("path");
            if (!path.callAttr("__contains__", home.toString()).toBoolean()) path.callAttr("insert", 0, home.toString());
            PyObject bot = python.getModule("farmbot.onphone").callAttr("Run");
            synchronized (this) {
                if (left) return;
                run = bot;
            }
            bot.callAttr("play", home.toString(), reader);
        } catch (IOException | RuntimeException e) {
            Log.e(TAG, "The bot ended with an error", e);
            ended.accept(e.getMessage());
        }
    }

    /** TwinHalls's folder, with this version's files. Settings and what the bot has learned stay. */
    private Path unpack() throws IOException {
        Path home = new File(context.getFilesDir(), "cocfarm").toPath();
        Path mark = home.resolve(UNPACKED);
        String version = String.valueOf(new File(context.getPackageCodePath()).lastModified());
        if (Files.exists(mark) && version.equals(new String(Files.readAllBytes(mark), StandardCharsets.UTF_8))) return home;
        Files.createDirectories(home);
        for (String part : new String[]{"farmbot", "templates", "locales"}) delete(home.resolve(part));
        try (InputStream in = context.getAssets().open("bot.zip"); ZipInputStream zip = new ZipInputStream(in)) {
            for (ZipEntry entry; (entry = zip.getNextEntry()) != null; ) {
                Path to = home.resolve(entry.getName()).normalize();
                if (!to.startsWith(home)) throw new IOException("Outside TwinHalls's folder: " + entry.getName());
                if (entry.isDirectory()) continue;
                if (entry.getName().equals(SETTINGS) && Files.exists(to)) to = home.resolve(SHIPPED);
                Files.createDirectories(to.getParent());
                Files.copy(zip, to, StandardCopyOption.REPLACE_EXISTING);
            }
        }
        Files.write(mark, version.getBytes(StandardCharsets.UTF_8));
        return home;
    }

    private static void delete(Path folder) throws IOException {
        if (!Files.exists(folder)) return;
        Files.walkFileTree(folder, new SimpleFileVisitor<>() {
            @Override public FileVisitResult visitFile(Path file, BasicFileAttributes about) throws IOException {
                Files.delete(file);
                return FileVisitResult.CONTINUE;
            }

            @Override public FileVisitResult postVisitDirectory(Path done, IOException problem) throws IOException {
                if (problem != null) throw problem;
                Files.delete(done);
                return FileVisitResult.CONTINUE;
            }
        });
    }

    /** Reads the text on the bot's pictures. With one method, Python can call it like a function. */
    public interface Reads {
        String read(byte[] rgba, int width, int height) throws Exception;
    }

    public static final class Reader implements Reads, AutoCloseable {
        private final TextRecognizer recognizer = TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS);

        @Override public String read(byte[] rgba, int width, int height) throws Exception {
            Bitmap picture = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
            picture.copyPixelsFromBuffer(ByteBuffer.wrap(rgba));
            Text text = Tasks.await(recognizer.process(InputImage.fromBitmap(picture, 0)), 20, TimeUnit.SECONDS);
            StringBuilder lines = new StringBuilder();
            for (Text.TextBlock block : text.getTextBlocks()) {
                for (Text.Line line : block.getLines()) {
                    Rect box = line.getBoundingBox();
                    if (box == null) continue;
                    lines.append(box.left).append('\t').append(box.top).append('\t').append(box.width()).append('\t')
                            .append(box.height()).append('\t').append(line.getText().replace('\n', ' ')).append('\n');
                }
            }
            return lines.toString();
        }

        @Override public void close() {
            recognizer.close();
        }
    }
}
