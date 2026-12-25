package nl.buddyplan.display.guidance

import java.time.Duration
import java.time.LocalDateTime

/** REQ-BE-187: the answer of GET /api/guidance. Nullable where Gson may leave a field out. */
data class GuidanceDto(
    val revision: String? = null,
    val date: String? = null,
    val persons: List<GuidancePersonDto>? = null,
)

data class GuidancePersonDto(
    val person_id: Int,
    val name: String = "",
    val now: OccurrenceDto? = null,
    val next: OccurrenceDto? = null,
    val choices: List<OccurrenceDto>? = null,
    val coming: List<OccurrenceDto>? = null,
    val settings: GuidanceSettingsDto? = null,
    val signal: Int = 0,
)

data class GuidanceSettingsDto(
    val now_display: String? = "card",
    val now_auto: Boolean = true,
    val chooser: String? = "system",
    val show_next: Boolean = false,
    val tone: String? = "rustig",
)

data class OccurrenceDto(
    val task_id: Int,
    val date: String? = null,
    val title: String = "",
    val icon: String? = null,
    val state: String? = null,
    val step_mode: String? = null,
    val steps: List<StepDto>? = null,
    val current_step: Int? = null,
    val step_started_at: String? = null,
    val due_at: String? = null,
    val deadline: String? = null,
    val later_allowed: Boolean = false,
    val later_minutes: Int = 0,
    val asking: Boolean = false,
    val cant: String? = null,
    val helper: String? = null,
)

data class StepDto(
    val id: Int,
    val text: String = "",
    val icon: String? = null,
    val photo_url: String? = null,
    val timer_seconds: Int? = null,
)

data class ActionResultDto(val status: String? = null, val minutes: Int = 0)

/** What the 'now' screen shows: one of these, by the occurrence's state (REQ-DSH-060 .. 062). */
enum class NowScreen { Main, Steps, Explanation, AreYou, HelpAsk, HelpVoice, Caregiver, Choices, Compliment }

/** The buttons of a screen, by their action on the server; "step" is 'Klaar' on a step. */
data class NowButton(val action: String, val label: String, val primary: Boolean)

/** The rules of task guidance on a dashboard, without Android, for the JVM tests. */
object GuidanceLogic {

    fun steps(o: OccurrenceDto): List<StepDto> = o.steps.orEmpty()

    fun inSteps(o: OccurrenceDto): Boolean =
        o.state == "started" && o.step_mode == "steps" && o.current_step != null && o.current_step < steps(o).size

    /** The screen for a person; [asked] is 'Zal ik je helpen?' shown after 'Lukt niet' here. */
    fun screen(p: GuidancePersonDto, asked: Boolean, praising: Boolean): NowScreen {
        if (praising) return NowScreen.Compliment
        val o = p.now ?: return NowScreen.Choices
        return when {
            o.cant == "offered" || asked -> NowScreen.HelpAsk
            o.cant == "waiting" -> NowScreen.Caregiver
            o.cant == "helping" && steps(o).isEmpty() -> NowScreen.HelpVoice
            inSteps(o) -> NowScreen.Steps
            o.asking -> NowScreen.AreYou
            o.step_mode == "explain" -> NowScreen.Explanation
            else -> NowScreen.Main
        }
    }

    /** REQ-DSH-060 .. 062: the buttons of a screen. The tablet has no voice buddy, so 'Ja' always goes
     *  through the steps; without steps it tells the caregiver, as 'Nee' does. */
    fun buttons(screen: NowScreen, o: OccurrenceDto?): List<NowButton> = when (screen) {
        NowScreen.Main -> buildList {
            val withSteps = o != null && o.step_mode == "steps" && steps(o).isNotEmpty()
            add(if (withSteps) NowButton("start", "Start", true) else NowButton("done", "Klaar", true))
            if (o?.later_allowed == true) add(NowButton("later", "Later", false))
            add(NowButton("cant", "Lukt niet", false))
        }
        NowScreen.Explanation -> buildList {
            add(NowButton("done", "Klaar", true))
            if (o?.later_allowed == true) add(NowButton("later", "Later", false))
            add(NowButton("cant", "Lukt niet", false))
        }
        NowScreen.Steps -> listOf(NowButton("step", "Klaar", true))
        NowScreen.AreYou -> listOf(
            NowButton("busy", "Ja, ik ben bezig", false),
            NowButton("done", "Klaar", true),
            NowButton("cant", "Lukt niet", false),
        )
        NowScreen.HelpAsk -> listOf(NowButton("help", "Ja", true), NowButton("decline", "Nee", false))
        NowScreen.HelpVoice -> listOf(NowButton("done", "Klaar", true), NowButton("decline", "Lukt niet", false))
        NowScreen.Caregiver -> listOf(NowButton("done", "Klaar", true))
        NowScreen.Choices, NowScreen.Compliment -> emptyList()
    }

    /** The person whose full 'now' screen is up: the one being praised, one opened by a tap, else the
     *  first of those with 'full screen, automatically' to have become 'now' (REQ-DSH-060). */
    fun fullPerson(
        persons: List<GuidancePersonDto>,
        seen: Map<String, Long>,
        opened: Int?,
        praised: Int?,
    ): GuidancePersonDto? {
        persons.firstOrNull { it.person_id == praised }?.let { return it }
        val active = persons.filter { it.now != null || !it.choices.isNullOrEmpty() }
        active.firstOrNull { it.person_id == opened }?.let { return it }
        return active
            .filter { it.settings?.now_display == "full" && it.settings.now_auto }
            .minByOrNull { p -> p.now?.let { seen[key(p.person_id, it)] } ?: 0L }
    }

    fun key(personId: Int, o: OccurrenceDto) = "$personId:${o.task_id}:${o.date}"

    /** REQ-DSH-063: the compliment in the profile's tone. */
    fun compliment(tone: String?, name: String): String = when (tone) {
        "direct" -> "Top, klaar!"
        "speels" -> "Joepie, $name! Weer een ster erbij!"
        else -> "Goed gedaan, $name!"
    }

    fun parse(value: String?): LocalDateTime? = try {
        value?.let { LocalDateTime.parse(it) }
    } catch (_: Exception) {
        null
    }

    /** Seconds left of the current step's timer at [now], or null without one. */
    fun timerLeft(o: OccurrenceDto, now: LocalDateTime): Long? {
        val step = steps(o).getOrNull(o.current_step ?: return null) ?: return null
        val seconds = step.timer_seconds ?: return null
        val started = parse(o.step_started_at) ?: return null
        return Duration.between(now, started.plusSeconds(seconds.toLong())).seconds.coerceAtLeast(0)
    }

    /** How far the time from due to deadline has gone, 0..1, or null without a deadline. */
    fun timeBar(o: OccurrenceDto, now: LocalDateTime): Float? {
        val due = parse(o.due_at) ?: return null
        val end = parse(o.deadline) ?: return null
        val total = Duration.between(due, end).seconds
        if (total <= 0) return null
        return (Duration.between(due, now).seconds.toFloat() / total).coerceIn(0f, 1f)
    }

    fun minutesText(minutes: Int) = "Over $minutes minuten weer"

    const val CAREGIVER = "Je begeleider krijgt een bericht"
    const val HELP_ASK = "Zal ik je helpen?"
    const val ARE_YOU = "Lukt het?"
    const val PICK = "Wat ga je nu doen?"
    const val HELP_VOICE = "Vraag je buddy om hulp: zeg het wekwoord en vertel wat er niet lukt."

    fun coming(helper: String?) = "${helper ?: "Je begeleider"} komt helpen"
}
