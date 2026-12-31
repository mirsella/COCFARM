package org.cocfarm.marble;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Path;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.LayerDrawable;
import android.graphics.drawable.RippleDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

final class Ui {
    static final int BACK = 0xff3a0d20;
    static final int PANEL = 0xff54182f;
    static final int PICKED = 0xff7a2a46;
    static final int TEXT = 0xfff8ebda;
    static final int MUTED = 0xffc9a5ae;
    /** What is read less often, on a filled row too. */
    static final int SOFT = 0xffe3c6c9;
    static final int GOLD = 0xffffc44a;
    static final int WARN = 0xffff9b7a;
    static final int ELIXIR = 0xfff58be6;
    static final int DARK = 0xffb3a4ff;
    private static final int RIPPLE = 0x40ffc44a;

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
        return new RippleDrawable(ColorStateList.valueOf(ripple), surface(context, fill, 12), surface(context, -1, 12));
    }

    static Drawable pressable(Context context, int fill) {
        return pressable(context, fill, RIPPLE);
    }

    static TextView text(Context context, String value, int size, int color) {
        TextView text = new TextView(context);
        text.setText(value);
        text.setTextSize(size);
        text.setTextColor(color);
        text.setTypeface(context.getResources().getFont(R.font.hanken_regular));
        text.setFontFeatureSettings("tnum"); // figures line up, and don't shift as they change
        return text;
    }

    static TextView title(Context context, String value, int size) {
        TextView text = text(context, value, size, TEXT);
        text.setTypeface(strong(context));
        return text;
    }

    /** A heading, in words only: this typeface's 1 reads as an I. */
    static TextView heading(Context context, String words, int size) {
        TextView text = text(context, words, size, TEXT);
        text.setTypeface(context.getResources().getFont(R.font.marcellus));
        text.setAccessibilityHeading(true);
        return text;
    }

    static Typeface strong(Context context) {
        return context.getResources().getFont(R.font.hanken_semibold);
    }

    /** A row's background, filled up to {@code share} of its width. */
    static Drawable band(Context context, int fill, int filled, float share) {
        GradientDrawable whole = surface(context, fill, 8);
        return new LayerDrawable(new Drawable[]{whole, new ColorDrawable(filled) {
            private final Path shape = new Path();

            @Override public void draw(Canvas canvas) {
                float radius = dp(context, 8);
                shape.rewind();
                shape.addRoundRect(new RectF(getBounds()), radius, radius, Path.Direction.CW);
                canvas.save();
                canvas.clipPath(shape);
                canvas.clipRect(0, 0, getBounds().width() * share, getBounds().height());
                super.draw(canvas);
                canvas.restore();
            }
        }});
    }

    static Button button(Context context, String label, boolean primary, View.OnClickListener action) {
        Button button = new Button(context);
        button.setAllCaps(false);
        button.setText(label);
        button.setTextSize(14);
        button.setTypeface(strong(context));
        button.setStateListAnimator(null); // no shadow
        button.setMinimumHeight(0);
        button.setMinimumWidth(0);
        button.setMinHeight(0);
        button.setMinWidth(0);
        button.setPadding(dp(context, 9), 0, dp(context, 9), 0);
        button.setOnClickListener(action);
        fill(button, primary ? GOLD : PANEL);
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
        button.setImageTintList(ColorStateList.valueOf(fill == GOLD ? BACK : TEXT));
        button.setBackground(pressable(button.getContext(), fill, fill == GOLD ? 0x38000000 : RIPPLE));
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
