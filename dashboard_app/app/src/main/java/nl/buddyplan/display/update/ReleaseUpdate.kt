package nl.buddyplan.display.update

import com.google.gson.Gson
import com.google.gson.annotations.SerializedName
import java.io.InputStream
import java.security.MessageDigest

/**
 * Updates from the Buddyplan GitHub release of the server's version (REQ-DSH-050, REQ-DSH-043,
 * REQ-BE-076, REQ-BE-077). Plain Kotlin, so the JVM tests cover it; DashboardUpgradeManager does the I/O.
 */
object ReleaseUpdate {
    const val RELEASES_URL = "https://github.com/dennisyakkz/buddyplan/releases/download"
    const val MANIFEST_FORMAT = 1
    /** How often the app checks by itself while logged in. */
    const val AUTO_CHECK_INTERVAL_MS = 60L * 60L * 1000L
    const val MAX_APK_SIZE = 128L * 1024L * 1024L

    const val MSG_LOGIN_FIRST = "Log eerst in via de tab Connectie."
    const val MSG_CHECKING = "Bezig met controleren…"
    const val MSG_SERVER_FAILED = "Controleren mislukt. Controleer server-URL en login."
    const val MSG_GITHUB_FAILED = "Controleren mislukt. Controleer de internetverbinding."
    const val MSG_NO_SERVER_VERSION = "Deze server heeft geen releaseversie."
    const val MSG_BAD_FILE = "De update is niet geïnstalleerd: het bestand klopt niet."
    const val MSG_AVAILABLE = "Update beschikbaar."
    const val MSG_LATEST = "Je gebruikt de nieuwste versie."

    /** What DashboardUpgradeManager.downloadApk gives for a download that is not the manifest's file. */
    val BAD_FILE = java.io.File("/dev/null/buddyplan-bad-file")

    fun msgNoRelease(version: String) = "Er staat geen update klaar voor versie $version."
    fun question(version: String) = "Nieuwe versie $version installeren?"

    fun manifestUrl(version: String) = "$RELEASES_URL/v$version/manifest.json"

    data class ReleaseFile(
        val url: String = "",
        val size: Long = 0,
        val sha256: String = "",
        @SerializedName("version_code") val versionCode: Int = 0,
    )

    data class Manifest(
        val format: Int = 0,
        val version: String = "",
        val dashboard: ReleaseFile? = null,
    )

    sealed class Outcome {
        data object NoServerVersion : Outcome()
        data class NoRelease(val version: String) : Outcome()
        data object Latest : Outcome()
        data object BadFile : Outcome()
        data class Failed(val message: String) : Outcome()
        data class Offer(val version: String, val file: ReleaseFile) : Outcome()
    }

    fun message(outcome: Outcome): String = when (outcome) {
        Outcome.NoServerVersion -> MSG_NO_SERVER_VERSION
        is Outcome.NoRelease -> msgNoRelease(outcome.version)
        Outcome.Latest -> MSG_LATEST
        Outcome.BadFile -> MSG_BAD_FILE
        is Outcome.Failed -> outcome.message
        is Outcome.Offer -> MSG_AVAILABLE
    }

    private val versionRe = Regex("""^\d+\.\d+\.\d+$""")

    /**
     * What the manifest of release [serverVersion] (null: not found) means for an app at
     * [installedCode]: only a higher versionCode is offered, from a manifest of exactly that version.
     */
    fun decide(serverVersion: String?, manifestJson: String?, installedCode: Long): Outcome {
        if (serverVersion.isNullOrBlank()) return Outcome.NoServerVersion
        if (!versionRe.matches(serverVersion)) return Outcome.NoServerVersion
        if (manifestJson == null) return Outcome.NoRelease(serverVersion)
        val manifest = try {
            Gson().fromJson(manifestJson, Manifest::class.java)
        } catch (_: Exception) {
            null
        } ?: return Outcome.BadFile
        val file = manifest.dashboard
        if (manifest.format != MANIFEST_FORMAT || manifest.version != serverVersion || file == null) {
            return Outcome.BadFile
        }
        if (!file.url.startsWith("https://") || file.size <= 0 || file.size > MAX_APK_SIZE ||
            file.versionCode <= 0 || !Regex("^[0-9a-fA-F]{64}$").matches(file.sha256)
        ) {
            return Outcome.BadFile
        }
        if (file.versionCode <= installedCode) return Outcome.Latest
        return Outcome.Offer(serverVersion, file)
    }

    /** Whether a downloaded APK of [size] bytes with this [sha256Hex] is the manifest's file. */
    fun matches(file: ReleaseFile, size: Long, sha256Hex: String): Boolean =
        size == file.size && sha256Hex.equals(file.sha256, ignoreCase = true)

    fun sha256Hex(input: InputStream): String {
        val digest = MessageDigest.getInstance("SHA-256")
        val buffer = ByteArray(64 * 1024)
        while (true) {
            val n = input.read(buffer)
            if (n < 0) break
            digest.update(buffer, 0, n)
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    /**
     * When the app checks by itself, and which version was put off with 'Later': kept for the
     * process, so it is asked again after a restart or a check by hand.
     */
    class Schedule(private val now: () -> Long = System::currentTimeMillis) {
        private var lastAuto: Long? = null
        var dismissed: String? = null
            private set

        fun dueForAutoCheck(): Boolean {
            val last = lastAuto
            if (last != null && now() - last < AUTO_CHECK_INTERVAL_MS) return false
            lastAuto = now()
            return true
        }

        fun later(version: String) {
            dismissed = version
        }

        fun checkedByHand() {
            dismissed = null
        }

        /** Whether a check by itself should ask about [outcome]. */
        fun askAfterAutoCheck(outcome: Outcome): Boolean = outcome is Outcome.Offer && outcome.version != dismissed
    }

    /** The one schedule of the running app. */
    val schedule = Schedule()
}
