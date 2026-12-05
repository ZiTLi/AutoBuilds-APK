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
 * A small version pill on the edge of every screen of the app. It is yellow ("Checking…")
 * while the feed is asked, then green with the version when this build is the newest, red
 * when an update is published, orange with the reason ("No internet", "Error 404") when the
 * check failed. A tap opens the update screen, or checks again on an error. It can be dragged
 * up and down the right edge; the position is remembered. Updater hides it after a while.
 */
final class VersionChip {
    enum State { UNKNOWN, CHECKING, LATEST, OUTDATED, ERROR, DOWNLOADING, READY, INSTALLING, UPDATED }

    private static final String KEY_POSITION = "chip_position"; // 0..1 of the screen height

    private final Updater updater;
    private final SharedPreferences prefs;
    private final TextView view;
    private final GradientDrawable background = new GradientDrawable();
    private WeakReference<Activity> host = new WeakReference<>(null);
    private State state = State.UNKNOWN;
    private String error = "";
    private int dots;
    /** Hidden while the app shows something full screen (a video): checked every second. */
    private final Runnable fullscreenWatch = new Runnable() {
        @Override
        public void run() {
            View decor = (View) view.getParent();
            if (decor == null) return;
            int visibility = isFullscreen(decor) ? View.GONE : View.VISIBLE;
            if (view.getVisibility() != visibility) view.setVisibility(visibility);
            view.postDelayed(this, 1000);
        }
    };
    private final Runnable animate = new Runnable() {
        @Override
        public void run() {
            if (state != State.CHECKING) return;
            dots = (dots + 1) % 4;
            render();
            view.postDelayed(this, 400);
        }
    };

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
        // A tap, and TalkBack's double tap, go through the click listener.
        view.setOnClickListener(v -> updater.onChipTap());
        render();
    }

    void setState(State state, String error) {
        this.state = state;
        this.error = error == null ? "" : error;
        view.removeCallbacks(animate);
        render();
        if (state == State.CHECKING) view.postDelayed(animate, 400);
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
            view.removeCallbacks(fullscreenWatch);
            view.post(fullscreenWatch);
            if (state == State.CHECKING) {
                view.removeCallbacks(animate);
                view.postDelayed(animate, 400);
            }
            Log.i(Updater.TAG, "Version chip shown on " + activity.getClass().getName());
        } catch (Throwable t) {
            Log.e(Updater.TAG, "Cannot show the version chip on " + activity.getClass().getName(), t);
        }
    }

    @SuppressWarnings("deprecation")
    private static boolean isFullscreen(View decor) {
        try {
            if (android.os.Build.VERSION.SDK_INT >= 30) {
                android.view.WindowInsets insets = decor.getRootWindowInsets();
                return insets != null && !insets.isVisible(android.view.WindowInsets.Type.statusBars());
            }
            return (decor.getWindowSystemUiVisibility() & View.SYSTEM_UI_FLAG_FULLSCREEN) != 0;
        } catch (Throwable t) {
            return false;
        }
    }

    void detach() {
        view.removeCallbacks(fullscreenWatch);
        ViewGroup parent = (ViewGroup) view.getParent();
        if (parent != null) parent.removeView(view);
        host = new WeakReference<>(null);
    }

    private void render() {
        String[] parts = Versions.split(updater.installedVersionName());
        String label = !parts[1].isEmpty() ? "v" + parts[1] : parts[0];
        // Follows the phone's dark or light theme (Updater re-renders on a change).
        boolean night = Updater.systemNight();
        String fg, bg;
        boolean arrow = false;
        switch (state) {
            case CHECKING:
                fg = night ? "#F2CC60" : "#7D4E00";
                bg = night ? "#E64D3B0A" : "#F2FFF8C5";
                label = updater.text("Проверка", "Checking") + "...".substring(0, dots) + "   ".substring(dots);
                break;
            case ERROR:
                fg = night ? "#FFB86B" : "#953800";
                bg = night ? "#E65A3210" : "#F2FFF1E5";
                label = "⟳ " + (error.isEmpty() ? updater.text("Ошибка", "Error") : error);
                break;
            case DOWNLOADING:
                fg = night ? "#9CC3FF" : "#0550AE";
                bg = night ? "#E61F3550" : "#F2DDF4FF";
                label = "⬇ " + error;
                break;
            case READY:
                fg = night ? "#7EE2A8" : "#116329";
                bg = night ? "#E6123D27" : "#F2DAFBE1";
                label = "⬇ " + updater.text("Установить", "Install") + (error.isEmpty() ? "" : " " + error);
                break;
            case INSTALLING:
                fg = night ? "#9CC3FF" : "#0550AE";
                bg = night ? "#E61F3550" : "#F2DDF4FF";
                label = updater.text("Установка…", "Installing…");
                break;
            case UPDATED:
                fg = night ? "#7EE2A8" : "#116329";
                bg = night ? "#E6123D27" : "#F2DAFBE1";
                label = updater.text("✓ Обновлено до ", "✓ Updated to ") + error;
                break;
            case LATEST:
                fg = night ? "#7EE2A8" : "#116329";
                bg = night ? "#E6123D27" : "#F2DAFBE1";
                break;
            case OUTDATED:
                fg = night ? "#FFB4AB" : "#82071E";
                bg = night ? "#E65C1A16" : "#F2FFEBE9";
                // The published version (the installed one is on the screen).
                label = "↑ " + (error.isEmpty() ? label : error);
                arrow = true;
                break;
            default:
                fg = night ? "#C9D1D9" : "#1F2328";
                bg = night ? "#E630363D" : "#F2EAEEF2";
        }
        if (label.isEmpty()) label = "AutoBuilds";
        if (arrow) {
            // A green arrow on the red chip: an update is out.
            android.text.SpannableString text = new android.text.SpannableString(label);
            text.setSpan(new android.text.style.ForegroundColorSpan(Color.parseColor(night ? "#3FB950" : "#1A7F37")),
                    0, 1, android.text.Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            text.setSpan(new android.text.style.StyleSpan(Typeface.BOLD),
                    0, 1, android.text.Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            view.setText(text);
        } else {
            view.setText(label);
        }
        // TalkBack reads what the chip says now, not a fixed name.
        view.setContentDescription("AutoBuilds: " + label.trim());
        int fgColor = Color.parseColor(fg);
        view.setTextColor(fgColor);
        background.setColor(Color.parseColor(bg));
        background.setStroke(dp(1), fgColor & 0x66FFFFFF);
    }

    /** The phone switched between dark and light: draw the chip again. */
    void refreshTheme() {
        render();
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
                        v.performClick(); // the click listener acts, as for TalkBack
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
