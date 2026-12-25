package nl.buddyplan.display

import android.app.Activity
import android.app.PendingIntent
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import androidx.core.content.pm.PackageInfoCompat
import nl.buddyplan.display.update.ReleaseUpdate
import nl.buddyplan.display.data.api.ApiClient
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.util.concurrent.TimeUnit

object DashboardUpgradeManager {

    sealed class InstallResult {
        data object Started : InstallResult()
        data class Failed(val message: String) : InstallResult()
    }

    private val http: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(30, TimeUnit.SECONDS)
            .readTimeout(5, TimeUnit.MINUTES)
            .followRedirects(true) // GitHub sends release files from another host
            .build()
    }

    /** The installed app's versionCode, which the release's version_code is compared with (REQ-DSH-043). */
    fun installedVersionCode(context: Context): Long = try {
        PackageInfoCompat.getLongVersionCode(context.packageManager.getPackageInfo(context.packageName, 0))
    } catch (_: Exception) {
        0L
    }

    fun installedVersionName(context: Context): String = try {
        context.packageManager.getPackageInfo(context.packageName, 0).versionName ?: "onbekend"
    } catch (_: Exception) {
        "onbekend"
    }

    /**
     * Asks the server for its release (REQ-BE-076) and reads that release's manifest from GitHub
     * (REQ-BE-077); says what it means for the installed app (REQ-DSH-050).
     */
    suspend fun checkRelease(context: Context): ReleaseUpdate.Outcome = withContext(Dispatchers.IO) {
        val version = try {
            ApiClient.getApi(context).getAppVersion().version
        } catch (_: Exception) {
            return@withContext ReleaseUpdate.Outcome.Failed(ReleaseUpdate.MSG_SERVER_FAILED)
        }
        if (version.isNullOrBlank()) return@withContext ReleaseUpdate.Outcome.NoServerVersion
        val manifest = try {
            http.newCall(Request.Builder().url(ReleaseUpdate.manifestUrl(version)).build()).execute().use { response ->
                when {
                    response.code == 404 -> null
                    !response.isSuccessful -> return@withContext ReleaseUpdate.Outcome.Failed(ReleaseUpdate.MSG_GITHUB_FAILED)
                    else -> response.body?.string()
                }
            }
        } catch (_: Exception) {
            return@withContext ReleaseUpdate.Outcome.Failed(ReleaseUpdate.MSG_GITHUB_FAILED)
        }
        ReleaseUpdate.decide(version, manifest, installedVersionCode(context))
    }

    fun canInstallPackages(context: Context): Boolean {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            return context.packageManager.canRequestPackageInstalls()
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.JELLY_BEAN_MR1) {
            return try {
                @Suppress("DEPRECATION")
                Settings.Secure.getInt(
                    context.contentResolver,
                    Settings.Secure.INSTALL_NON_MARKET_APPS,
                    0,
                ) == 1
            } catch (_: Exception) {
                true
            }
        }
        return true
    }

    /** Opens the system screen where the user can allow APK installs for this app. */
    fun openInstallPermissionSettings(activity: Activity): Boolean {
        val candidates = buildInstallPermissionIntents(activity)
        for (intent in candidates) {
            if (intent.resolveActivity(activity.packageManager) == null) continue
            try {
                activity.startActivity(intent)
                return true
            } catch (_: ActivityNotFoundException) {
                // try next fallback
            }
        }
        return false
    }

    private fun buildInstallPermissionIntents(activity: Activity): List<Intent> {
        val pkg = activity.packageName
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            return listOf(
                Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES).apply {
                    data = Uri.parse("package:$pkg")
                },
                Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES),
                Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
                    data = Uri.fromParts("package", pkg, null)
                },
            )
        }
        return listOf(
            Intent(Settings.ACTION_SECURITY_SETTINGS),
            Intent(Settings.ACTION_SETTINGS),
            Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
                data = Uri.fromParts("package", pkg, null)
            },
        )
    }

    /**
     * Downloads the release's APK and keeps it only when its size and SHA-256 are the manifest's
     * (REQ-DSH-043); null after a network failure, [ReleaseUpdate.BAD_FILE] when it does not match.
     */
    suspend fun downloadApk(context: Context, release: ReleaseUpdate.ReleaseFile): File? = withContext(Dispatchers.IO) {
        val file = File(context.cacheDir, "buddyplan-dashboard-update.apk")
        try {
            http.newCall(Request.Builder().url(release.url).build()).execute().use { response ->
                if (!response.isSuccessful) return@withContext null
                val body = response.body ?: return@withContext null
                file.outputStream().use { out ->
                    body.byteStream().use { input ->
                        val buffer = ByteArray(64 * 1024)
                        var total = 0L
                        while (true) {
                            val n = input.read(buffer)
                            if (n < 0) break
                            total += n
                            if (total > release.size) break
                            out.write(buffer, 0, n)
                        }
                    }
                }
            }
            val sha = file.inputStream().use { ReleaseUpdate.sha256Hex(it) }
            if (!ReleaseUpdate.matches(release, file.length(), sha)) {
                file.delete()
                return@withContext ReleaseUpdate.BAD_FILE
            }
            file
        } catch (_: Exception) {
            file.delete()
            null
        }
    }

    fun installApk(activity: Activity, apkFile: File, serverVersion: Int): InstallResult {
        if (installWithPackageInstaller(activity, apkFile, serverVersion)) {
            return InstallResult.Started
        }
        return installWithIntent(activity, apkFile, serverVersion)
    }

    private fun installWithPackageInstaller(
        activity: Activity,
        apkFile: File,
        serverVersion: Int,
    ): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.LOLLIPOP) return false
        return try {
            val packageInstaller = activity.packageManager.packageInstaller
            val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
            val sessionId = packageInstaller.createSession(params)
            val session = packageInstaller.openSession(sessionId)
            apkFile.inputStream().use { input ->
                session.openWrite("package", 0, apkFile.length()).use { output ->
                    input.copyTo(output)
                    session.fsync(output)
                }
            }
            val callbackIntent = Intent(activity, InstallConfirmActivity::class.java)
            val pendingFlags = PendingIntent.FLAG_UPDATE_CURRENT or
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0
            val pendingIntent = PendingIntent.getActivity(
                activity,
                sessionId,
                callbackIntent,
                pendingFlags,
            )
            AppPreferences.setPendingUpgradeVersion(activity, serverVersion)
            session.commit(pendingIntent.intentSender)
            session.close()
            UpgradeInstallState.markAwaitingConfirm(activity)
            true
        } catch (_: Exception) {
            UpgradeInstallState.clear(activity)
            false
        }
    }

    private fun installWithIntent(
        activity: Activity,
        apkFile: File,
        serverVersion: Int,
    ): InstallResult {
        val uri = FileProvider.getUriForFile(
            activity,
            "${activity.packageName}.fileprovider",
            apkFile,
        )
        val intents = buildList {
            add(Intent(Intent.ACTION_VIEW))
            @Suppress("DEPRECATION")
            add(Intent(Intent.ACTION_INSTALL_PACKAGE))
        }.map { intent ->
            intent.setDataAndType(uri, "application/vnd.android.package-archive")
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            intent
        }

        for (intent in intents) {
            if (intent.resolveActivity(activity.packageManager) == null) continue
            return try {
                AppPreferences.setPendingUpgradeVersion(activity, serverVersion)
                UpgradeInstallState.markAwaitingConfirm(activity)
                activity.startActivity(intent)
                InstallResult.Started
            } catch (_: ActivityNotFoundException) {
                AppPreferences.clearPendingUpgradeVersion(activity)
                continue
            }
        }

        AppPreferences.clearPendingUpgradeVersion(activity)
        return InstallResult.Failed("Geen app gevonden om de update te installeren.")
    }
}
