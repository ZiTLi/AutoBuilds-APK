package app.autobuilds.updater;

import java.util.ArrayList;
import java.util.List;

/** Compares the "<app version> v<patch version>" versionName the build pipeline writes. */
final class Versions {
    private Versions() {
    }

    /** Splits "20.12.4 v1.3.0" into {"20.12.4", "1.3.0"}. Without " v" the patch part is "". */
    static String[] split(String versionName) {
        if (versionName == null) return new String[]{"", ""};
        String s = versionName.trim();
        int i = s.lastIndexOf(" v");
        if (i < 0) return new String[]{s, ""};
        return new String[]{s.substring(0, i).trim(), s.substring(i + 2).trim()};
    }

    /**
     * True when the published build (app version, patch version) is newer than the installed
     * versionName. The app version decides first, then the patch version.
     */
    static boolean isNewer(String remoteApp, String remotePatch, String installedVersionName) {
        String[] local = split(installedVersionName);
        int app = compare(remoteApp, local[0]);
        if (app != 0) return app > 0;
        return compare(remotePatch, local[1]) > 0;
    }

    /** Numeric compare; "1.3.0" is newer than "1.3.0-dev.5", and "1.3.0-dev.6" than "1.3.0-dev.5". */
    static int compare(String a, String b) {
        if (a == null) a = "";
        if (b == null) b = "";
        String[] pa = splitPre(a);
        String[] pb = splitPre(b);
        int c = compareNumbers(numbers(pa[0]), numbers(pb[0]));
        if (c != 0) return c;
        boolean aPre = !pa[1].isEmpty();
        boolean bPre = !pb[1].isEmpty();
        if (aPre != bPre) return aPre ? -1 : 1;
        return compareNumbers(numbers(pa[1]), numbers(pb[1]));
    }

    private static String[] splitPre(String v) {
        int i = v.indexOf('-');
        if (i < 0) return new String[]{v, ""};
        return new String[]{v.substring(0, i), v.substring(i + 1)};
    }

    private static List<Long> numbers(String v) {
        List<Long> out = new ArrayList<>();
        StringBuilder cur = new StringBuilder();
        for (int i = 0; i < v.length(); i++) {
            char ch = v.charAt(i);
            if (ch >= '0' && ch <= '9') {
                cur.append(ch);
            } else if (cur.length() > 0) {
                out.add(parse(cur.toString()));
                cur.setLength(0);
            }
        }
        if (cur.length() > 0) out.add(parse(cur.toString()));
        return out;
    }

    private static long parse(String digits) {
        try {
            return Long.parseLong(digits.length() > 18 ? digits.substring(0, 18) : digits);
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    private static int compareNumbers(List<Long> a, List<Long> b) {
        int n = Math.max(a.size(), b.size());
        for (int i = 0; i < n; i++) {
            long x = i < a.size() ? a.get(i) : 0;
            long y = i < b.size() ? b.get(i) : 0;
            if (x != y) return x < y ? -1 : 1;
        }
        return 0;
    }
}
