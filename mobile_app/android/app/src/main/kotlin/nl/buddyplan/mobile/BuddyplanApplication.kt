package nl.buddyplan.mobile

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Build
import android.util.Log
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions
import org.json.JSONObject

/**
 * Starts Firebase with the values the app got from its own backend (REQ-MOB-060), so that a
 * notification also arrives and can be tapped while the app is closed. The app has no
 * google-services.json: every backend uses its own Firebase project (REQ-BE-100, REQ-BE-105).
 */
class BuddyplanApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        startFirebase()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val channel = NotificationChannel(CHANNEL_ID, "Meldingen", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "Taken die op bevestiging wachten en andere meldingen van Buddyplan"
        }
        getSystemService(NotificationManager::class.java)?.createNotificationChannel(channel)
    }

    private fun startFirebase() {
        // Written by the Dart side through shared_preferences ('flutter.' prefix)
        val json = getSharedPreferences("FlutterSharedPreferences", MODE_PRIVATE)
            .getString("flutter.$OPTIONS_KEY", null) ?: return
        try {
            if (FirebaseApp.getApps(this).isNotEmpty()) return
            val values = JSONObject(json)
            val options = FirebaseOptions.Builder()
                .setProjectId(values.getString("project_id"))
                .setApplicationId(values.getString("app_id"))
                .setApiKey(values.getString("api_key"))
                .setGcmSenderId(values.getString("sender_id"))
                .build()
            FirebaseApp.initializeApp(this, options)
        } catch (e: Exception) {
            // Without Firebase the app works as before, without notifications
            Log.w(TAG, "Firebase could not start", e)
        }
    }

    companion object {
        const val CHANNEL_ID = "buddyplan"
        const val OPTIONS_KEY = "push_firebase_options"
        private const val TAG = "BuddyplanApplication"
    }
}
