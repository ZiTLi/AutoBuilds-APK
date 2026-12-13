package app.autobuilds.patches.rename

import app.morphe.patcher.StringComparisonType
import app.morphe.patcher.patch.Compatibility
import app.morphe.patcher.patch.PatchException
import app.morphe.patcher.patch.listDecodableFiles
import app.morphe.patcher.patch.packageMetadata
import app.morphe.patcher.patch.patch
import app.morphe.patcher.patch.replaceStrings
import app.morphe.patcher.patch.resourceXml
import app.morphe.patcher.patch.resourceXmlOrNull
import app.morphe.patcher.patch.stringOption
import app.morphe.patcher.string
import com.android.tools.smali.dexlib2.iface.instruction.ReferenceInstruction
import com.android.tools.smali.dexlib2.iface.reference.StringReference
import java.util.logging.Logger

/** Name used by the build pipeline to enable this patch: `-e "AutoBuilds package name"`. */
internal const val RENAME_PATCH_NAME = "AutoBuilds package name"

/** The new package name is this prefix and the original one: com.viber.voip -> autobuilds.com.viber.voip. */
internal const val RENAMED_PACKAGE_PREFIX = "autobuilds."

/**
 * Apps whose renaming was checked one by one. Renaming is more than the manifest: an app can name
 * its own content providers, permissions and package in its code, and every app does it differently.
 * Add an app here only after checking what its code names.
 */
private val SUPPORTED_APPS = arrayOf(
    // Checked on 29.8.1.0: its code names its providers (content://com.viber.voip.provider...),
    // its sync account type and its own package (share sheet, MediaStore owner).
    Compatibility(packageName = "com.viber.voip", name = "Viber"),
)

private val PACKAGE_NAME = Regex("^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)+$")

private val logger = Logger.getLogger(RENAME_PATCH_NAME)

// Manifest attributes that hold a permission name.
private val PERMISSION_ATTRIBUTES = listOf(
    "android:permission", "android:readPermission", "android:writePermission",
)

/**
 * Installs the app under another package name, so it can sit next to the original app.
 *
 * Done in finalize, after every other patch (the updater adds a provider named after the package):
 * - the manifest package, the app's own content providers, permissions, task affinities and processes;
 * - the account type of the app's sync account, so it does not clash with the original app's;
 * - the strings in the code that name those providers and permissions, the package itself and its
 *   resources (android.resource://package/...).
 *
 * The GmsCore spoofing data in the manifest keeps the original package name on purpose.
 */
@Suppress("unused")
val changePackageNamePatch = patch(
    name = RENAME_PATCH_NAME,
    description = "Installs the app under another package name (by default autobuilds.<package>), " +
        "so it can be installed next to the original app.",
    default = false,
) {
    compatibleWith(*SUPPORTED_APPS)

    val packageNameOption by stringOption(
        key = "packageName",
        default = null,
        title = "Package name",
        description = "The new package name. Empty: $RENAMED_PACKAGE_PREFIX followed by the original package name.",
    ) { value -> value.isNullOrBlank() || (value.length <= 255 && PACKAGE_NAME.matches(value)) }

    execute {
        val from = packageMetadata.packageName
        val to = targetPackageName(from, packageNameOption)
        if (to == from) throw PatchException("The new package name is the original one: $from")
    }

    finalize {
        val from = packageMetadata.packageName
        val to = targetPackageName(from, packageNameOption)

        val renamed = renameManifest(from, to)
        renameAccountTypes(from, to)
        val replaced = renameCodeStrings(from, to, renamed)
        logger.info("Renamed $from to $to: ${renamed.size} manifest names, $replaced strings in the code")
    }
}

internal fun targetPackageName(from: String, option: String?): String {
    val to = option?.trim()?.takeIf { it.isNotEmpty() } ?: "$RENAMED_PACKAGE_PREFIX$from"
    if (!PACKAGE_NAME.matches(to)) throw PatchException("Invalid package name: $to")
    return to
}

/** Replaces [from] at the start of a name ("from" or "from.x"), or returns null when it is not there. */
private fun String.renamedPrefix(from: String, to: String): String? = when {
    this == from -> to
    startsWith("$from.") || startsWith("$from:") -> to + substring(from.length)
    else -> null
}

/**
 * Renames the package in the manifest and returns the old names of the app's providers and
 * permissions with their new names, for the code that names them.
 */
private fun renameManifest(from: String, to: String): Map<String, String> {
    val renamed = LinkedHashMap<String, String>()

    resourceXml("AndroidManifest.xml").use { manifest ->
        val root = manifest.root
        if (root.attribute("package") != from) {
            throw PatchException("AndroidManifest.xml is not the package $from")
        }
        root.setAttribute("package", to)

        manifest.elements().forEach { element ->
            when (element.tag) {
                // The app's own permissions, and the ones it uses of them.
                "permission", "permission-tree", "permission-group", "uses-permission", "uses-permission-sdk-23" ->
                    element.attribute("android:name")?.renamedPrefix(from, to)?.let { new ->
                        renamed[element.attribute("android:name")!!] = new
                        element.setAttribute("android:name", new)
                    }

                "provider" -> element.attribute("android:authorities")?.let { authorities ->
                    // A provider of a library may have an authority without the package name: it would
                    // clash with the original app's (INSTALL_FAILED_CONFLICTING_PROVIDER).
                    val new = authorities.split(';').joinToString(";") { authority ->
                        val newAuthority = authority.renamedPrefix(from, to) ?: "$to.$authority"
                        renamed[authority] = newAuthority
                        newAuthority
                    }
                    element.setAttribute("android:authorities", new)
                }
            }

            PERMISSION_ATTRIBUTES.forEach { attribute ->
                element.attribute(attribute)?.renamedPrefix(from, to)?.let { new ->
                    renamed[element.attribute(attribute)!!] = new
                    element.setAttribute(attribute, new)
                }
            }

            // A shared task affinity or process would mix this app with the original one.
            element.attribute("android:taskAffinity")?.renamedPrefix(from, to)?.let {
                element.setAttribute("android:taskAffinity", it)
            }
            element.attribute("android:process")?.renamedPrefix(from, to)?.let {
                element.setAttribute("android:process", it)
            }
        }
    }
    return renamed
}

/**
 * Gives the app's sync account a type of its own: two authenticators of one account type cannot be
 * installed together, and the code names the type too (renamed with the package by [renameCodeStrings]).
 */
private fun renameAccountTypes(from: String, to: String) {
    val stringNames = mutableSetOf<String>()

    listDecodableFiles("res/xml").filter { it.endsWith(".xml") }.forEach { path ->
        val document = resourceXmlOrNull(path) ?: return@forEach
        document.use { xml ->
            val root = xml.root
            if (root.tag != "account-authenticator" && root.tag != "sync-adapter") return@use
            val accountType = root.attribute("android:accountType") ?: return@use
            when {
                accountType == from -> root.setAttribute("android:accountType", to)
                accountType.startsWith("@string/") -> stringNames += accountType.removePrefix("@string/")
            }
        }
    }

    if (stringNames.isEmpty()) return
    resourceXml("res/values/strings.xml").use { strings ->
        stringNames.forEach { name ->
            val resource = strings.resourceOrNull(name) ?: return@forEach
            if (resource.text == from) resource.text = to
        }
    }
}

/**
 * Renames the strings in the code that name what [renameManifest] renamed: provider authorities
 * (also as content:// URIs and as the start of the names built on them), permissions, the package
 * itself and its resource URIs. Returns the number of strings replaced.
 */
private fun renameCodeStrings(from: String, to: String, renamed: Map<String, String>): Int {
    val authorities = renamed.keys
    val resourceUri = "android.resource://$from/"

    fun renamedName(value: String): String? {
        renamed[value]?.let { return it }
        // Names built on an authority: "com.app.provider.files.MEDIA_URI", "com.app.provider.files/path".
        for ((old, new) in renamed) {
            if (value.startsWith("$old.") || value.startsWith("$old/")) return new + value.substring(old.length)
        }
        return null
    }

    // "from." on its own is a prefix the code builds names on. Next to an authority it builds an
    // authority, so it is renamed; elsewhere it usually tests class names, which keep the package.
    fun buildsAuthorities(method: com.android.tools.smali.dexlib2.iface.Method): Boolean =
        method.implementation?.instructions?.any { instruction ->
            val string = ((instruction as? ReferenceInstruction)?.reference as? StringReference)?.string
            string != null && (string in authorities || authorities.any { string.startsWith("content://$it") })
        } == true

    return replaceStrings(
        string(from),
        string("$from.", StringComparisonType.STARTS_WITH),
        string("content://", StringComparisonType.STARTS_WITH),
        string(resourceUri, StringComparisonType.STARTS_WITH),
        *authorities.filterNot { it.startsWith("$from.") }.map { string(it, StringComparisonType.STARTS_WITH) }
            .toTypedArray(),
    ) { method, _, value ->
        when {
            // The package itself: the code names the app (its account type, share sheet, MediaStore owner),
            // and patches that spoof the signature compare it to the installed package.
            value == from -> to
            value == "$from." -> if (buildsAuthorities(method)) "$to." else null
            value.startsWith(resourceUri) -> "android.resource://$to/" + value.substring(resourceUri.length)
            value.startsWith("content://") -> {
                val rest = value.substring("content://".length)
                renamedName(rest)?.let { "content://$it" }
                    ?: renamed[rest.substringBefore('/')]?.let { "content://$it/" + rest.substringAfter('/', "") }
            }
            else -> renamedName(value)
        }
    }
}
