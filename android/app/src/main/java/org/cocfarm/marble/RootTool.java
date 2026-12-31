package org.cocfarm.marble;

import android.graphics.Bitmap;
import android.graphics.ColorSpace;
import android.hardware.HardwareBuffer;
import android.os.Bundle;
import android.os.IBinder;
import android.os.ParcelFileDescriptor;
import android.os.RemoteException;
import android.os.ResultReceiver;

import java.io.BufferedReader;
import java.io.DataOutputStream;
import java.io.FileDescriptor;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.channels.Channels;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/**
 * Pictures and touches for the bot (farmbot/roottool.py) from one process kept running as root: starting
 * {@code su}, {@code screencap}, {@code dumpsys} and {@code input} for each took several times as long as what
 * they do. A line in is a request: "shot", "dump service words" or "cmd service words". The answer is its
 * length, below zero when it's an error's words. It ends with its input.
 */
public final class RootTool {
    private static final int RGBA_8888 = 1;
    private static final int SRGB = 1;
    private static final int COMMAND_SECONDS = 20;

    private final Object windows;
    private final Method capture;
    private final Method listen;
    private final Object everything;
    private ByteBuffer pixels;

    private RootTool() throws ReflectiveOperationException {
        String shots = "android.window.ScreenCaptureInternal"; // Android 16's second release and later
        try {
            Class.forName(shots + "$CaptureArgs");
        } catch (ClassNotFoundException e) {
            shots = "android.window.ScreenCapture";
        }
        Class<?> args = Class.forName(shots + "$CaptureArgs");
        Class<?> builder = Class.forName(shots + "$CaptureArgs$Builder");
        everything = builder.getMethod("build").invoke(builder.getConstructor().newInstance());
        listen = Class.forName(shots).getMethod("createSyncCaptureListener");
        capture = Class.forName("android.view.IWindowManager").getMethod("captureDisplay", int.class, args,
                Class.forName(shots + "$ScreenCaptureListener"));
        windows = Class.forName("android.view.IWindowManager$Stub").getMethod("asInterface", IBinder.class)
                .invoke(null, service("window"));
    }

    public static void main(String[] ignored) throws IOException {
        DataOutputStream out = new DataOutputStream(new FileOutputStream(FileDescriptor.out));
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        RootTool tool = null;
        for (String line; (line = in.readLine()) != null; ) {
            try {
                String[] words = line.split(" ");
                if (words[0].equals("shot")) {
                    if (tool == null) tool = new RootTool();
                    tool.shoot(out);
                } else {
                    byte[] said = run(service(words[1]), words[0].equals("cmd"), Arrays.copyOfRange(words, 2, words.length));
                    out.writeInt(said.length);
                    out.write(said);
                }
            } catch (ReflectiveOperationException | RuntimeException | RemoteException | InterruptedException e) {
                Throwable cause = e instanceof InvocationTargetException && e.getCause() != null ? e.getCause() : e;
                byte[] why = cause.toString().getBytes(StandardCharsets.UTF_8);
                out.writeInt(-Math.max(1, why.length));
                out.write(why.length == 0 ? new byte[1] : why);
            }
            out.flush();
        }
        System.exit(0); // Android's own threads could keep it running
    }

    private static IBinder service(String name) throws ReflectiveOperationException {
        IBinder found = (IBinder) Class.forName("android.os.ServiceManager").getMethod("getService", String.class).invoke(null, name);
        if (found == null) throw new IllegalArgumentException("no service " + name);
        return found;
    }

    /** The screen, as {@code screencap} gives it: width, height, format and colour space, then the pixels. */
    private void shoot(DataOutputStream out) throws ReflectiveOperationException, IOException {
        Object listener = listen.invoke(null);
        capture.invoke(windows, 0, everything, listener);
        Object shot = listener.getClass().getMethod("getBuffer").invoke(listener);
        if (shot == null) throw new IllegalStateException("no picture of the screen");
        Bitmap seen;
        try (HardwareBuffer buffer = (HardwareBuffer) shot.getClass().getMethod("getHardwareBuffer").invoke(shot)) {
            Bitmap there = Bitmap.wrapHardwareBuffer(buffer, ColorSpace.get(ColorSpace.Named.SRGB));
            seen = there.copy(Bitmap.Config.ARGB_8888, false);
            there.recycle();
        }
        int size = seen.getWidth() * seen.getHeight() * 4;
        if (seen.getByteCount() != size) throw new IllegalStateException("rows of pixels with gaps");
        if (pixels == null || pixels.capacity() != 16 + size) pixels = ByteBuffer.allocateDirect(16 + size).order(ByteOrder.LITTLE_ENDIAN);
        pixels.clear();
        pixels.putInt(seen.getWidth()).putInt(seen.getHeight()).putInt(RGBA_8888).putInt(SRGB);
        seen.copyPixelsToBuffer(pixels);
        seen.recycle();
        pixels.flip();
        out.writeInt(pixels.remaining());
        out.flush();
        Channels.newChannel(out).write(pixels);
    }

    /** What {@code dumpsys} or {@code cmd} would print. */
    private static byte[] run(IBinder service, boolean command, String[] words)
            throws ReflectiveOperationException, IOException, InterruptedException, RemoteException {
        ParcelFileDescriptor[] pipe = ParcelFileDescriptor.createPipe();
        Throwable[] failed = new Throwable[1];
        int[] code = new int[1];
        Thread asking = new Thread(() -> {
            try (ParcelFileDescriptor end = pipe[1]) {
                if (command) code[0] = command(service, end.getFileDescriptor(), words);
                else service.dump(end.getFileDescriptor(), words);
            } catch (Throwable e) {
                failed[0] = e;
            }
        });
        asking.start();
        byte[] said;
        try (InputStream in = new ParcelFileDescriptor.AutoCloseInputStream(pipe[0])) {
            said = in.readAllBytes();
        }
        asking.join();
        if (failed[0] != null) throw new IllegalStateException(failed[0]);
        if (code[0] != 0) throw new IllegalStateException("failed (" + code[0] + "): " + new String(said, StandardCharsets.UTF_8).trim());
        return said;
    }

    /** Has a service carry out a shell command, as {@code cmd} does; its exit code once it's done. */
    private static int command(IBinder service, FileDescriptor out, String[] words) throws ReflectiveOperationException, InterruptedException {
        CountDownLatch done = new CountDownLatch(1);
        int[] code = new int[1];
        ResultReceiver result = new ResultReceiver(null) {
            @Override protected void onReceiveResult(int said, Bundle data) {
                code[0] = said;
                done.countDown();
            }
        };
        Class<?> callback = Class.forName("android.os.ShellCallback");
        try (FileInputStream nothing = new FileInputStream("/dev/null")) {
            IBinder.class.getMethod("shellCommand", FileDescriptor.class, FileDescriptor.class, FileDescriptor.class,
                    String[].class, callback, ResultReceiver.class)
                    .invoke(service, nothing.getFD(), out, out, words, callback.getConstructor().newInstance(), result);
            if (!done.await(COMMAND_SECONDS, TimeUnit.SECONDS)) throw new IllegalStateException("no end to " + String.join(" ", words));
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
        return code[0];
    }
}
