package org.cocfarm.marble;

import android.animation.ObjectAnimator;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.animation.DecelerateInterpolator;
import android.widget.Button;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;

/** Pages side by side: swiped, or opened by their tab. */
final class Pages extends HorizontalScrollView {
    private static final long TURN = 220;
    /** A swipe shorter than this turns the page however short its way. */
    private static final long FLICK = 300;
    final LinearLayout tabs;
    private final LinearLayout row;
    private int open;
    private ObjectAnimator turning;
    private float downX;
    private float downY;

    Pages(Context context) {
        super(context);
        setHorizontalScrollBarEnabled(false);
        setOverScrollMode(OVER_SCROLL_NEVER);
        row = new LinearLayout(context);
        addView(row, new LayoutParams(-2, -1));
        Paint line = new Paint(Paint.ANTI_ALIAS_FLAG);
        line.setColor(Ui.GOLD);
        tabs = new LinearLayout(context) {
            /** The line under the open tab moves along with the pages. */
            @Override protected void dispatchDraw(Canvas canvas) {
                super.dispatchDraw(canvas);
                if (Pages.this.getWidth() == 0) return;
                float at = Math.max(0, Math.min(getChildCount() - 1, (float) Pages.this.getScrollX() / Pages.this.getWidth()));
                View from = getChildAt((int) at);
                View to = getChildAt(Math.min((int) at + 1, getChildCount() - 1));
                float share = at - (int) at;
                float height = Ui.dp(context, 3);
                canvas.drawRoundRect(from.getLeft() + (to.getLeft() - from.getLeft()) * share, getHeight() - height,
                        from.getRight() + (to.getRight() - from.getRight()) * share, getHeight(), height / 2, height / 2, line);
            }
        };
    }

    /** Adds a page, and gives back what it scrolls. */
    LinearLayout add(String title) {
        Context context = getContext();
        int position = tabs.getChildCount();
        Button tab = Ui.button(context, title, false, v -> turn(position));
        tab.setBackground(null);
        tab.setTextSize(16);
        tab.setPadding(0, 0, 0, 0);
        LinearLayout.LayoutParams place = new LinearLayout.LayoutParams(-2, -1);
        place.leftMargin = Ui.dp(context, position == 0 ? 0 : 24);
        tabs.addView(tab, place);
        LinearLayout content = Ui.stack(context);
        int side = Ui.dp(context, 20);
        content.setPadding(side, Ui.dp(context, 8), side, side);
        ScrollView page = new ScrollView(context);
        page.addView(content);
        row.addView(page, new LinearLayout.LayoutParams(0, -1));
        mark();
        return content;
    }

    private void mark() {
        for (int n = 0; n < tabs.getChildCount(); n++) {
            Button tab = (Button) tabs.getChildAt(n);
            tab.setTextColor(n == open ? Ui.TEXT : Ui.MUTED);
            tab.setSelected(n == open);
        }
    }

    private void turn(int page) {
        open = Math.max(0, Math.min(tabs.getChildCount() - 1, page));
        mark();
        turning = ObjectAnimator.ofInt(this, "scrollX", open * getWidth()).setDuration(TURN);
        turning.setInterpolator(new DecelerateInterpolator());
        turning.start();
    }

    @Override protected void onMeasure(int width, int height) {
        for (int n = 0; n < row.getChildCount(); n++) {
            ViewGroup.LayoutParams page = row.getChildAt(n).getLayoutParams();
            page.width = MeasureSpec.getSize(width);
        }
        super.onMeasure(width, height);
    }

    @Override protected void onLayout(boolean changed, int left, int top, int right, int bottom) {
        super.onLayout(changed, left, top, right, bottom);
        if (changed) scrollTo(open * getWidth(), 0);
    }

    @Override protected void onScrollChanged(int x, int y, int oldX, int oldY) {
        super.onScrollChanged(x, y, oldX, oldY);
        tabs.invalidate();
    }

    @Override public boolean onInterceptTouchEvent(MotionEvent event) {
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN -> {
                downX = event.getX();
                downY = event.getY();
                if (turning != null && turning.isRunning()) {
                    turning.cancel(); // caught between two pages: the finger has it
                    super.onInterceptTouchEvent(event);
                    return true;
                }
            }
            case MotionEvent.ACTION_MOVE -> {
                if (Math.abs(event.getY() - downY) > Math.abs(event.getX() - downX)) return false; // the page's own scroll
            }
            default -> { }
        }
        return super.onInterceptTouchEvent(event);
    }

    /** Turns the page after a flick or a drag over a third of it, and else goes back to it. */
    @Override public boolean onTouchEvent(MotionEvent event) {
        boolean taken = super.onTouchEvent(event);
        int action = event.getActionMasked();
        if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
            float moved = downX - event.getX();
            boolean quick = event.getEventTime() - event.getDownTime() < FLICK;
            boolean far = Math.abs(moved) > (quick ? Ui.dp(getContext(), 24) : getWidth() / 3f);
            turn(action == MotionEvent.ACTION_UP && far ? open + (moved > 0 ? 1 : -1) : open);
        }
        return taken;
    }

    @Override public void fling(int velocity) {
        // The pages turn one at a time: see onTouchEvent.
    }
}
