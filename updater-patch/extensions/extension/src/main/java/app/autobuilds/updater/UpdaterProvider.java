package app.autobuilds.updater;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.util.Log;

/**
 * Entry point of the updater. The patch declares this provider in the manifest, and Android
 * creates it in the app's main process before Application.onCreate(), so no code of the app
 * has to be changed. It serves no data.
 */
public final class UpdaterProvider extends ContentProvider {
    @Override
    public boolean onCreate() {
        try {
            Updater.init(getContext());
        } catch (Throwable t) {
            // Never break the host app.
            Log.e(Updater.TAG, "Updater failed to start", t);
        }
        return true;
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        return null;
    }

    @Override
    public String getType(Uri uri) {
        return null;
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        return 0;
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        return 0;
    }
}
