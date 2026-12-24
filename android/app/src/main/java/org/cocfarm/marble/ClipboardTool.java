package org.cocfarm.marble;

import android.content.ClipData;
import android.os.IBinder;
import android.os.Process;
import android.system.Os;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;

/**
 * Reads the phone's clipboard ("get"), or puts what it's given on it ("set"), for the bot: the game copies
 * its village export there. An app may read it only while it's in front, the shell always, so this runs with
 * app_process as the shell (farmbot/phone.py), not in the app.
 */
public final class ClipboardTool {
    private static final String SHELL = "com.android.shell";

    private ClipboardTool() {}

    public static void main(String[] args) throws Exception {
        String text = args[0].equals("set") ? read(System.in) : null;
        if (Os.getuid() == 0) Os.setuid(Process.SHELL_UID);  // (the clipboard checks the package is the caller's)
        IBinder binder = (IBinder) Class.forName("android.os.ServiceManager")
                .getMethod("getService", String.class).invoke(null, "clipboard");
        Object clipboard = Class.forName("android.content.IClipboard$Stub")
                .getMethod("asInterface", IBinder.class).invoke(null, binder);
        if (text != null) {
            call(clipboard, "setPrimaryClip", ClipData.newPlainText("text", text));
            return;
        }
        ClipData clip = (ClipData) call(clipboard, "getPrimaryClip", null);
        CharSequence there = clip == null || clip.getItemCount() == 0 ? null : clip.getItemAt(0).getText();
        if (there != null) System.out.write(there.toString().getBytes(StandardCharsets.UTF_8));
        System.out.flush();
    }

    /** Android's versions differ in what follows the clip: the caller's package, its tag, the user, the device. */
    private static Object call(Object clipboard, String name, ClipData clip) throws Exception {
        for (Method method : clipboard.getClass().getMethods()) {
            if (!method.getName().equals(name)) continue;
            Class<?>[] types = method.getParameterTypes();
            Object[] values = new Object[types.length];
            boolean packageGiven = false;
            for (int i = 0; i < types.length; i++) {
                if (types[i] == ClipData.class) {
                    values[i] = clip;
                } else if (types[i] == int.class) {
                    values[i] = 0;
                } else if (types[i] == String.class && !packageGiven) {
                    values[i] = SHELL;
                    packageGiven = true;
                }
            }
            return method.invoke(clipboard, values);
        }
        throw new NoSuchMethodException(name);
    }

    private static String read(InputStream in) throws Exception {
        ByteArrayOutputStream all = new ByteArrayOutputStream();
        byte[] part = new byte[1 << 16];
        for (int n; (n = in.read(part)) > 0; ) all.write(part, 0, n);
        return new String(all.toByteArray(), StandardCharsets.UTF_8);
    }
}
