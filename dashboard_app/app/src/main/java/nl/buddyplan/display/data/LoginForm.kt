package nl.buddyplan.display.data

/** The checks and texts of the login on the tab 'Connectie' (REQ-DSH-015). */
object LoginForm {
    const val FIELDS_REQUIRED = "Vul gebruikersnaam en wachtwoord in"
    const val BUSY = "Bezig met inloggen…"
    const val SUCCESS = "Succesvol ingelogd"
    const val FAILED = "Inloggen mislukt. Controleer URL en gegevens."

    /** The server URL as it is kept: without spaces around it or a trailing '/'. */
    fun normalizeServerUrl(raw: String): String = raw.trim().trimEnd('/')

    /** The message for fields that keep the login from starting, or null when it can start. */
    fun validate(username: String, password: String): String? =
        if (username.isBlank() || password.isBlank()) FIELDS_REQUIRED else null
}
