package nl.buddyplan.display.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** REQ-DSH-015: the checks and texts of the login. */
class LoginFormTest {

    @Test
    fun serverUrlIsKeptWithoutTrailingSlash() {
        assertEquals("https://planner.example", LoginForm.normalizeServerUrl(" https://planner.example/ "))
        assertEquals("http://192.0.2.10:8000", LoginForm.normalizeServerUrl("http://192.0.2.10:8000//"))
        assertEquals("", LoginForm.normalizeServerUrl("  "))
    }

    @Test
    fun emptyUserNameOrPasswordKeepsTheLoginFromStarting() {
        assertEquals("Vul gebruikersnaam en wachtwoord in", LoginForm.validate("", "geheim"))
        assertEquals("Vul gebruikersnaam en wachtwoord in", LoginForm.validate("ouder", " "))
        assertNull(LoginForm.validate("ouder", "geheim"))
    }

    @Test
    fun messagesMatchTheRequirement() {
        assertEquals("Succesvol ingelogd", LoginForm.SUCCESS)
        assertEquals("Inloggen mislukt. Controleer URL en gegevens.", LoginForm.FAILED)
    }
}
