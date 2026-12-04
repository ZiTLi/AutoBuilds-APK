package app.autobuilds.updater;

import android.app.Activity;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

import java.lang.ref.WeakReference;

/**
 * The update banner: a card drawn over the bottom of the current screen. It is added to the
 * window's decor view, which every activity has, so it works whatever UI toolkit the app uses.
 */
final class Banner {
    private final Updater updater;
    private final FrameLayout container;
    private final TextView title;
    private final TextView subtitle;
    private final ProgressBar progress;
    private final TextView laterButton;
    private final TextView actionButton;
    private WeakReference<Activity> host = new WeakReference<>(null);

    Banner(Updater updater) {
        this.updater = updater;
        android.content.Context c = updater.app;

        LinearLayout card = new LinearLayout(c);
        card.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(16);
        card.setPadding(pad, dp(14), pad, dp(10));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.parseColor("#F21F2430"));
        bg.setCornerRadius(dp(16));
        card.setBackground(bg);
        card.setElevation(dp(8));
        card.setClickable(true); // do not pass touches to the app under the card

        title = new TextView(c);
        title.setTextColor(Color.WHITE);
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        card.addView(title);

        subtitle = new TextView(c);
        subtitle.setTextColor(Color.parseColor("#C9D1D9"));
        subtitle.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        subtitle.setPadding(0, dp(2), 0, 0);
        card.addView(subtitle);

        progress = new ProgressBar(c, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);
        progress.setVisibility(View.GONE);
        LinearLayout.LayoutParams progressParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(6));
        progressParams.topMargin = dp(8);
        card.addView(progress, progressParams);

        LinearLayout buttons = new LinearLayout(c);
        buttons.setOrientation(LinearLayout.HORIZONTAL);
        buttons.setGravity(Gravity.END);
        LinearLayout.LayoutParams buttonsParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        buttonsParams.topMargin = dp(6);
        card.addView(buttons, buttonsParams);

        laterButton = button(c, updater.text("Позже", "Later"), false);
        laterButton.setOnClickListener(v -> updater.onLater());
        buttons.addView(laterButton);

        actionButton = button(c, updater.text("Обновить", "Update"), true);
        actionButton.setOnClickListener(v -> updater.onUpdate());
        // Where the button is, for logs and for UI tests of apps uiautomator cannot read.
        actionButton.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> {
            if (v.getVisibility() != View.VISIBLE || v.getWidth() == 0) return;
            int[] at = new int[2];
            v.getLocationOnScreen(at);
            Log.i(Updater.TAG, "Banner button at " + (at[0] + v.getWidth() / 2) + "," + (at[1] + v.getHeight() / 2));
        });
        LinearLayout.LayoutParams actionParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        actionParams.leftMargin = dp(8);
        buttons.addView(actionButton, actionParams);

        container = new FrameLayout(c);
        FrameLayout.LayoutParams cardParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM);
        container.addView(card, cardParams);
        container.setTag("autobuilds-updater-banner");
    }

    private TextView button(android.content.Context c, String label, boolean primary) {
        TextView b = new TextView(c);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setGravity(Gravity.CENTER);
        b.setMinHeight(dp(40));
        b.setPadding(dp(16), dp(8), dp(16), dp(8));
        GradientDrawable bg = new GradientDrawable();
        bg.setCornerRadius(dp(20));
        if (primary) {
            bg.setColor(Color.parseColor("#2F81F7"));
            b.setTextColor(Color.WHITE);
        } else {
            bg.setColor(Color.TRANSPARENT);
            b.setTextColor(Color.parseColor("#9CC3FF"));
        }
        b.setBackground(bg);
        b.setClickable(true);
        b.setFocusable(true);
        return b;
    }

    private int dp(int value) {
        return Math.round(value * updater.app.getResources().getDisplayMetrics().density);
    }

    boolean isOn(Activity activity) {
        return host.get() == activity && container.getParent() != null;
    }

    void attach(Activity activity) {
        try {
            detach();
            ViewGroup decor = (ViewGroup) activity.getWindow().getDecorView();
            FrameLayout.LayoutParams params = new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT,
                    Gravity.BOTTOM);
            int margin = dp(12);
            params.setMargins(margin, margin, margin, margin + bottomInset(decor));
            decor.addView(container, params);
            container.bringToFront();
            container.setTranslationZ(dp(24));
            host = new WeakReference<>(activity);
            Log.i(Updater.TAG, "Banner shown on " + activity.getClass().getName());
        } catch (Throwable t) {
            Log.e(Updater.TAG, "Cannot show the banner on " + activity.getClass().getName(), t);
        }
    }

    private int bottomInset(View decor) {
        if (Build.VERSION.SDK_INT >= 23) {
            WindowInsets insets = decor.getRootWindowInsets();
            if (insets != null) return insets.getSystemWindowInsetBottom();
        }
        int id = updater.app.getResources().getIdentifier("navigation_bar_height", "dimen", "android");
        return id > 0 ? updater.app.getResources().getDimensionPixelSize(id) : 0;
    }

    void detach() {
        ViewGroup parent = (ViewGroup) container.getParent();
        if (parent != null) parent.removeView(container);
        host = new WeakReference<>(null);
    }

    void showAvailable(Updater.Release release) {
        title.setText(updater.text("Доступно обновление", "Update available"));
        String patch = release.patchVersion.isEmpty() ? "" : updater.text(" · патч ", " · patch ") + release.patchVersion;
        subtitle.setText(updater.text("Версия ", "Version ") + release.appVersion + patch);
        progress.setVisibility(View.GONE);
        laterButton.setVisibility(View.VISIBLE);
        actionButton.setVisibility(View.VISIBLE);
        actionButton.setText(updater.text("Обновить", "Update"));
    }

    void showProgress(String message, int percent) {
        title.setText(updater.text("Обновление", "Updating"));
        subtitle.setText(message);
        progress.setVisibility(View.VISIBLE);
        progress.setIndeterminate(percent < 0);
        if (percent >= 0) progress.setProgress(percent);
        laterButton.setVisibility(View.GONE);
        actionButton.setVisibility(View.GONE);
    }

    void showMessage(String message, String action) {
        title.setText(updater.text("Обновление", "Update"));
        subtitle.setText(message);
        progress.setVisibility(View.GONE);
        laterButton.setVisibility(View.VISIBLE);
        actionButton.setVisibility(action == null ? View.GONE : View.VISIBLE);
        if (action != null) actionButton.setText(action);
    }
}
