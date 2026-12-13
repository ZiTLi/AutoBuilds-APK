package app.autobuilds.updater;

import android.app.Activity;
import android.app.Dialog;
import android.content.Context;
import android.content.Intent;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.ColorFilter;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.text.TextUtils;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.lang.ref.WeakReference;
import java.util.ArrayList;
import java.util.List;

/**
 * The "About this build" screen: app name and icon, the installed version with its channel,
 * the available update with an Update button and download progress, links to the release, and
 * a Close button.
 *
 * It is a full-screen dialog over the current activity. Dialogs are plain windows, so it looks
 * the same whatever toolkit (Views, Compose, Flutter...) the app draws its own screens with, and
 * the app's manifest needs no extra activity.
 */
final class UpdateScreen {
    // Colours of the phone's theme, dark (GitHub dark) or light (GitHub light): see palette().
    private int BG, CARD, DIVIDER, TEXT, MUTED, ACCENT, BUTTON, ERROR, ON_ACCENT;
    private boolean night = true;

    /** Picks the colours for the phone's current dark or light theme. */
    private void palette() {
        night = Updater.systemNight();
        BG = Color.parseColor(night ? "#0D1117" : "#FFFFFF");
        CARD = Color.parseColor(night ? "#161B22" : "#F6F8FA");
        DIVIDER = Color.parseColor(night ? "#30363D" : "#D0D7DE");
        TEXT = Color.parseColor(night ? "#E6EDF3" : "#1F2328");
        MUTED = Color.parseColor(night ? "#9DA7B3" : "#59636E");
        ACCENT = Color.parseColor(night ? "#9CC3FF" : "#0969DA");
        BUTTON = Color.parseColor(night ? "#2D4A63" : "#DDF4FF");
        ERROR = Color.parseColor(night ? "#FF9B8F" : "#CF222E");
        ON_ACCENT = Color.parseColor(night ? "#0D1117" : "#FFFFFF");
    }

    enum Mode { AVAILABLE, PROGRESS, MESSAGE }

    private final Updater updater;
    private WeakReference<Activity> host = new WeakReference<>(null);
    private Dialog dialog;
    private boolean patchesOpen; // the "Patch status" page instead of the main one

    // What the screen shows; kept here so a new dialog (another activity) shows the same state.
    private Mode mode = Mode.AVAILABLE;
    private Updater.Release release;
    private Updater.Release builtFor; // the feed entry the header and links were built from
    private String message = "";
    private String action;
    private int percent = -1;

    // Views of the current dialog.
    private TextView statusText;
    private TextView actionButton;
    private ProgressBar progress;

    UpdateScreen(Updater updater) {
        this.updater = updater;
        palette();
    }

    /** The phone switched between dark and light: show the open screen again in the new colours. */
    void refreshTheme() {
        Activity activity = host.get();
        if (dialog != null && activity != null && !activity.isFinishing() && Updater.systemNight() != night) {
            attach(activity);
        }
    }

    boolean isOn(Activity activity) {
        return dialog != null && dialog.isShowing() && host.get() == activity;
    }

    void attach(Activity activity) {
        try {
            detach();
            palette();
            Dialog d = new Dialog(activity, night ? android.R.style.Theme_DeviceDefault_NoActionBar
                    : android.R.style.Theme_DeviceDefault_Light_NoActionBar);
            d.requestWindowFeature(Window.FEATURE_NO_TITLE);
            d.setContentView(build(d.getContext()));
            d.setCancelable(true);
            // Back minimizes the screen like the Minimize button; dismissing it because
            // the activity went away does not.
            d.setOnCancelListener(x -> updater.onMinimize());
            // Back on the "Patch status" page returns to the main page.
            d.setOnKeyListener((di, key, event) -> {
                if (key != KeyEvent.KEYCODE_BACK || !patchesOpen) return false;
                if (event.getAction() == KeyEvent.ACTION_UP) showPatches(false);
                return true;
            });
            Window w = d.getWindow();
            if (w != null) {
                w.setBackgroundDrawable(new ColorDrawable(BG));
                w.setLayout(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
                if (Build.VERSION.SDK_INT >= 21) {
                    w.setStatusBarColor(BG);
                    w.setNavigationBarColor(BG);
                }
                if (Build.VERSION.SDK_INT >= 23) {
                    // Light status bar icons on the dark background, dark ones on the light.
                    View decor = w.getDecorView();
                    int light = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
                            | (Build.VERSION.SDK_INT >= 26 ? 0x10 /* LIGHT_NAVIGATION_BAR */ : 0);
                    int flags = decor.getSystemUiVisibility();
                    decor.setSystemUiVisibility(night ? flags & ~light : flags | light);
                }
            }
            dialog = d;
            host = new WeakReference<>(activity);
            render();
            d.show();
            Log.i(Updater.TAG, "Update screen shown on " + activity.getClass().getName());
        } catch (Throwable t) {
            dialog = null;
            Log.e(Updater.TAG, "Cannot show the update screen on " + activity.getClass().getName(), t);
        }
    }

    void detach() {
        Dialog d = dialog;
        dialog = null;
        patchesOpen = false;
        statusText = null;
        actionButton = null;
        progress = null;
        host = new WeakReference<>(null);
        if (d != null) {
            try {
                d.setOnCancelListener(null);
                d.dismiss();
            } catch (Throwable ignored) {
                // The activity window is already gone.
            }
        }
    }

    void showAvailable(Updater.Release release) {
        this.release = release;
        mode = Mode.AVAILABLE;
        if (dialog != null && builtFor != updater.latest()) {
            // The header and the links come from the feed: build them again.
            builtFor = updater.latest();
            dialog.setContentView(patchesOpen ? patchesPage(dialog.getContext()) : build(dialog.getContext()));
        }
        render();
    }

    void showProgress(String message, int percent) {
        mode = Mode.PROGRESS;
        this.message = message;
        this.percent = percent;
        render();
    }

    void showMessage(String message, String action) {
        mode = Mode.MESSAGE;
        this.message = message;
        this.action = action;
        render();
    }

    // ---------------------------------------------------------------- layout

    private View build(Context c) {
        builtFor = updater.latest();
        FrameLayout root = new FrameLayout(c);
        root.setBackgroundColor(BG);

        ScrollView scroll = new ScrollView(c);
        scroll.setFillViewport(true);
        scroll.setVerticalScrollBarEnabled(false);
        LinearLayout content = new LinearLayout(c);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(16), dp(48), dp(16), dp(96));
        scroll.addView(content, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(scroll, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        content.addView(header(c));
        content.addView(versionCard(c), margins(0, dp(24), 0, 0));
        if (builtFor != null && !builtFor.patches.isEmpty()) {
            content.addView(patchStatusRow(c), margins(0, dp(12), 0, 0));
        }

        // Shown only while the permission is missing: nothing asks for it on its own.
        if (!updater.canInstallPackages()) {
            content.addView(sectionTitle(c, updater.text("Проверка разрешений", "Permission check")),
                    margins(0, dp(28), 0, dp(10)));
            content.addView(permissionCard(c));
        }

        content.addView(sectionTitle(c, updater.text("Проверять обновления", "Check for updates")),
                margins(0, dp(28), 0, dp(10)));
        content.addView(modeSelector(c));

        List<String[]> links = links();
        if (!links.isEmpty()) {
            content.addView(sectionTitle(c, updater.text("Ссылки", "Links")), margins(0, dp(28), 0, dp(10)));
            // Two tiles per row; an odd last one fills its row.
            for (int i = 0; i < links.size(); i += 2) {
                LinearLayout row = new LinearLayout(c);
                row.setOrientation(LinearLayout.HORIZONTAL);
                row.addView(linkTile(c, links.get(i)), weight(i + 1 < links.size() ? dp(4) : 0));
                if (i + 1 < links.size()) {
                    LinearLayout.LayoutParams p = weight(0);
                    p.leftMargin = dp(4);
                    row.addView(linkTile(c, links.get(i + 1)), p);
                }
                content.addView(row, margins(0, 0, 0, dp(8)));
            }
        }

        // "Minimize" keeps the version chip (its timer starts again); "Close" removes both.
        LinearLayout bottom = new LinearLayout(c);
        bottom.setOrientation(LinearLayout.HORIZONTAL);
        TextView minimize = bottomButton(c, updater.text("Свернуть", "Minimize"), false);
        minimize.setOnClickListener(v -> updater.onMinimize());
        bottom.addView(minimize, weight(dp(5)));
        TextView close = bottomButton(c, updater.text("Закрыть", "Close"), true);
        close.setOnClickListener(v -> updater.onClose());
        LinearLayout.LayoutParams closeWeight = weight(0);
        closeWeight.leftMargin = dp(5);
        bottom.addView(close, closeWeight);
        FrameLayout.LayoutParams bottomParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM);
        bottomParams.setMargins(dp(16), 0, dp(16), dp(16));
        root.addView(bottom, bottomParams);

        // Keep the content clear of the status and navigation bars, edge-to-edge or not.
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        return root;
    }

    // ---------------------------------------------------------------- patch status

    /** Switches the dialog between the main page and the "Patch status" page. */
    private void showPatches(boolean open) {
        if (dialog == null) return;
        patchesOpen = open;
        Context c = dialog.getContext();
        if (open) {
            // The main page's views are gone while the other page is shown.
            statusText = null;
            actionButton = null;
            progress = null;
            dialog.setContentView(patchesPage(c));
        } else {
            dialog.setContentView(build(c));
            render();
        }
    }

    private static int count(List<Updater.Patch> patches, String status) {
        int n = 0;
        for (Updater.Patch p : patches) if (status.equals(p.status)) n++;
        return n;
    }

    /** "included 115, skipped 1, off 8": the same summary as the site's Patches section. */
    private String patchSummary(List<Updater.Patch> patches) {
        int on = count(patches, "on"), skipped = count(patches, "skipped"), off = count(patches, "off");
        return updater.text("включено ", "") + on + updater.text("", " on")
                + (skipped > 0 ? updater.text(", пропущено ", ", ") + skipped + updater.text("", " skipped") : "")
                + (off > 0 ? updater.text(", выключено ", ", ") + off + updater.text("", " off") : "");
    }

    /** Card on the main page: opens the "Patch status" page. */
    private View patchStatusRow(Context c) {
        LinearLayout row = new LinearLayout(c);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(dp(18), dp(14), dp(14), dp(14));
        row.setBackground(rounded(CARD, dp(20)));
        LinearLayout labels = new LinearLayout(c);
        labels.setOrientation(LinearLayout.VERTICAL);
        labels.addView(text(c, updater.text("Статус патчей", "Patch status"), 16, TEXT, true));
        TextView summary = text(c, patchSummary(builtFor.patches), 13, MUTED, false);
        labels.addView(summary);
        row.addView(labels, weight(dp(8)));
        row.addView(text(c, "›", 24, MUTED, false));
        row.setClickable(true);
        row.setOnClickListener(v -> showPatches(true));
        return row;
    }

    /** Patches of the latest build: three collapsed groups, a tap on a name shows its description. */
    private View patchesPage(Context c) {
        List<Updater.Patch> patches = builtFor != null ? builtFor.patches : new ArrayList<Updater.Patch>();
        FrameLayout root = new FrameLayout(c);
        root.setBackgroundColor(BG);
        ScrollView scroll = new ScrollView(c);
        scroll.setVerticalScrollBarEnabled(false);
        LinearLayout content = new LinearLayout(c);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(16), dp(16), dp(16), dp(32));
        scroll.addView(content, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(scroll, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        TextView back = text(c, "←  " + updater.text("Статус патчей", "Patch status"), 22, TEXT, true);
        back.setPadding(dp(4), dp(16), dp(4), dp(16));
        back.setClickable(true);
        back.setOnClickListener(v -> showPatches(false));
        content.addView(back);
        TextView summary = text(c, patchSummary(patches), 14, MUTED, false);
        summary.setPadding(dp(8), 0, 0, dp(12));
        content.addView(summary);
        if (builtFor != null && updater.updateAvailable()) {
            TextView note = text(c, updater.text("Патчи последней сборки ", "Patches of the latest build ")
                    + builtFor.versionName(), 13, MUTED, false);
            note.setPadding(dp(8), 0, 0, dp(12));
            content.addView(note);
        }

        String[][] groups = {
                {"on", updater.text("Включены", "On")},
                {"skipped", updater.text("Пропущены", "Skipped")},
                {"off", updater.text("Выключены", "Off")}};
        for (String[] g : groups) {
            int n = count(patches, g[0]);
            if (n == 0) continue;
            content.addView(patchGroup(c, patches, g[0], g[1], n), margins(0, 0, 0, dp(12)));
        }

        root.setOnApplyWindowInsetsListener((v, insets) -> {
            v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        return root;
    }

    /** A collapsed card "Name  N  ▸" that lists its patches when tapped. */
    private View patchGroup(Context c, List<Updater.Patch> patches, String status, String title, int n) {
        LinearLayout card = new LinearLayout(c);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(rounded(CARD, dp(20)));

        TextView head = text(c, "", 16, TEXT, true);
        head.setPadding(dp(18), dp(16), dp(18), dp(16));
        head.setClickable(true);
        card.addView(head);

        LinearLayout list = new LinearLayout(c);
        list.setOrientation(LinearLayout.VERTICAL);
        list.setVisibility(View.GONE);
        if ("skipped".equals(status)) {
            TextView hint = text(c, updater.text(
                    "Включены, но в эту сборку не попали: не подошли к версии приложения или не применились.",
                    "On, but not in this build: they did not fit this app version or failed to apply."),
                    13, MUTED, false);
            hint.setPadding(dp(18), 0, dp(18), dp(8));
            list.addView(hint);
        }
        for (Updater.Patch p : patches) {
            if (status.equals(p.status)) list.addView(patchItem(c, p));
        }
        card.addView(list);

        Runnable setHead = () -> head.setText(title + "  ·  " + n + "   "
                + (list.getVisibility() == View.VISIBLE ? "▾" : "▸"));
        setHead.run();
        head.setOnClickListener(v -> {
            list.setVisibility(list.getVisibility() == View.VISIBLE ? View.GONE : View.VISIBLE);
            setHead.run();
        });
        return card;
    }

    /** One patch: its name, and its description below once the name is tapped. */
    private View patchItem(Context c, Updater.Patch p) {
        LinearLayout item = new LinearLayout(c);
        item.setOrientation(LinearLayout.VERTICAL);
        View divider = new View(c);
        divider.setBackgroundColor(DIVIDER);
        item.addView(divider, margins(dp(18), 0, dp(18), 0, ViewGroup.LayoutParams.MATCH_PARENT, dp(1)));

        boolean hasDescription = !p.description.isEmpty();
        TextView name = text(c, "", 15, TEXT, false);
        name.setPadding(dp(18), dp(12), dp(18), dp(12));
        item.addView(name);
        TextView description = text(c, p.description, 13, MUTED, false);
        description.setPadding(dp(18), 0, dp(18), dp(12));
        description.setVisibility(View.GONE);
        item.addView(description);

        Runnable setName = () -> name.setText(p.name + (p.ours ? "  · AutoBuilds" : "")
                + (hasDescription ? "   " + (description.getVisibility() == View.VISIBLE ? "▾" : "▸") : ""));
        setName.run();
        if (hasDescription) {
            name.setClickable(true);
            name.setOnClickListener(v -> {
                description.setVisibility(description.getVisibility() == View.VISIBLE ? View.GONE : View.VISIBLE);
                setName.run();
            });
        }
        return item;
    }

    private TextView sectionTitle(Context c, String label) {
        TextView t = text(c, label, 16, MUTED, true);
        t.setPadding(dp(8), 0, 0, 0);
        return t;
    }

    private View permissionCard(Context c) {
        LinearLayout card = new LinearLayout(c);
        card.setOrientation(LinearLayout.HORIZONTAL);
        card.setGravity(Gravity.CENTER_VERTICAL);
        card.setPadding(dp(18), dp(14), dp(14), dp(14));
        card.setBackground(rounded(CARD, dp(20)));
        LinearLayout texts = new LinearLayout(c);
        texts.setOrientation(LinearLayout.VERTICAL);
        texts.addView(text(c, updater.text("Установка обновлений", "Installing updates"), 15, TEXT, true));
        TextView state = text(c, updater.text("Нет разрешения: приложение не сможет обновить себя",
                "Not allowed: the app cannot update itself"), 13, ERROR, false);
        state.setPadding(0, dp(2), 0, 0);
        texts.addView(state);
        card.addView(texts, weight(dp(10)));
        TextView allow = text(c, updater.text("Разрешить", "Allow"), 15, TEXT, true);
        allow.setGravity(Gravity.CENTER);
        allow.setMinHeight(dp(44));
        allow.setPadding(dp(18), dp(8), dp(18), dp(8));
        allow.setBackground(rounded(BUTTON, dp(22)));
        allow.setClickable(true);
        allow.setOnClickListener(v -> updater.requestInstallPermission(updater.updateAvailable()
                && mode == Mode.MESSAGE));
        card.addView(allow);
        return card;
    }

    /** Two pills: at every start / once a day. */
    private View modeSelector(Context c) {
        LinearLayout row = new LinearLayout(c);
        row.setOrientation(LinearLayout.HORIZONTAL);
        String current = updater.mode();
        String[][] modes = {
                {Updater.MODE_LAUNCH, updater.text("При каждом запуске", "At every start")},
                {Updater.MODE_DAILY, updater.text("Раз в день", "Once a day")},
        };
        for (int i = 0; i < modes.length; i++) {
            String[] m = modes[i];
            boolean on = m[0].equals(current);
            TextView pill = text(c, m[1], 14, on ? ON_ACCENT : TEXT, true);
            pill.setGravity(Gravity.CENTER);
            pill.setMinHeight(dp(48));
            pill.setPadding(dp(8), dp(6), dp(8), dp(6));
            GradientDrawable bg = rounded(on ? ACCENT : CARD, dp(24));
            if (!on) bg.setStroke(dp(1), DIVIDER);
            pill.setBackground(bg);
            pill.setClickable(true);
            pill.setOnClickListener(v -> {
                updater.setMode(m[0]);
                refresh();
            });
            LinearLayout.LayoutParams p = weight(i == 0 ? dp(4) : 0);
            if (i > 0) p.leftMargin = dp(4);
            row.addView(pill, p);
        }
        return row;
    }

    /** Builds the content again (the mode or the permission changed). */
    void refresh() {
        if (dialog == null) return;
        dialog.setContentView(build(dialog.getContext()));
        render();
    }

    private TextView bottomButton(Context c, String label, boolean filled) {
        TextView b = text(c, label, 16, filled ? TEXT : ACCENT, true);
        b.setGravity(Gravity.CENTER);
        b.setMinHeight(dp(56));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(filled ? CARD : BG);
        bg.setCornerRadius(dp(28));
        bg.setStroke(dp(1), filled ? DIVIDER : MUTED);
        b.setBackground(bg);
        b.setClickable(true);
        return b;
    }

    private View header(Context c) {
        LinearLayout row = new LinearLayout(c);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);

        FrameLayout iconBox = new FrameLayout(c);
        iconBox.setBackground(rounded(CARD, dp(20)));
        ImageView icon = new ImageView(c);
        try {
            icon.setImageDrawable(c.getPackageManager().getApplicationIcon(c.getPackageName()));
        } catch (Throwable ignored) {
        }
        iconBox.addView(icon, new FrameLayout.LayoutParams(dp(52), dp(52), Gravity.CENTER));
        row.addView(iconBox, new LinearLayout.LayoutParams(dp(72), dp(72)));

        LinearLayout names = new LinearLayout(c);
        names.setOrientation(LinearLayout.VERTICAL);
        names.setPadding(dp(16), 0, 0, 0);
        TextView name = text(c, appLabel(c), 26, TEXT, true);
        name.setMaxLines(2);
        name.setEllipsize(TextUtils.TruncateAt.END);
        names.addView(name);
        String source = builtFor == null ? "" : builtFor.source;
        names.addView(text(c, "AutoBuilds" + (source.isEmpty() ? "" : " · " + source), 15, MUTED, false));
        row.addView(names, weight(0));
        return row;
    }

    private View versionCard(Context c) {
        LinearLayout card = new LinearLayout(c);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(18), dp(16), dp(18), dp(16));
        card.setBackground(rounded(CARD, dp(20)));

        String installed = updater.installedVersionName();
        String[] parts = Versions.split(installed);

        LinearLayout top = new LinearLayout(c);
        top.setOrientation(LinearLayout.HORIZONTAL);
        top.setGravity(Gravity.CENTER_VERTICAL);
        top.addView(text(c, updater.text("Версия", "Version"), 14, MUTED, false), weight(0));
        boolean pre = isPrerelease(installed);
        // Red when an update is waiting, whatever the channel.
        boolean old = updater.updateAvailable();
        int badgeFg = Color.parseColor(old ? (night ? "#FFB4AB" : "#82071E")
                : pre ? (night ? "#F2CC60" : "#7D4E00") : (night ? "#7EE2A8" : "#116329"));
        int badgeBg = Color.parseColor(old ? (night ? "#5C1A16" : "#FFEBE9")
                : pre ? (night ? "#4D3B0A" : "#FFF8C5") : (night ? "#123D27" : "#DAFBE1"));
        TextView badge = text(c, pre ? "Pre-release" : "Release",
                13, badgeFg, true);
        badge.setPadding(dp(12), dp(4), dp(12), dp(4));
        badge.setBackground(rounded(badgeBg, dp(14)));
        top.addView(badge);
        card.addView(top);

        TextView version = text(c, parts[0].isEmpty() ? installed : parts[0], 26, TEXT, true);
        version.setPadding(0, dp(6), 0, 0);
        card.addView(version);
        if (!parts[1].isEmpty()) {
            card.addView(text(c, updater.text("Патчи v", "Patches v") + parts[1], 14, MUTED, false));
        }

        View divider = new View(c);
        divider.setBackgroundColor(DIVIDER);
        card.addView(divider, margins(0, dp(14), 0, dp(12), ViewGroup.LayoutParams.MATCH_PARENT, dp(1)));

        LinearLayout status = new LinearLayout(c);
        status.setOrientation(LinearLayout.HORIZONTAL);
        status.setGravity(Gravity.CENTER_VERTICAL);
        statusText = text(c, "", 14, ACCENT, true);
        status.addView(statusText, weight(dp(8)));

        actionButton = text(c, "", 15, TEXT, true);
        actionButton.setGravity(Gravity.CENTER);
        actionButton.setMinHeight(dp(44));
        actionButton.setPadding(dp(16), dp(8), dp(18), dp(8));
        actionButton.setBackground(rounded(BUTTON, dp(22)));
        Drawable download = new Icon(Icon.DOWNLOAD, TEXT, dp(18));
        actionButton.setCompoundDrawablesRelative(download, null, null, null);
        actionButton.setCompoundDrawablePadding(dp(8));
        actionButton.setClickable(true);
        actionButton.setFocusable(true);
        actionButton.setOnClickListener(v -> updater.onAction());
        // Where the button is, for logs and for UI tests of apps uiautomator cannot read.
        actionButton.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> {
            if (v.getVisibility() != View.VISIBLE || v.getWidth() == 0) return;
            int[] at = new int[2];
            v.getLocationOnScreen(at);
            Log.i(Updater.TAG, "Update button at " + (at[0] + v.getWidth() / 2) + "," + (at[1] + v.getHeight() / 2));
        });
        status.addView(actionButton);
        card.addView(status);

        progress = new ProgressBar(c, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);
        if (Build.VERSION.SDK_INT >= 21) {
            progress.setProgressTintList(ColorStateList.valueOf(ACCENT));
            progress.setIndeterminateTintList(ColorStateList.valueOf(ACCENT));
        }
        card.addView(progress, margins(0, dp(10), 0, 0, ViewGroup.LayoutParams.MATCH_PARENT, dp(6)));
        return card;
    }

    private View linkTile(Context c, String[] link) {
        TextView tile = text(c, link[0], 15, TEXT, true);
        tile.setGravity(Gravity.CENTER_VERTICAL);
        tile.setMinHeight(dp(56));
        tile.setSingleLine(true);
        tile.setEllipsize(TextUtils.TruncateAt.END);
        tile.setPadding(dp(16), dp(8), dp(12), dp(8));
        tile.setBackground(rounded(CARD, dp(18)));
        tile.setCompoundDrawablesRelative(new Icon(Integer.parseInt(link[2]), ACCENT, dp(22)), null, null, null);
        tile.setCompoundDrawablePadding(dp(14));
        tile.setClickable(true);
        tile.setOnClickListener(v -> open(v.getContext(), link[1]));
        return tile;
    }

    /** {label, url, icon} of the links this build can offer. */
    private List<String[]> links() {
        List<String[]> out = new ArrayList<>();
        Updater.Release feed = builtFor;
        String page = updater.feedPageUrl();
        if (feed == null) {
            if (!page.isEmpty()) out.add(new String[]{updater.text("Сайт", "Website"), page, String.valueOf(Icon.GLOBE)});
            return out;
        }
        String repo = repoUrl(feed.notesUrl);
        if (!feed.notesUrl.isEmpty()) {
            out.add(new String[]{updater.text("Релиз", "Release"), feed.notesUrl, String.valueOf(Icon.TAG)});
        }
        if (!repo.isEmpty()) {
            out.add(new String[]{"GitHub", repo, String.valueOf(Icon.CODE)});
        }
        if (!page.isEmpty()) {
            out.add(new String[]{updater.text("Сайт", "Website"), page, String.valueOf(Icon.GLOBE)});
        }
        if (!repo.isEmpty()) {
            out.add(new String[]{updater.text("Все сборки", "All builds"), repo + "/releases", String.valueOf(Icon.LIST)});
        }
        return out;
    }

    /** https://github.com/owner/repo of a release URL, or "". */
    private static String repoUrl(String releaseUrl) {
        int at = releaseUrl.indexOf("/releases");
        return releaseUrl.startsWith("https://github.com/") && at > 0 ? releaseUrl.substring(0, at) : "";
    }

    private void open(Context c, String url) {
        try {
            c.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (Throwable t) {
            Log.w(Updater.TAG, "Cannot open " + url + ": " + t);
        }
    }

    // ---------------------------------------------------------------- state -> views

    private void render() {
        if (statusText == null || actionButton == null || progress == null) return;
        switch (mode) {
            case AVAILABLE:
                String error = updater.checkError();
                statusText.setTextColor(release == null && !error.isEmpty() ? ERROR : ACCENT);
                if (release != null) {
                    String size = updater.updateSize();
                    statusText.setText(updater.text("Доступно обновление: ", "Update available: ") + shortVersion(release)
                            + (size.isEmpty() ? "" : " · " + size));
                } else if (!error.isEmpty()) {
                    statusText.setText(updater.text("Не удалось проверить: ", "Cannot check: ") + error);
                } else if (updater.latest() == null) {
                    statusText.setText(updater.text("Проверка обновлений…", "Checking for updates…"));
                } else {
                    statusText.setText(updater.text("Установлена последняя версия", "You have the latest version"));
                }
                actionButton.setText(release == null ? updater.text("Повторить", "Retry")
                        : updater.isReady() ? updater.text("Установить", "Install")
                        : updater.text("Обновление", "Update"));
                actionButton.setVisibility(release != null || !error.isEmpty() ? View.VISIBLE : View.GONE);
                actionButton.setCompoundDrawablesRelative(
                        release != null ? new Icon(Icon.DOWNLOAD, TEXT, dp(18)) : null, null, null, null);
                progress.setVisibility(View.GONE);
                break;
            case PROGRESS:
                statusText.setTextColor(ACCENT);
                statusText.setText(message);
                actionButton.setVisibility(View.GONE);
                progress.setVisibility(View.VISIBLE);
                progress.setIndeterminate(percent < 0);
                if (percent >= 0) progress.setProgress(percent);
                break;
            case MESSAGE:
                statusText.setTextColor(action == null ? ACCENT : ERROR);
                statusText.setText(message);
                actionButton.setText(action == null ? "" : action);
                actionButton.setVisibility(action == null ? View.GONE : View.VISIBLE);
                progress.setVisibility(View.GONE);
                break;
        }
    }

    /** "452.1.0 · v1.2.3" when only the patches changed, else the app version. */
    private String shortVersion(Updater.Release r) {
        String installedApp = Versions.split(updater.installedVersionName())[0];
        if (r.appVersion.equals(installedApp) && !r.patchVersion.isEmpty()) {
            return r.appVersion + " · v" + r.patchVersion;
        }
        return r.appVersion;
    }

    /**
     * The channel the feed names: "release" / "prerelease" (older feeds: "auto" / "dev").
     * Only a feed without a channel falls back to the version text.
     */
    private boolean isPrerelease(String installed) {
        String channel = builtFor == null ? "" : builtFor.channel.trim().toLowerCase();
        if (channel.equals("prerelease") || channel.equals("pre-release") || channel.equals("dev")
                || channel.contains("beta")) return true;
        if (channel.equals("release") || channel.equals("auto")) return false;
        if (channel.contains("pre")) return true;
        String v = installed.toLowerCase();
        return v.contains("dev") || v.contains("beta") || v.contains("alpha") || v.contains("-rc");
    }

    private static String appLabel(Context c) {
        try {
            CharSequence label = c.getPackageManager().getApplicationLabel(c.getApplicationInfo());
            if (label != null && label.length() > 0) return label.toString();
        } catch (Throwable ignored) {
        }
        return c.getPackageName();
    }

    // ---------------------------------------------------------------- helpers

    private TextView text(Context c, String value, int sp, int color, boolean bold) {
        TextView t = new TextView(c);
        t.setText(value);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(color);
        t.setAllCaps(false);
        if (bold) t.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return t;
    }

    private static GradientDrawable rounded(int color, int radius) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(radius);
        return d;
    }

    private static LinearLayout.LayoutParams weight(int rightMargin) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        p.rightMargin = rightMargin;
        return p;
    }

    private static LinearLayout.LayoutParams margins(int l, int t, int r, int b) {
        return margins(l, t, r, b, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
    }

    private static LinearLayout.LayoutParams margins(int l, int t, int r, int b, int w, int h) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(w, h);
        p.setMargins(l, t, r, b);
        return p;
    }

    private int dp(int value) {
        return Math.round(value * updater.app.getResources().getDisplayMetrics().density);
    }

    /** Small line icons drawn in code: the patch adds no resources to the app. */
    static final class Icon extends Drawable {
        static final int DOWNLOAD = 0, TAG = 1, CODE = 2, GLOBE = 3, LIST = 4;

        private final int kind;
        private final int size;
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);

        Icon(int kind, int color, int size) {
            this.kind = kind;
            this.size = size;
            paint.setColor(color);
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(size / 11f);
            paint.setStrokeCap(Paint.Cap.ROUND);
            paint.setStrokeJoin(Paint.Join.ROUND);
            setBounds(0, 0, size, size);
        }

        @Override
        public void draw(Canvas canvas) {
            float s = size;
            float x = getBounds().left, y = getBounds().top;
            canvas.save();
            canvas.translate(x, y);
            Path p = new Path();
            switch (kind) {
                case DOWNLOAD:
                    p.moveTo(s * .5f, s * .12f); p.lineTo(s * .5f, s * .62f);
                    p.moveTo(s * .3f, s * .43f); p.lineTo(s * .5f, s * .63f); p.lineTo(s * .7f, s * .43f);
                    p.moveTo(s * .15f, s * .7f); p.lineTo(s * .15f, s * .86f);
                    p.lineTo(s * .85f, s * .86f); p.lineTo(s * .85f, s * .7f);
                    break;
                case TAG:
                    p.moveTo(s * .12f, s * .14f); p.lineTo(s * .5f, s * .14f); p.lineTo(s * .88f, s * .52f);
                    p.lineTo(s * .52f, s * .88f); p.lineTo(s * .12f, s * .5f); p.close();
                    p.addCircle(s * .32f, s * .34f, s * .06f, Path.Direction.CW);
                    break;
                case CODE:
                    p.moveTo(s * .34f, s * .24f); p.lineTo(s * .08f, s * .5f); p.lineTo(s * .34f, s * .76f);
                    p.moveTo(s * .66f, s * .24f); p.lineTo(s * .92f, s * .5f); p.lineTo(s * .66f, s * .76f);
                    break;
                case GLOBE:
                    p.addCircle(s * .5f, s * .5f, s * .4f, Path.Direction.CW);
                    p.addOval(new RectF(s * .32f, s * .1f, s * .68f, s * .9f), Path.Direction.CW);
                    p.moveTo(s * .1f, s * .5f); p.lineTo(s * .9f, s * .5f);
                    break;
                default: // LIST
                    for (float row : new float[]{.25f, .5f, .75f}) {
                        p.moveTo(s * .14f, s * row); p.lineTo(s * .18f, s * row);
                        p.moveTo(s * .34f, s * row); p.lineTo(s * .88f, s * row);
                    }
                    break;
            }
            canvas.drawPath(p, paint);
            canvas.restore();
        }

        @Override
        public int getIntrinsicWidth() {
            return size;
        }

        @Override
        public int getIntrinsicHeight() {
            return size;
        }

        @Override
        public void setAlpha(int alpha) {
            paint.setAlpha(alpha);
        }

        @Override
        public void setColorFilter(ColorFilter filter) {
            paint.setColorFilter(filter);
        }

        @Override
        public int getOpacity() {
            return PixelFormat.TRANSLUCENT;
        }
    }
}
