package app.autobuilds.updater;

import android.app.Activity;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.TextView;

import java.lang.ref.WeakReference;

/**
 * A small version pill on the edge of every screen of the app: green when this build is the
 * newest one, red when an update is published, grey until the first check. A tap opens the
 * update screen. It can be dragged up and down the right edge, so it never stays over a button
 * of the app; the position is remembered.
 */
final class VersionChip {
    enum State { UNKNOWN, LATEST, OUTDATED }

    private static final String KEY_POSITION = "chip_position"; // 0..1 of the screen height

    private final Updater updater;
    private final SharedPreferences prefs;
    private final TextView view;
    private final GradientDrawable background = new GradientDrawable();
    private WeakReference<Activity> host = new WeakReference<>(null);
    private State state = State.UNKNOWN;

    VersionChip(Updater updater, SharedPreferences prefs) {
        this.updater = updater;
        this.prefs = prefs;
        view = new TextView(updater.app);
        view.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        view.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        view.setPadding(dp(10), dp(4), dp(10), dp(4));
        view.setSingleLine(true);
        view.setGravity(Gravity.CENTER);
        background.setCornerRadius(dp(14));
        view.setBackground(background);
        view.setElevation(dp(4));
        view.setTag("autobuilds-updater-chip");
        view.setContentDescription("AutoBuilds version");
        view.setOnTouchListener(new Drag());
        render();
    }

    void setState(State state) {
        this.state = state;
        render();
    }

    boolean isOn(Activity activity) {
        return host.get() == activity && view.getParent() != null;
    }

    void attach(Activity activity) {
        try {
            detach();
            ViewGroup decor = (ViewGroup) activity.getWindow().getDecorView();
            FrameLayout.LayoutParams params = new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT,
                    Gravity.TOP | Gravity.END);
            params.rightMargin = dp(6);
            decor.addView(view, params);
            view.bringToFront();
            view.setTranslationZ(dp(24));
            host = new WeakReference<>(activity);
            decor.post(this::place);
            Log.i(Updater.TAG, "Version chip shown on " + activity.getClass().getName());
        } catch (Throwable t) {
            Log.e(Updater.TAG, "Cannot show the version chip on " + activity.getClass().getName(), t);
        }
    }

    void detach() {
        ViewGroup parent = (ViewGroup) view.getParent();
        if (parent != null) parent.removeView(view);
        host = new WeakReference<>(null);
    }

    private void render() {
        String[] parts = Versions.split(updater.installedVersionName());
        String label = !parts[1].isEmpty() ? "v" + parts[1] : parts[0];
        int fg, bg;
        switch (state) {
            case LATEST:
                fg = Color.parseColor("#7EE2A8");
                bg = Color.parseColor("#E6123D27");
                break;
            case OUTDATED:
                fg = Color.parseColor("#FFB4AB");
                bg = Color.parseColor("#E65C1A16");
                label = "↑ " + label;
                break;
            default:
                fg = Color.parseColor("#C9D1D9");
                bg = Color.parseColor("#E630363D");
        }
        view.setText(label.isEmpty() ? "AutoBuilds" : label);
        view.setTextColor(fg);
        background.setColor(bg);
        background.setStroke(dp(1), fg & 0x66FFFFFF);
    }

    /** Puts the chip at the remembered height, inside the parent. */
    private void place() {
        View parent = (View) view.getParent();
        if (parent == null || parent.getHeight() == 0) return;
        float fraction = prefs.getFloat(KEY_POSITION, 0.14f);
        int max = Math.max(0, parent.getHeight() - view.getHeight());
        view.setTranslationY(Math.max(dp(24), Math.min(max - dp(24), fraction * parent.getHeight())));
    }

    private int dp(int value) {
        return Math.round(value * updater.app.getResources().getDisplayMetrics().density);
    }

    /** A tap opens the update screen; a drag moves the chip along the edge. */
    private final class Drag implements View.OnTouchListener {
        private float downY, startTranslation;
        private boolean dragging;

        @Override
        public boolean onTouch(View v, MotionEvent e) {
            switch (e.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    downY = e.getRawY();
                    startTranslation = v.getTranslationY();
                    dragging = false;
                    v.setAlpha(0.85f);
                    return true;
                case MotionEvent.ACTION_MOVE:
                    float dy = e.getRawY() - downY;
                    if (!dragging && Math.abs(dy) > ViewConfiguration.get(v.getContext()).getScaledTouchSlop()) {
                        dragging = true;
                    }
                    if (dragging) {
                        View parent = (View) v.getParent();
                        int max = parent == null ? Integer.MAX_VALUE : parent.getHeight() - v.getHeight() - dp(24);
                        v.setTranslationY(Math.max(dp(24), Math.min(max, startTranslation + dy)));
                    }
                    return true;
                case MotionEvent.ACTION_UP:
                    v.setAlpha(1f);
                    if (dragging) {
                        View parent = (View) v.getParent();
                        if (parent != null && parent.getHeight() > 0) {
                            prefs.edit().putFloat(KEY_POSITION, v.getTranslationY() / parent.getHeight()).apply();
                        }
                    } else {
                        v.performClick();
                        updater.openScreen();
                    }
                    return true;
                case MotionEvent.ACTION_CANCEL:
                    v.setAlpha(1f);
                    return true;
                default:
                    return false;
            }
        }
    }
}
