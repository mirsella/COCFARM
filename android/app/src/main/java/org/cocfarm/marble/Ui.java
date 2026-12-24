package org.cocfarm.marble;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

final class Ui {
    static final int BACK = 0xff101510;
    static final int PANEL = 0xff232c21;
    static final int PICKED = 0xff46543f;
    static final int TEXT = 0xfff2f5ea;
    static final int MUTED = 0xffa9b6a0;
    static final int LIME = 0xffd9f774;
    static final int WARN = 0xffffca8b;
    private static final int RIPPLE = 0x40d9f774;

    private Ui() {}

    static int dp(Context context, int n) {
        return Math.round(context.getResources().getDisplayMetrics().density * n);
    }

    static GradientDrawable surface(Context context, int fill, int radius) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(fill);
        shape.setCornerRadius(dp(context, radius));
        return shape;
    }

    /** A background that shows where it's tapped. */
    private static Drawable pressable(Context context, int fill, int ripple) {
        return new RippleDrawable(ColorStateList.valueOf(ripple), surface(context, fill, 10), surface(context, -1, 10));
    }

    static TextView text(Context context, String value, int size, int color) {
        TextView text = new TextView(context);
        text.setText(value);
        text.setTextSize(size);
        text.setTextColor(color);
        return text;
    }

    static TextView title(Context context, String value, int size) {
        TextView text = text(context, value, size, TEXT);
        text.setTypeface(medium());
        return text;
    }

    private static Typeface medium() {
        return Typeface.create("sans-serif-medium", Typeface.NORMAL);
    }

    static Button button(Context context, String label, boolean primary, View.OnClickListener action) {
        Button button = new Button(context);
        button.setAllCaps(false);
        button.setText(label);
        button.setTextSize(14);
        button.setTypeface(medium());
        button.setStateListAnimator(null); // no shadow
        button.setMinimumHeight(0);
        button.setMinimumWidth(0);
        button.setMinHeight(0);
        button.setMinWidth(0);
        button.setPadding(dp(context, 9), 0, dp(context, 9), 0);
        button.setOnClickListener(action);
        fill(button, primary ? LIME : PANEL);
        return button;
    }

    /** Gives a button its colour: {@link #PANEL} for a plain one. */
    static void fill(Button button, int fill) {
        boolean plain = fill == PANEL;
        button.setBackground(pressable(button.getContext(), fill, plain ? RIPPLE : 0x38000000));
        button.setTextColor(plain ? TEXT : BACK);
    }

    static void enable(View button, boolean on) {
        button.setEnabled(on);
        button.setAlpha(on ? 1f : .45f);
    }

    static ImageButton iconButton(Context context, String label, View.OnClickListener action) {
        ImageButton button = new ImageButton(context);
        button.setContentDescription(label);
        button.setPadding(0, 0, 0, 0);
        button.setOnClickListener(action);
        return button;
    }

    static void icon(ImageButton button, int icon, int fill) {
        button.setImageResource(icon);
        button.setImageTintList(ColorStateList.valueOf(fill == LIME ? BACK : TEXT));
        button.setBackground(pressable(button.getContext(), fill, fill == LIME ? 0x38000000 : RIPPLE));
    }

    static ImageView image(Context context, int icon, int color) {
        ImageView image = new ImageView(context);
        image.setImageResource(icon);
        image.setImageTintList(ColorStateList.valueOf(color));
        return image;
    }

    static LinearLayout stack(Context context) {
        LinearLayout layout = new LinearLayout(context);
        layout.setOrientation(LinearLayout.VERTICAL);
        return layout;
    }

    static LinearLayout row(Context context) {
        LinearLayout layout = new LinearLayout(context);
        layout.setOrientation(LinearLayout.HORIZONTAL);
        layout.setGravity(Gravity.CENTER_VERTICAL);
        return layout;
    }

    static void line(LinearLayout parent, View child, int margin) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.topMargin = dp(parent.getContext(), margin);
        parent.addView(child, params);
    }

    /** Adds a view to a row: {@code width} 0 takes what's left. */
    static void cell(LinearLayout row, View view, int width, int height, int margin) {
        Context context = row.getContext();
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                width == 0 ? 0 : dp(context, width), dp(context, height), width == 0 ? 1 : 0);
        params.leftMargin = dp(context, margin);
        row.addView(view, params);
    }
}
