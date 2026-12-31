package org.cocfarm.marble;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;
import android.provider.Settings;
import android.util.Log;
import android.widget.Toast;

/** Opens the game, from a notification: with the bot playing it, or without. Shows nothing itself. */
public final class LaunchActivity extends Activity {
    /** How the bot plays (see RemoteService.THEN). None: only the game opens. */
    static final String HOW = "how";
    private static final String GAME = "com.supercell.clashofclans";

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        String how = getIntent().getStringExtra(HOW);
        if (how == null || RemoteService.playing) openGame(this);
        else if (Settings.canDrawOverlays(this)) play(this, how);
        else startActivity(new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); // it says what's missing
        finish();
    }

    /** Opens the game with the controls over it, and has the bot play. */
    static void play(Activity from, String how) {
        try {
            from.startForegroundService(new Intent(from, RemoteService.class).setAction(RemoteService.HERE)
                    .putExtra(RemoteService.THEN, how));
        } catch (RuntimeException e) {
            Log.e("Cocfarm", "Couldn't start the controls", e);
            Toast.makeText(from, "Couldn't show the controls. Reopen TwinHalls and try again.", Toast.LENGTH_LONG).show();
            return;
        }
        openGame(from);
    }

    static void openGame(Context from) {
        Intent game = from.getPackageManager().getLaunchIntentForPackage(GAME);
        if (game == null) Toast.makeText(from, "Clash of Clans isn't installed.", Toast.LENGTH_LONG).show();
        else from.startActivity(game);
    }
}
