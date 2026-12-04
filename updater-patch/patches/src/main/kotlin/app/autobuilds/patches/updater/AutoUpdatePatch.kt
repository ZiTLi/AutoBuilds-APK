package app.autobuilds.patches.updater

import app.morphe.patcher.patch.PatchException
import app.morphe.patcher.patch.packageMetadata
import app.morphe.patcher.patch.patch
import app.morphe.patcher.patch.resourceXml
import app.morphe.patcher.patch.stringOption

/** Name used by the build pipeline to enable this patch: `-e "AutoBuilds updater"`. */
internal const val PATCH_NAME = "AutoBuilds updater"

private const val EXTENSION_PROVIDER = "app.autobuilds.updater.UpdaterProvider"

// Keys of the <meta-data> entries the extension reads at runtime.
internal const val META_UPDATE_URL = "app.autobuilds.updater.UPDATE_URL"
internal const val META_ARCH = "app.autobuilds.updater.ARCH"
internal const val META_INTERVAL = "app.autobuilds.updater.CHECK_INTERVAL_MINUTES"
internal const val META_CHIP = "app.autobuilds.updater.VERSION_CHIP"

private val REQUIRED_PERMISSIONS = listOf(
    "android.permission.INTERNET",
    "android.permission.REQUEST_INSTALL_PACKAGES",
    // Only to ask before a large download over mobile data.
    "android.permission.ACCESS_NETWORK_STATE",
)

/**
 * Universal patch: no compatibleWith(), so it applies to any app.
 *
 * It does not touch the app's own code. It merges the extension DEX and declares a
 * ContentProvider from it in the manifest. Android creates every declared provider
 * before Application.onCreate(), so the extension starts in any app, whatever
 * framework (Views, Compose, Flutter, React Native...) the app is written with.
 */
@Suppress("unused")
val autoUpdatePatch = patch(
    name = PATCH_NAME,
    description = "Shows a version chip and an update screen when a newer build of this app is published and updates the app in place.",
    default = false,
) {
    extendWith("extensions/extension.mpe")

    val updateUrl by stringOption(
        key = "updateUrl",
        default = null,
        title = "Update feed URL",
        description = "HTTPS URL of the JSON update feed of this app " +
            "(for example https://zitli.github.io/AutoBuilds-APK/feed/<app>-<source>.json).",
        required = true,
    ) { value -> value != null && (value.startsWith("https://") || value.startsWith("http://")) }

    val arch by stringOption(
        key = "arch",
        default = "universal",
        title = "Architecture",
        description = "Architecture of this build (universal, arm64-v8a, armeabi-v7a...). " +
            "The updater downloads the APK published for the same architecture.",
    )

    val checkIntervalMinutes by stringOption(
        key = "checkIntervalMinutes",
        default = "180",
        title = "Check interval (minutes)",
        description = "Default check mode: 0 checks at every start of the app, any other value once a day " +
            "(the first start after 00:00). The user can change it on the update screen.",
    ) { value -> value?.toIntOrNull()?.let { it >= 0 } ?: false }

    val versionChip by stringOption(
        key = "versionChip",
        default = "true",
        title = "Version chip",
        description = "Show a small version chip on the app's screens (green: newest build, red: update " +
            "available). A tap opens the update screen. true or false.",
    ) { value -> value == "true" || value == "false" }

    execute {
        val url = updateUrl ?: throw PatchException("Option updateUrl is required")
        val packageName = packageMetadata.packageName

        resourceXml("AndroidManifest.xml").use { manifest ->
            val root = manifest.root
            val application = manifest.elements("application").firstOrNull()
                ?: throw PatchException("AndroidManifest.xml has no <application>")

            // Permissions go before <application>, as aapt writes them.
            val declared = manifest.elements("uses-permission")
                .mapNotNull { it.attribute("android:name") }
                .toSet()
            REQUIRED_PERMISSIONS.filterNot { it in declared }.forEach { permission ->
                root.insertChild(application.index, "uses-permission") {
                    setAttribute("android:name", permission)
                }
            }

            // Apply twice (for example a re-run on an already patched APK) without duplicates.
            manifest.elements("provider")
                .filter { it.attribute("android:name") == EXTENSION_PROVIDER }
                .toList()
                .forEach { it.remove() }

            application.appendChild("provider") {
                setAttribute("android:name", EXTENSION_PROVIDER)
                setAttribute("android:authorities", "$packageName.autobuilds.updater")
                setAttribute("android:exported", "false")
                // Run early, but after the app's own providers (Firebase, WorkManager...).
                setAttribute("android:initOrder", "-1000")

                appendChild("meta-data") {
                    setAttribute("android:name", META_UPDATE_URL)
                    setAttribute("android:value", url)
                }
                appendChild("meta-data") {
                    setAttribute("android:name", META_ARCH)
                    setAttribute("android:value", arch ?: "universal")
                }
                appendChild("meta-data") {
                    setAttribute("android:name", META_INTERVAL)
                    // A text prefix keeps it a string resource value, not an int.
                    setAttribute("android:value", "m${checkIntervalMinutes ?: "180"}")
                }
                appendChild("meta-data") {
                    setAttribute("android:name", META_CHIP)
                    // Text, not a boolean resource value.
                    setAttribute("android:value", "chip-${versionChip ?: "true"}")
                }
            }
        }
    }
}
