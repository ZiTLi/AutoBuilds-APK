package app.autobuilds.updater;

import android.app.Activity;
import android.app.Application;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.content.pm.ProviderInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.ref.WeakReference;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * Checks the update feed of this build, shows the update screen in the app when a newer build
 * is published, and installs it in place with PackageInstaller.
 *
 * Everything runs off the app's code: activity callbacks find the activity to show the screen on,
 * and a background thread does the network work. Any failure is logged and never thrown.
 */
final class Updater implements Application.ActivityLifecycleCallbacks {
    static final String TAG = "AutoBuildsUpdater";

    private static final String META_UPDATE_URL = "app.autobuilds.updater.UPDATE_URL";
    private static final String META_ARCH = "app.autobuilds.updater.ARCH";
    private static final String META_INTERVAL = "app.autobuilds.updater.CHECK_INTERVAL_MINUTES";
    private static final String META_CHIP = "app.autobuilds.updater.VERSION_CHIP";

    private static final String PREFS = "autobuilds_updater";
    private static final String KEY_LAST_CHECK = "last_check";
    private static final String KEY_PARTIAL_URL = "partial_url";
    private static final String KEY_READY_VERSION = "ready_version";
    private static final String KEY_CHECK_DAY = "check_day"; // local yyyyMMdd of the last good check
    private static final String KEY_MODE = "mode";
    private static final String KEY_UPDATING_TO = "updating_to"; // set just before an install
    static final String MODE_LAUNCH = "launch";
    static final String MODE_DAILY = "daily";
    private static final String KEY_FEED = "feed";
    private static final String KEY_DISMISSED_VERSION = "dismissed_version";
    private static final String KEY_DISMISSED_UNTIL = "dismissed_until";

    private static final long DISMISS_MS = 24L * 60 * 60 * 1000;
    // How long the version chip stays on screen after it shows a result (Дима's spec).
    private static final long CHIP_OUTDATED_MS = 2 * 60 * 1000;
    private static final long CHIP_LATEST_MS = 10 * 1000;
    private static final long CHIP_ERROR_MS = 60 * 1000;
    private static final int TIMEOUT_MS = 20000;
    /** Longest time to reach the server through all redirects, so a check never hangs for minutes. */
    private static final long OPEN_DEADLINE_MS = 45000;
    /** Tries of one download; each one continues the file where the previous stopped. */
    private static final int DOWNLOAD_ATTEMPTS = 4;
    private static final String APK_NAME = "autobuilds-update.apk";

    private static Updater instance;

    final Application app;
    final boolean russian;
    private final String updateUrl;
    private final String arch;
    private final long intervalMs;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final SharedPreferences prefs;
    private final String installAction;

    private WeakReference<Activity> resumed = new WeakReference<>(null);
    private UpdateScreen screen;
    private VersionChip chip;
    private final boolean showChip;
    private VersionChip.State chipState = VersionChip.State.UNKNOWN;
    private String chipError = "";
    private boolean chipHidden; // its timer ran out, until "Minimize" shows it again
    private boolean chipClosed; // "Close" pressed: no chip until the app restarts
    private final Runnable hideChip = () -> {
        chipHidden = true;
        if (chip != null) chip.detach();
        Log.i(TAG, "Version chip hidden by its timer");
    };
    /** Why the last check failed ("No internet", "Error 404"), or "". */
    private String checkError = "";

    /** The newer build to offer, or null. */
    private Release available;
    /** What the feed publishes now (newer or not), or null before the first answer. */
    private Release latest;
    private boolean checking;
    private boolean autoRetried;
    private boolean checkedThisProcess;
    private boolean busy; // downloading or installing
    private boolean waitingForInstallPermission; // sent to the system settings from the screen
    private boolean updateAfterPermission;       // ...after Update was pressed
    private boolean screenOpen;   // the screen is wanted: brought back after rotation or another activity
    private Intent pendingConfirm; // the system install dialog, to show when the app is in front again
    private long updateBytes = -1;  // size of the offered APK, from a HEAD request
    private String sizeFor = "";    // ...for this APK URL
    private boolean meteredAsked;   // "not on Wi-Fi" was shown; the next press downloads
    private boolean receiverRegistered;

    static synchronized void init(Context context) {
        if (instance != null || context == null) return;
        Context appContext = context.getApplicationContext();
        if (!(appContext instanceof Application)) {
            Log.w(TAG, "No Application context, updater disabled");
            return;
        }
        Bundle meta = readMetaData(appContext);
        String url = meta == null ? null : string(meta.get(META_UPDATE_URL));
        if (url == null || url.isEmpty()) {
            Log.w(TAG, "No update URL configured, updater disabled");
            return;
        }
        String arch = meta == null ? null : string(meta.get(META_ARCH));
        long minutes = 180;
        String interval = meta == null ? null : string(meta.get(META_INTERVAL));
        if (interval != null) {
            try {
                minutes = Long.parseLong(interval.startsWith("m") ? interval.substring(1) : interval);
            } catch (NumberFormatException ignored) {
            }
        }
        String chip = meta == null ? null : string(meta.get(META_CHIP));
        instance = new Updater((Application) appContext, url, arch == null ? "universal" : arch, minutes * 60_000L,
                chip == null || !chip.endsWith("false"));
        ((Application) appContext).registerActivityLifecycleCallbacks(instance);
        final Updater updater = instance;
        appContext.registerComponentCallbacks(new android.content.ComponentCallbacks() {
            private boolean night = systemNight();

            @Override
            public void onConfigurationChanged(android.content.res.Configuration newConfig) {
                boolean now = systemNight();
                if (now == night) return;
                night = now;
                Log.i(TAG, "Phone theme changed to " + (now ? "dark" : "light"));
                updater.main.post(updater::refreshTheme);
            }

            @Override
            public void onLowMemory() {
            }
        });
        Log.i(TAG, "Updater started for " + appContext.getPackageName() + ", feed " + url);
    }

    private Updater(Application app, String updateUrl, String arch, long intervalMs, boolean showChip) {
        this.app = app;
        this.showChip = showChip;
        this.updateUrl = updateUrl;
        this.arch = arch;
        this.intervalMs = Math.max(0, intervalMs);
        this.prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        this.installAction = app.getPackageName() + ".autobuilds.updater.INSTALL_STATUS";
        this.russian = "ru".equals(Locale.getDefault().getLanguage())
                || "uk".equals(Locale.getDefault().getLanguage())
                || "be".equals(Locale.getDefault().getLanguage());
    }

    private static Bundle readMetaData(Context context) {
        try {
            ProviderInfo info = context.getPackageManager().getProviderInfo(
                    new ComponentName(context, UpdaterProvider.class), PackageManager.GET_META_DATA);
            return info.metaData;
        } catch (Throwable t) {
            Log.e(TAG, "Cannot read updater configuration", t);
            return null;
        }
    }

    private static String string(Object value) {
        return value == null ? null : String.valueOf(value).trim();
    }

    /** The human page next to the feed (docs/feed/<app>-<source>.html), or "". */
    String feedPageUrl() {
        return updateUrl.endsWith(".json") ? updateUrl.substring(0, updateUrl.length() - 5) + ".html" : "";
    }

    /** The phone's own dark theme (not the app's): the chip and the screen follow it. */
    static boolean systemNight() {
        int mode = android.content.res.Resources.getSystem().getConfiguration().uiMode
                & android.content.res.Configuration.UI_MODE_NIGHT_MASK;
        return mode != android.content.res.Configuration.UI_MODE_NIGHT_NO;
    }

    private void refreshTheme() {
        if (chip != null) chip.refreshTheme();
        if (screen != null) screen.refreshTheme();
    }

    /** The downloaded and checked APK of this release, kept until it is installed, or null. */
    private File readyApk(Release release) {
        if (release == null || !release.versionName().equals(prefs.getString(KEY_READY_VERSION, ""))) return null;
        File apk = new File(new File(app.getCacheDir(), "autobuilds-updater"), APK_NAME);
        return apk.isFile() ? apk : null;
    }

    /** True when the offered update is downloaded already: Install, no second download. */
    boolean isReady() {
        return readyApk(available) != null;
    }

    private void forgetReadyApk() {
        prefs.edit().remove(KEY_READY_VERSION).apply();
        new File(new File(app.getCacheDir(), "autobuilds-updater"), APK_NAME).delete();
    }

    /** Red "update" chip, or "Install" when the update is downloaded already. */
    private void showUpdateChip(Release release) {
        setChip(readyApk(release) != null ? VersionChip.State.READY : VersionChip.State.OUTDATED,
                chipVersion(release));
    }

    /** Read once: the version cannot change while this process lives (an update restarts it). */
    private String installedVersion;

    String installedVersionName() {
        if (installedVersion != null) return installedVersion;
        try {
            PackageInfo info = app.getPackageManager().getPackageInfo(app.getPackageName(), 0);
            installedVersion = info.versionName == null ? "" : info.versionName;
        } catch (Throwable t) {
            return "";
        }
        return installedVersion;
    }

    // ---------------------------------------------------------------- activity callbacks

    @Override
    public void onActivityResumed(Activity activity) {
        resumed = new WeakReference<>(activity);
        if (pendingConfirm != null) {
            // The install confirmation came while the app was in the background, where
            // Android does not let it open: show it now.
            Intent confirm = pendingConfirm;
            pendingConfirm = null;
            try {
                activity.startActivity(confirm);
                Log.i(TAG, "Showing the deferred install confirmation");
                return;
            } catch (Throwable t) {
                Log.e(TAG, "Cannot show the installer", t);
                fail(text("Не удалось открыть установщик", "Cannot open the installer"));
            }
        }
        if (waitingForInstallPermission) {
            waitingForInstallPermission = false;
            boolean update = updateAfterPermission;
            updateAfterPermission = false;
            Log.i(TAG, "Back from the install permission screen, allowed: " + canInstall());
            if (update && canInstall() && available != null) {
                startUpdate();
            } else {
                openScreen();
            }
            showChip(activity);
            return;
        }
        if (!checkedThisProcess) {
            checkedThisProcess = true;
            maybeCheck();
        }
        showChip(activity);
        showScreenIfNeeded();
    }

    @Override
    public void onActivityPaused(Activity activity) {
        if (screen != null && screen.isOn(activity)) {
            screen.detach();
        }
        if (chip != null && chip.isOn(activity)) chip.detach();
        if (resumed.get() == activity) resumed = new WeakReference<>(null);
    }

    @Override
    public void onActivityDestroyed(Activity activity) {
        if (screen != null && screen.isOn(activity)) {
            screen.detach();
        }
        if (chip != null && chip.isOn(activity)) chip.detach();
    }

    @Override
    public void onActivityCreated(Activity activity, Bundle savedInstanceState) {
    }

    @Override
    public void onActivityStarted(Activity activity) {
    }

    @Override
    public void onActivityStopped(Activity activity) {
    }

    @Override
    public void onActivitySaveInstanceState(Activity activity, Bundle outState) {
    }

    // ---------------------------------------------------------------- update check

    /**
     * "At every start": check at every start of the app. "Once a day": the first start of
     * each day (from 00:00 local time) checks; when this build is the newest, the chip does
     * not come back that day; when an update is published, the red chip shows at every start.
     */
    private void maybeCheck() {
        Release cached = Release.parse(prefs.getString(KEY_FEED, null), this);
        String updatedTo = prefs.getString(KEY_UPDATING_TO, "");
        if (!updatedTo.isEmpty()) {
            prefs.edit().remove(KEY_UPDATING_TO).apply();
            if (updatedTo.equals(installedVersionName())) {
                forgetReadyApk();
                // First start of the build the app just installed: say so for a few seconds.
                Log.i(TAG, "Updated to " + updatedTo);
                latest = cached;
                available = null;
                prefs.edit().putString(KEY_CHECK_DAY, today()).apply();
                String[] parts = Versions.split(updatedTo);
                setChip(VersionChip.State.UPDATED, parts[1].isEmpty() ? parts[0] : "v" + parts[1]);
                return;
            }
        }
        if (MODE_DAILY.equals(mode()) && cached != null && today().equals(prefs.getString(KEY_CHECK_DAY, ""))) {
            Log.i(TAG, "Already checked today, using the result");
            boolean newer = Versions.isNewer(cached.appVersion, cached.patchVersion, installedVersionName());
            if (!newer) chipHidden = true; // nothing to say until tomorrow
            offer(cached, false);
            return;
        }
        if (cached != null) latest = cached; // links and source for the screen meanwhile
        check();
    }

    private static String today() {
        return new java.text.SimpleDateFormat("yyyyMMdd", Locale.US).format(new java.util.Date());
    }

    /** MODE_LAUNCH or MODE_DAILY; the patch option checkIntervalMinutes=0 defaults to every start. */
    String mode() {
        return prefs.getString(KEY_MODE, intervalMs == 0 ? MODE_LAUNCH : MODE_DAILY);
    }

    void setMode(String mode) {
        prefs.edit().putString(KEY_MODE, mode).apply();
        Log.i(TAG, "Check mode: " + mode);
    }

    /** Asks the feed now. The chip shows "Checking…", then the result or the error. */
    private void check() {
        if (checking) return;
        checking = true;
        checkError = "";
        setChip(VersionChip.State.CHECKING, "");
        new Thread(() -> {
            String body = null;
            Throwable error = null;
            try {
                body = new String(httpGet(updateUrl), "UTF-8");
            } catch (Throwable t) {
                error = t;
                Log.w(TAG, "Update check failed: " + t);
            }
            final String result = body;
            final Throwable failure = error;
            main.post(() -> {
                checking = false;
                if (result == null) {
                    Release cached = Release.parse(prefs.getString(KEY_FEED, null), this);
                    if (isOffline(failure) && cached != null && Versions.isNewer(
                            cached.appVersion, cached.patchVersion, installedVersionName())) {
                        // No network, but an update is already known: keep showing it.
                        Log.i(TAG, "Offline, showing the update known from the last check");
                        offer(cached, false);
                    } else {
                        checkFailed(errorLabel(failure));
                    }
                    // The network is often not up yet right after the phone wakes or the
                    // app starts: try once more by itself a few seconds later.
                    if (isOffline(failure) && !autoRetried) {
                        autoRetried = true;
                        main.postDelayed(this::check, 5000);
                    }
                    return;
                }
                autoRetried = false; // the next network failure may retry by itself again
                Release release = Release.parse(result, this);
                prefs.edit().putLong(KEY_LAST_CHECK, System.currentTimeMillis())
                        .putString(KEY_CHECK_DAY, release == null ? "" : today())
                        .putString(KEY_FEED, release == null ? null : result).apply();
                if (release == null) {
                    Log.w(TAG, "Feed has no usable build for this app");
                    checkFailed(text("Ошибка фида", "Feed error"));
                    return;
                }
                offer(release, true);
            });
        }, "AutoBuildsUpdater-check").start();
    }

    private void checkFailed(String label) {
        checkError = label;
        setChip(VersionChip.State.ERROR, label);
        if (screen != null && !busy) screen.showAvailable(available);
    }

    private static boolean isOffline(Throwable t) {
        return t instanceof java.net.UnknownHostException || t instanceof java.net.ConnectException
                || t instanceof java.net.SocketTimeoutException || t instanceof java.net.NoRouteToHostException;
    }

    /** "No internet", "Error 404"... for the chip and the screen. */
    private String errorLabel(Throwable t) {
        if (isOffline(t)) {
            return text("Нет сети", "No internet");
        }
        String m = t == null ? null : t.getMessage();
        if (m != null && m.startsWith("HTTP ")) return text("Ошибка ", "Error ") + m.substring(5).trim();
        return text("Ошибка проверки", "Check failed");
    }

    /** Retries the check (tap on an error chip or Retry on the screen). */
    void retryCheck() {
        Log.i(TAG, "Check retried by the user");
        autoRetried = false;
        check();
    }

    String checkError() {
        return checkError;
    }

    private void offer(Release release, boolean fresh) {
        String installed = installedVersionName();
        if (!release.packageId.isEmpty() && !release.packageId.equals(app.getPackageName())) {
            Log.w(TAG, "Feed is for " + release.packageId + ", not " + app.getPackageName());
            checkFailed(text("Фид другого приложения", "Feed of another app"));
            return;
        }
        boolean newer = Versions.isNewer(release.appVersion, release.patchVersion, installed);
        Log.i(TAG, "Installed '" + installed + "', published '" + release.versionName()
                + "' (" + (fresh ? "fresh" : "cached") + "): " + (newer ? "update available" : "up to date"));
        available = newer ? release : null;
        latest = release;
        checkError = "";
        if (newer) {
            showUpdateChip(release);
        } else {
            if (!prefs.getString(KEY_READY_VERSION, "").isEmpty()) forgetReadyApk();
            setChip(VersionChip.State.LATEST, "");
        }
        if (newer) fetchSize(release.apkUrl);
        // A screen the user opened from the chip stays, and now says the build is the newest.
        if (!newer && screen != null && !busy) screen.showAvailable(null);
        showScreenIfNeeded();
    }

    /** The published version for the red chip: the patch version when only it changed, else the app version. */
    private String chipVersion(Release release) {
        String[] installed = Versions.split(installedVersionName());
        if (!release.patchVersion.isEmpty() && release.appVersion.equals(installed[0])) {
            return "v" + release.patchVersion;
        }
        return release.appVersion;
    }

    private boolean dismissed(Release release) {
        String version = prefs.getString(KEY_DISMISSED_VERSION, null);
        long until = prefs.getLong(KEY_DISMISSED_UNTIL, 0);
        return release.versionName().equals(version) && System.currentTimeMillis() < until;
    }

    private void showScreenIfNeeded() {
        Activity activity = resumed.get();
        if (activity == null || activity.isFinishing()) return;
        boolean offer = available != null && !dismissed(available);
        if (!screenOpen && !busy && !offer) return;
        if (screen == null) screen = new UpdateScreen(this);
        if (!screen.isOn(activity)) screen.attach(activity);
        screenOpen = true;
        if (busy) return;
        screen.showAvailable(available);
    }

    Release latest() {
        return latest;
    }

    private void showChip(Activity activity) {
        if (!showChip || chipHidden || chipClosed || activity == null || activity.isFinishing()) return;
        if (chip == null) {
            chip = new VersionChip(this, prefs);
            chip.setState(chipState, chipError);
        }
        if (!chip.isOn(activity)) chip.attach(activity);
    }

    /** New chip state; a result starts the timer after which the chip goes away. */
    private void setChip(VersionChip.State state, String error) {
        chipState = state;
        chipError = error;
        if (chip != null) chip.setState(state, error);
        restartChipTimer();
    }

    private void restartChipTimer() {
        main.removeCallbacks(hideChip);
        long delay;
        switch (chipState) {
            case OUTDATED: delay = CHIP_OUTDATED_MS; break;
            case LATEST:
            case UPDATED: delay = CHIP_LATEST_MS; break;
            case ERROR: delay = CHIP_ERROR_MS; break;
            default: return; // still checking: stays
        }
        main.postDelayed(hideChip, delay);
    }

    /** The chip was tapped. An error chip checks again; any other opens the screen. */
    void onChipTap() {
        if (chipState == VersionChip.State.ERROR) {
            retryCheck();
        } else if (chipState == VersionChip.State.READY) {
            onUpdate(); // downloaded already: straight to the installer
        } else {
            openScreen();
        }
    }

    /** The chip was tapped: show the screen, whether an update is published or not. */
    void openScreen() {
        Activity activity = resumed.get();
        if (activity == null || activity.isFinishing()) return;
        if (screen == null) screen = new UpdateScreen(this);
        if (!screen.isOn(activity)) screen.attach(activity);
        screenOpen = true;
        if (!busy) screen.showAvailable(available);
        Log.i(TAG, "Update screen opened from the version chip");
    }

    // ---------------------------------------------------------------- screen actions

    private void postpone() {
        screenOpen = false;
        if (available != null) {
            prefs.edit().putString(KEY_DISMISSED_VERSION, available.versionName())
                    .putLong(KEY_DISMISSED_UNTIL, System.currentTimeMillis() + DISMISS_MS).apply();
        }
        if (screen != null) screen.detach();
    }

    /** "Minimize" (and Back): the screen goes, the chip comes back and its timer restarts. */
    void onMinimize() {
        postpone();
        chipHidden = false;
        chipClosed = false;
        showChip(resumed.get());
        restartChipTimer();
        Log.i(TAG, "Update screen minimized");
    }

    /** "Close": the screen and the chip go away until the app is started again. */
    void onClose() {
        if (busy || chipState == VersionChip.State.READY) {
            // A download or an install is going on: the chip stays to show it.
            onMinimize();
            return;
        }
        postpone();
        chipClosed = true;
        main.removeCallbacks(hideChip);
        if (chip != null) chip.detach();
        Log.i(TAG, "Update screen and chip closed");
    }

    /** The screen's main button: Update when a build is offered, else check again. */
    void onAction() {
        if (available != null || busy) {
            onUpdate();
        } else {
            retryCheck();
        }
    }

    void onUpdate() {
        if (busy || available == null) return;
        if (!canInstall()) {
            // Never sent to the settings on its own: the screen shows the permission check.
            Log.i(TAG, "Update pressed without the install permission");
            if (screen != null) screen.showMessage(text(
                    "Нужно разрешение на установку: нажмите «Разрешить» в «Проверке разрешений»",
                    "Installs are not allowed yet: press Allow under Permission check"), null);
            return;
        }
        if (!meteredAsked && !isReady() && isMetered()) {
            meteredAsked = true;
            String size = updateSize();
            if (screen != null) screen.showMessage(text(
                    "Вы не на Wi-Fi. Загрузить " + (size.isEmpty() ? "обновление" : size) + " через мобильную сеть?",
                    "You are not on Wi-Fi. Download " + (size.isEmpty() ? "the update" : size) + " over mobile data?"),
                    text("Загрузить", "Download"));
            return;
        }
        meteredAsked = false;
        startUpdate();
    }

    private boolean isMetered() {
        try {
            android.net.ConnectivityManager cm =
                    (android.net.ConnectivityManager) app.getSystemService(Context.CONNECTIVITY_SERVICE);
            return cm != null && cm.isActiveNetworkMetered();
        } catch (Throwable t) {
            return false; // no ACCESS_NETWORK_STATE: do not ask
        }
    }

    /** "152 МБ", or "" while unknown. */
    String updateSize() {
        if (updateBytes <= 0) return "";
        double mb = updateBytes / (1024.0 * 1024.0);
        return (mb >= 10 ? String.valueOf(Math.round(mb)) : String.format(Locale.US, "%.1f", mb))
                + text(" МБ", " MB");
    }

    private void fetchSize(String url) {
        if (url.equals(sizeFor)) return;
        sizeFor = url;
        updateBytes = -1;
        new Thread(() -> {
            long size = -1;
            try {
                HttpURLConnection c = open(url, "HEAD");
                size = c.getContentLength();
                c.disconnect();
            } catch (Throwable t) {
                Log.w(TAG, "Cannot read the update size: " + t);
            }
            final long result = size;
            main.post(() -> {
                if (!url.equals(sizeFor)) return;
                updateBytes = result;
                if (screen != null && !busy && available != null) screen.showAvailable(available);
            });
        }, "AutoBuildsUpdater-size").start();
    }

    boolean canInstallPackages() {
        return canInstall();
    }

    /** "Allow" in the permission check: the system page for installs from this app. */
    void requestInstallPermission(boolean thenUpdate) {
        waitingForInstallPermission = true;
        updateAfterPermission = thenUpdate;
        try {
            Intent intent = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + app.getPackageName()));
            Activity activity = resumed.get();
            if (activity != null) {
                activity.startActivity(intent);
            } else {
                app.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            }
        } catch (Throwable t) {
            Log.e(TAG, "Cannot open the install permission screen", t);
            waitingForInstallPermission = false;
            fail(text("Не удалось открыть настройки", "Cannot open settings"));
        }
    }


    boolean updateAvailable() {
        return available != null;
    }

    private boolean canInstall() {
        if (Build.VERSION.SDK_INT < 26) return true;
        try {
            return app.getPackageManager().canRequestPackageInstalls();
        } catch (Throwable t) {
            return true;
        }
    }

    private void startUpdate() {
        final Release release = available;
        if (busy || release == null) return;
        busy = true;
        chipHidden = false;
        chipClosed = false;
        final File ready = readyApk(release);
        if (ready == null) {
            setChip(VersionChip.State.DOWNLOADING, "0%");
            if (screen != null) screen.showProgress(text("Загрузка обновления…", "Downloading update…"), 0);
            Log.i(TAG, "Downloading " + release.apkUrl);
        } else {
            setChip(VersionChip.State.INSTALLING, "");
            if (screen != null) screen.showProgress(text("Установка…", "Installing…"), -1);
            Log.i(TAG, "Installing the build downloaded before: " + release.versionName());
        }
        showChip(resumed.get());
        showScreenIfNeeded();
        new Thread(() -> {
            try {
                File apk = ready != null ? ready : download(release.apkUrl);
                verify(apk, release);
                // Kept until installed: a cancelled install or a restart offers Install, not a new download.
                prefs.edit().putString(KEY_READY_VERSION, release.versionName())
                        .putString(KEY_UPDATING_TO, release.versionName()).commit();
                main.post(() -> {
                    setChip(VersionChip.State.INSTALLING, "");
                    if (screen != null) screen.showProgress(text("Установка…", "Installing…"), -1);
                });
                install(apk);
            } catch (final Throwable t) {
                Log.e(TAG, "Update failed", t);
                main.post(() -> fail(downloadError(t)));
            }
        }, "AutoBuildsUpdater-download").start();
    }

    private void fail(String message) {
        busy = false;
        prefs.edit().remove(KEY_UPDATING_TO).apply();
        if (available != null) showUpdateChip(available);
        if (screen == null) screen = new UpdateScreen(this);
        Activity activity = resumed.get();
        if (activity != null && !screen.isOn(activity)) screen.attach(activity);
        screen.showMessage(message, text("Повторить", "Retry"));
    }

    /** What to tell the user when the download or the check of the file failed. */
    private String downloadError(Throwable t) {
        String m = t.getMessage() == null ? "" : t.getMessage();
        if (isOffline(t)) return text("Нет сети: загрузка прервалась", "No internet: the download stopped");
        if (m.contains("ENOSPC") || m.toLowerCase(Locale.US).contains("no space")) {
            return text("Недостаточно места на устройстве", "Not enough storage on the device");
        }
        if (m.startsWith("HTTP 404")) {
            // The release was replaced since the feed was read: ask the feed again next start.
            prefs.edit().remove(KEY_CHECK_DAY).apply();
            return text("Файл сборки не найден (404). Сборка обновляется, попробуйте позже",
                    "The build file is gone (404). It is being replaced, try later");
        }
        if (t instanceof SignatureMismatch) return t.getMessage();
        if (t instanceof Incomplete) return text("Загрузка прервалась, повторите", "The download stopped, retry");
        return text("Ошибка обновления: ", "Update failed: ") + shortMessage(t);
    }

    private static final class SignatureMismatch extends IOException {
        SignatureMismatch(String message) { super(message); }
    }

    private static final class Incomplete extends IOException {
        Incomplete(String message) { super(message); }
    }

    private static String shortMessage(Throwable t) {
        String m = t.getMessage();
        if (m == null || m.isEmpty()) m = t.getClass().getSimpleName();
        return m.length() > 120 ? m.substring(0, 120) + "…" : m;
    }

    String text(String ru, String en) {
        return russian ? ru : en;
    }

    // ---------------------------------------------------------------- download and install

    private static byte[] httpGet(String url) throws IOException {
        HttpURLConnection connection = open(url);
        try (InputStream in = connection.getInputStream()) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            int n;
            while ((n = in.read(buffer)) > 0) {
                out.write(buffer, 0, n);
                if (out.size() > 1024 * 1024) throw new IOException("Feed is too large");
            }
            return out.toByteArray();
        } finally {
            connection.disconnect();
        }
    }

    /** Opens a connection and follows redirects without allowing HTTPS-to-HTTP downgrades. */
    private static HttpURLConnection open(String url) throws IOException {
        return open(url, "GET");
    }

    private static HttpURLConnection open(String url, String method) throws IOException {
        return open(url, method, 0);
    }

    /** {@code from} > 0 asks for the rest of a file (HTTP Range); the answer is then 206 or a full 200. */
    private static HttpURLConnection open(String url, String method, long from) throws IOException {
        long deadline = System.currentTimeMillis() + OPEN_DEADLINE_MS;
        for (int hops = 0; hops < 8; hops++) {
            if (System.currentTimeMillis() > deadline) {
                throw new java.net.SocketTimeoutException("Server did not answer in time");
            }
            URL current = new URL(url);
            HttpURLConnection c = (HttpURLConnection) current.openConnection();
            c.setRequestMethod(method);
            c.setConnectTimeout(TIMEOUT_MS);
            c.setReadTimeout(TIMEOUT_MS);
            c.setInstanceFollowRedirects(false);
            c.setRequestProperty("User-Agent", "AutoBuilds-Updater");
            c.setRequestProperty("Cache-Control", "no-cache");
            if (from > 0) c.setRequestProperty("Range", "bytes=" + from + "-");
            int code = c.getResponseCode();
            if (code >= 300 && code < 400) {
                String location = c.getHeaderField("Location");
                c.disconnect();
                if (location == null) throw new IOException("HTTP " + code + " without Location");
                URL next = new URL(current, location);
                String nextProto = next.getProtocol();
                if (!"https".equalsIgnoreCase(nextProto) && !"http".equalsIgnoreCase(nextProto)) {
                    throw new IOException("Unsupported redirect scheme: " + nextProto);
                }
                if ("https".equalsIgnoreCase(current.getProtocol()) && "http".equalsIgnoreCase(nextProto)) {
                    throw new IOException("Refusing HTTPS to HTTP redirect");
                }
                url = next.toString();
                continue;
            }
            if (code != 200 && !(from > 0 && code == 206)) {
                c.disconnect();
                throw new IOException("HTTP " + code);
            }
            return c;
        }
        throw new IOException("Too many redirects");
    }

    /**
     * Downloads the APK. A broken connection is retried a few times, and every try (also a
     * later Retry by the user) continues the file where it stopped instead of starting over.
     */
    private File download(String url) throws IOException {
        File dir = new File(app.getCacheDir(), "autobuilds-updater");
        if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("Cannot create " + dir);
        File target = new File(dir, APK_NAME);
        File partial = new File(dir, APK_NAME + ".part");
        speedSince = 0;
        speed = 0;
        // A part of another build is never continued.
        if (!url.equals(prefs.getString(KEY_PARTIAL_URL, ""))) {
            partial.delete();
            prefs.edit().putString(KEY_PARTIAL_URL, url).commit();
        }
        for (int attempt = 1; ; attempt++) {
            try {
                downloadOnce(url, partial);
                break;
            } catch (IOException e) {
                String m = e.getMessage() == null ? "" : e.getMessage();
                boolean hopeless = m.startsWith("HTTP 4") || m.contains("ENOSPC")
                        || m.toLowerCase(Locale.US).contains("no space");
                if (hopeless || attempt >= DOWNLOAD_ATTEMPTS) throw e;
                Log.w(TAG, "Download try " + attempt + " failed (" + e + "), continuing");
                try {
                    Thread.sleep(3000L * attempt);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    throw e;
                }
            }
        }
        if (target.exists() && !target.delete()) throw new IOException("Cannot replace " + target);
        if (!partial.renameTo(target)) throw new IOException("Cannot save " + target);
        prefs.edit().remove(KEY_PARTIAL_URL).apply();
        Log.i(TAG, "Downloaded " + target.length() + " bytes");
        return target;
    }

    private void downloadOnce(String url, File partial) throws IOException {
        long have = partial.isFile() ? partial.length() : 0;
        HttpURLConnection connection;
        try {
            connection = open(url, "GET", have);
        } catch (IOException e) {
            if (have == 0 || !"HTTP 416".equals(e.getMessage())) throw e;
            // The part is not a beginning of this file (it was replaced): start over.
            partial.delete();
            have = 0;
            connection = open(url, "GET", 0);
        }
        boolean append = have > 0 && connection.getResponseCode() == 206;
        if (!append) have = 0;
        if (have > 0) Log.i(TAG, "Continuing the download from " + have + " bytes");
        long length = connection.getContentLengthLong();
        long total = length > 0 ? have + length : -1;
        long done = have;
        try (InputStream in = connection.getInputStream();
             OutputStream out = new FileOutputStream(partial, append)) {
            byte[] buffer = new byte[64 * 1024];
            long lastShown = 0;
            int n;
            while ((n = in.read(buffer)) > 0) {
                out.write(buffer, 0, n);
                done += n;
                // Twice a second: percent, megabytes and speed.
                long now = System.currentTimeMillis();
                if (now - lastShown >= 500 || (total > 0 && done == total)) {
                    lastShown = now;
                    showDownloadProgress(done, total);
                }
            }
        } finally {
            connection.disconnect();
        }
        if (total > 0 && done != total) {
            throw new Incomplete("Downloaded " + done + " of " + total + " bytes");
        }
    }

    private long speedSince, speedBytes;
    private double speed; // bytes per second, smoothed

    private void showDownloadProgress(long done, long total) {
        long now = System.currentTimeMillis();
        if (speedSince == 0 || done < speedBytes) {
            speedSince = now;
            speedBytes = done;
        } else if (now - speedSince >= 1000) {
            double current = (done - speedBytes) * 1000.0 / (now - speedSince);
            speed = speed == 0 ? current : speed * 0.6 + current * 0.4;
            speedSince = now;
            speedBytes = done;
        }
        final int percent = total > 0 ? (int) (done * 100 / total) : -1;
        String mb = text("МБ", "MB");
        String amount = total > 0
                ? mbText(done) + "/" + mbText(total) + " " + mb
                : mbText(done) + " " + mb;
        String rate = speed > 0 ? mbText((long) speed) + " " + text("МБ/с", "MB/s") : "";
        // Chip: "27% · 12.3/45.6 MB · 1.2 MB/s"; screen: the same and the time left.
        final String chipText = (percent >= 0 ? percent + "% · " : "") + amount + (rate.isEmpty() ? "" : " · " + rate);
        String left = "";
        if (total > 0 && speed > 0) {
            long seconds = (long) ((total - done) / speed);
            left = " · " + text("осталось ", "left ") + (seconds / 60) + ":" + String.format(Locale.US, "%02d", seconds % 60);
        }
        final String screenText = text("Загрузка обновления… ", "Downloading update… ") + chipText + left;
        main.post(() -> {
            if (chipState == VersionChip.State.DOWNLOADING) {
                chipError = chipText;
                if (chip != null) chip.setState(VersionChip.State.DOWNLOADING, chipError);
            }
            if (screen != null) screen.showProgress(screenText, percent);
        });
    }

    private static String mbText(long bytes) {
        return String.format(Locale.US, "%.1f", bytes / 1048576.0);
    }

    /** Refuses a file that is not a build of this same app. */
    private void verify(File apk, Release release) throws IOException {
        PackageInfo info = app.getPackageManager().getPackageArchiveInfo(apk.getAbsolutePath(), 0);
        if (info == null) throw new IOException(text("файл не является APK", "the file is not an APK"));
        if (!app.getPackageName().equals(info.packageName)) {
            throw new IOException(text("APK другого приложения: ", "APK of another app: ") + info.packageName);
        }
        if (!sameSigner(apk)) {
            throw new SignatureMismatch(text(
                    "Новая сборка подписана другим ключом. Удалите приложение и установите её вручную",
                    "The new build is signed with another key. Uninstall the app and install it by hand"));
        }
        Log.i(TAG, "Verified " + info.packageName + " " + info.versionName);
    }

    /** True only when both signatures are readable and match (fail-closed on errors). */
    @SuppressWarnings("deprecation")
    private boolean sameSigner(File apk) {
        try {
            PackageManager pm = app.getPackageManager();
            android.content.pm.Signature[] mine =
                    pm.getPackageInfo(app.getPackageName(), PackageManager.GET_SIGNATURES).signatures;
            PackageInfo other = pm.getPackageArchiveInfo(apk.getAbsolutePath(), PackageManager.GET_SIGNATURES);
            android.content.pm.Signature[] theirs = other == null ? null : other.signatures;
            if (mine == null || theirs == null || mine.length == 0 || theirs.length == 0) return false;
            return java.util.Arrays.equals(mine, theirs);
        } catch (Throwable t) {
            Log.w(TAG, "Cannot verify APK signature", t);
            return false;
        }
    }

    private void install(File apk) throws IOException {
        registerReceiver();
        PackageInstaller installer = app.getPackageManager().getPackageInstaller();
        PackageInstaller.SessionParams params =
                new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        params.setAppPackageName(app.getPackageName());
        params.setSize(apk.length());
        if (Build.VERSION.SDK_INT >= 31) {
            params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
        }
        int sessionId = installer.createSession(params);
        PackageInstaller.Session session = installer.openSession(sessionId);
        try {
            try (InputStream in = new FileInputStream(apk);
                 OutputStream out = session.openWrite("base.apk", 0, apk.length())) {
                byte[] buffer = new byte[64 * 1024];
                int n;
                while ((n = in.read(buffer)) > 0) out.write(buffer, 0, n);
                session.fsync(out);
            }
            Intent callback = new Intent(installAction).setPackage(app.getPackageName());
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 31) flags |= PendingIntent.FLAG_MUTABLE;
            PendingIntent pending = PendingIntent.getBroadcast(app, sessionId, callback, flags);
            session.commit(pending.getIntentSender());
            Log.i(TAG, "Install session " + sessionId + " committed");
        } catch (IOException | RuntimeException e) {
            session.abandon();
            throw e;
        } finally {
            session.close();
        }
    }

    private void registerReceiver() {
        if (receiverRegistered) return;
        BroadcastReceiver receiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                onInstallStatus(intent);
            }
        };
        IntentFilter filter = new IntentFilter(installAction);
        if (Build.VERSION.SDK_INT >= 33) {
            app.registerReceiver(receiver, filter, 4 /* Context.RECEIVER_NOT_EXPORTED */);
        } else {
            app.registerReceiver(receiver, filter);
        }
        receiverRegistered = true;
    }

    private void onInstallStatus(Intent intent) {
        int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
        String message = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
        Log.i(TAG, "Install status " + status + (message == null ? "" : ": " + message));
        switch (status) {
            case PackageInstaller.STATUS_PENDING_USER_ACTION:
                Intent confirm = intent.getParcelableExtra(Intent.EXTRA_INTENT);
                if (confirm == null) {
                    fail(text("Система не показала окно установки", "The system did not show the installer"));
                    return;
                }
                try {
                    Activity activity = resumed.get();
                    if (activity != null) {
                        activity.startActivity(confirm);
                    } else {
                        // In the background Android may block it: show it on return too.
                        pendingConfirm = confirm;
                        Log.i(TAG, "App in the background: install confirmation deferred");
                    }
                } catch (Throwable t) {
                    Log.e(TAG, "Cannot show the installer", t);
                    fail(text("Не удалось открыть установщик", "Cannot open the installer"));
                }
                break;
            case PackageInstaller.STATUS_SUCCESS:
                // Usually never reached: Android stops this process to replace the app.
                busy = false;
                available = null;
                if (screen != null) screen.detach();
                break;
            case PackageInstaller.STATUS_FAILURE_ABORTED:
                busy = false;
                prefs.edit().remove(KEY_UPDATING_TO).apply();
                if (available != null) showUpdateChip(available);
                showScreenIfNeeded();
                break;
            case PackageInstaller.STATUS_FAILURE_STORAGE:
                fail(text("Недостаточно места для установки", "Not enough storage to install"));
                break;
            case PackageInstaller.STATUS_FAILURE_CONFLICT:
            case PackageInstaller.STATUS_FAILURE_INCOMPATIBLE:
                forgetReadyApk(); // this file cannot be installed: no "Install" for it
                fail(text("Сборка несовместима с установленной (другая подпись или версия). "
                                + "Удалите приложение и установите новую сборку вручную",
                        "The build does not fit the installed app (other key or version). "
                                + "Uninstall the app and install the new build by hand"));
                break;
            case PackageInstaller.STATUS_FAILURE_BLOCKED:
                fail(text("Установку заблокировала система или защита устройства",
                        "The system or a device policy blocked the install"));
                break;
            default:
                fail(text("Установка не удалась", "Install failed") + (message == null ? "" : ": " + message));
        }
    }

    // ---------------------------------------------------------------- feed

    /** The build the feed publishes for this app and architecture. */
    /** One patch of a build: status is "on", "skipped" (on, but not applied) or "off". */
    static final class Patch {
        String name = "";
        String description = "";
        String status = "on";
        boolean ours;
    }

    static final class Release {
        String packageId = "";
        String appVersion = "";
        String patchVersion = "";
        String apkUrl = "";
        String notesUrl = "";
        String source = "";
        String channel = "";
        /** The build's patches for the "Patch status" screen; empty for feeds without them. */
        final List<Patch> patches = new ArrayList<>();

        String versionName() {
            return patchVersion.isEmpty() ? appVersion : appVersion + " v" + patchVersion;
        }

        /**
         * Feed format (docs/feed/<app>-<source>.json):
         * {"package_id": "...", "app_version": "...", "patch_version": "...", "release_url": "...",
         *  "apks": [{"arch": "universal", "url": "https://..."}]}
         */
        static Release parse(String json, Updater updater) {
            if (json == null || json.isEmpty()) return null;
            try {
                JSONObject root = new JSONObject(json);
                Release r = new Release();
                r.packageId = root.optString("package_id", "");
                r.appVersion = root.optString("app_version", "");
                r.patchVersion = root.optString("patch_version", "");
                r.notesUrl = root.optString("release_url", "");
                r.source = root.optString("source", "");
                r.channel = root.optString("channel", "");
                JSONArray list = root.optJSONArray("patches");
                for (int i = 0; list != null && i < list.length(); i++) {
                    JSONObject o = list.optJSONObject(i);
                    if (o == null || o.optString("name", "").isEmpty()) continue;
                    Patch patch = new Patch();
                    patch.name = o.optString("name", "");
                    patch.status = o.optString("status", "on");
                    patch.ours = o.optBoolean("ours", false);
                    String ru = o.optString("description_ru", "");
                    String en = o.optString("description_en", "");
                    patch.description = updater.russian ? (ru.isEmpty() ? en : ru) : (en.isEmpty() ? ru : en);
                    r.patches.add(patch);
                }
                JSONArray apks = root.optJSONArray("apks");
                if (apks == null || apks.length() == 0 || r.appVersion.isEmpty()) return null;
                r.apkUrl = pickApk(apks, updater.arch);
                return r.apkUrl.isEmpty() ? null : r;
            } catch (Throwable t) {
                Log.w(TAG, "Cannot parse feed: " + t);
                return null;
            }
        }

        /** Same architecture as this build, else universal, else one the device supports. */
        private static String pickApk(JSONArray apks, String arch) {
            String universal = "";
            String supported = "";
            for (int i = 0; i < apks.length(); i++) {
                JSONObject apk = apks.optJSONObject(i);
                if (apk == null) continue;
                String a = apk.optString("arch", "universal");
                String url = apk.optString("url", "");
                if (url.isEmpty()) continue;
                if (a.equalsIgnoreCase(arch)) return url;
                if (a.equalsIgnoreCase("universal") && universal.isEmpty()) universal = url;
                if (supported.isEmpty()) {
                    for (String abi : Build.SUPPORTED_ABIS) {
                        if (abi.equalsIgnoreCase(a)) {
                            supported = url;
                            break;
                        }
                    }
                }
            }
            return !universal.isEmpty() ? universal : supported;
        }
    }
}
