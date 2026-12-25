package nl.buddyplan.display.update

import nl.buddyplan.display.update.ReleaseUpdate.Outcome
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ReleaseUpdateTest {
    private val sha = "ab".repeat(32)

    private fun manifest(
        version: String = "0.12.0",
        format: Int = 1,
        code: Int = 1200,
        url: String = "https://github.com/dennisyakkz/buddyplan/releases/download/v0.12.0/buddyplan-dashboard-0.12.0.apk",
        size: Long = 1000,
        sha256: String = sha,
    ) = """{"format":$format,"version":"$version","dashboard":{"url":"$url","size":$size,"sha256":"$sha256","version_code":$code},
        |"echo":{"url":"https://example.test/e","size":1,"sha256":"$sha"}}""".trimMargin()

    // VER-TAB-004 (REQ-DSH-050, REQ-DSH-043): the manifest of the server's release is read from GitHub.
    @Test
    fun manifestOfTheServersVersionIsTakenFromGitHub() {
        assertEquals(
            "https://github.com/dennisyakkz/buddyplan/releases/download/v0.12.0/manifest.json",
            ReleaseUpdate.manifestUrl("0.12.0"),
        )
    }

    // VER-TAB-004 (REQ-DSH-043): only a higher versionCode is offered.
    @Test
    fun onlyAHigherVersionCodeIsOffered() {
        val offer = ReleaseUpdate.decide("0.12.0", manifest(), 1100)
        assertTrue(offer is Outcome.Offer)
        assertEquals("0.12.0", (offer as Outcome.Offer).version)
        assertEquals(1200, offer.file.versionCode)
        assertEquals(Outcome.Latest, ReleaseUpdate.decide("0.12.0", manifest(), 1200))
        assertEquals(Outcome.Latest, ReleaseUpdate.decide("0.12.0", manifest(), 1300))
    }

    // VER-TAB-004 (REQ-DSH-050): the messages of a dev server, a release without files and GitHub down.
    @Test
    fun outcomesAndTheirMessages() {
        assertEquals(Outcome.NoServerVersion, ReleaseUpdate.decide(null, null, 1100))
        assertEquals("Deze server heeft geen releaseversie.", ReleaseUpdate.message(Outcome.NoServerVersion))
        val none = ReleaseUpdate.decide("0.12.0", null, 1100)
        assertEquals(Outcome.NoRelease("0.12.0"), none)
        assertEquals("Er staat geen update klaar voor versie 0.12.0.", ReleaseUpdate.message(none))
        assertEquals("Controleren mislukt. Controleer de internetverbinding.", ReleaseUpdate.MSG_GITHUB_FAILED)
        assertEquals("Nieuwe versie 0.12.0 installeren?", ReleaseUpdate.question("0.12.0"))
    }

    // VER-TAB-004 (REQ-DSH-043): a manifest of another version or format, or with a bad file entry, is refused.
    @Test
    fun badManifestsAreRefused() {
        for (bad in listOf(
            manifest(version = "0.13.0"),
            manifest(format = 2),
            manifest(code = 0),
            manifest(url = "http://example.test/x.apk"),
            manifest(size = 0),
            manifest(sha256 = "xyz"),
            "not json",
            """{"format":1,"version":"0.12.0"}""",
        )) {
            assertEquals(bad, Outcome.BadFile, ReleaseUpdate.decide("0.12.0", bad, 1100))
        }
    }

    // VER-TAB-004 (REQ-DSH-043): only a download with the manifest's size and SHA-256 is installed.
    @Test
    fun downloadMustMatchTheManifest() {
        val bytes = "apk bytes".toByteArray()
        val hex = ReleaseUpdate.sha256Hex(bytes.inputStream())
        val file = ReleaseUpdate.ReleaseFile("https://x", bytes.size.toLong(), hex.uppercase(), 1200)
        assertTrue(ReleaseUpdate.matches(file, bytes.size.toLong(), hex))
        assertFalse(ReleaseUpdate.matches(file, bytes.size + 1L, hex))
        assertFalse(ReleaseUpdate.matches(file, bytes.size.toLong(), sha))
    }

    // VER-TAB-004 (REQ-DSH-050): checks by itself at most once an hour; 'Later' holds until a check by hand.
    @Test
    fun scheduleChecksHourlyAndRemembersLater() {
        var now = 0L
        val s = ReleaseUpdate.Schedule { now }
        assertTrue(s.dueForAutoCheck())
        now += ReleaseUpdate.AUTO_CHECK_INTERVAL_MS - 1
        assertFalse(s.dueForAutoCheck())
        now += 1
        assertTrue(s.dueForAutoCheck())

        val offer = ReleaseUpdate.decide("0.12.0", manifest(), 1100)
        assertTrue(s.askAfterAutoCheck(offer))
        s.later("0.12.0")
        assertFalse(s.askAfterAutoCheck(offer))
        s.checkedByHand()
        assertTrue(s.askAfterAutoCheck(offer))
        assertFalse(s.askAfterAutoCheck(Outcome.Latest))
    }
}
