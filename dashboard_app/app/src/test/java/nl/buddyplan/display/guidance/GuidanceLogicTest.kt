package nl.buddyplan.display.guidance

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.LocalDateTime

/** VER-TAB-060 .. 063: the rules behind the tablet's 'now' screens; the screens are demonstrated. */
class GuidanceLogicTest {

    private fun occ(id: Int = 7, vararg steps: String, mode: String? = null, state: String = "due", step: Int? = null, later: Boolean = true) =
        OccurrenceDto(
            task_id = id, date = "2026-12-25", title = "Taak $id", state = state, step_mode = mode,
            steps = steps.mapIndexed { i, t -> StepDto(100 + i, t) }, current_step = step, later_allowed = later,
        )

    private fun person(id: Int, now: OccurrenceDto?, display: String = "card", auto: Boolean = true) =
        GuidancePersonDto(person_id = id, name = "P$id", now = now, settings = GuidanceSettingsDto(now_display = display, now_auto = auto))

    private fun labels(screen: NowScreen, o: OccurrenceDto?) = GuidanceLogic.buttons(screen, o).map { it.label }

    @Test
    fun buttonsOfTheNowScreen() {
        assertEquals(listOf("Klaar", "Later", "Lukt niet"), labels(NowScreen.Main, occ()))
        assertEquals(listOf("Klaar", "Lukt niet"), labels(NowScreen.Main, occ(later = false)))
        assertEquals(listOf("Start", "Later", "Lukt niet"), labels(NowScreen.Main, occ(7, "Een", mode = "steps")))
        assertEquals(listOf("Ja, ik ben bezig", "Klaar", "Lukt niet"), labels(NowScreen.AreYou, occ()))
        assertEquals(listOf("Ja", "Nee"), labels(NowScreen.HelpAsk, occ()))
    }

    @Test
    fun screenByState() {
        assertEquals(NowScreen.Main, GuidanceLogic.screen(person(1, occ()), false, false))
        assertEquals(NowScreen.Steps, GuidanceLogic.screen(person(1, occ(7, "Een", "Twee", mode = "steps", state = "started", step = 1)), false, false))
        assertEquals(NowScreen.Main, GuidanceLogic.screen(person(1, occ(7, "Een", mode = "steps", state = "paused", step = 0)), false, false))
        assertEquals(NowScreen.Explanation, GuidanceLogic.screen(person(1, occ(7, "Een", mode = "explain")), false, false))
        assertEquals(NowScreen.AreYou, GuidanceLogic.screen(person(1, occ().copy(asking = true)), false, false))
        assertEquals(NowScreen.HelpAsk, GuidanceLogic.screen(person(1, occ()), true, false))
        assertEquals(NowScreen.Caregiver, GuidanceLogic.screen(person(1, occ().copy(cant = "waiting")), false, false))
        assertEquals(NowScreen.Choices, GuidanceLogic.screen(person(1, null), false, false))
        assertEquals(NowScreen.Compliment, GuidanceLogic.screen(person(1, occ()), false, true))
    }

    @Test
    fun fullScreenOrder() {
        val a = person(1, occ(7), display = "full")
        val b = person(2, occ(8), display = "full")
        val seen = mapOf(GuidanceLogic.key(1, occ(7)) to 20L, GuidanceLogic.key(2, occ(8)) to 10L)
        assertEquals(2, GuidanceLogic.fullPerson(listOf(a, b), seen, null, null)?.person_id)
        assertEquals(1, GuidanceLogic.fullPerson(listOf(a, b), seen, 1, null)?.person_id)
        val card = person(3, occ(9))
        assertNull(GuidanceLogic.fullPerson(listOf(card), emptyMap(), null, null))
        assertEquals(3, GuidanceLogic.fullPerson(listOf(card), emptyMap(), 3, null)?.person_id)
        assertNull(GuidanceLogic.fullPerson(listOf(person(4, occ(), display = "full", auto = false)), emptyMap(), null, null))
        assertEquals(5, GuidanceLogic.fullPerson(listOf(person(5, null)), emptyMap(), null, 5)?.person_id)
    }

    @Test
    fun complimentTone() {
        assertEquals("Goed gedaan, Sam!", GuidanceLogic.compliment("rustig", "Sam"))
        assertEquals("Top, klaar!", GuidanceLogic.compliment("direct", "Sam"))
        assertEquals("Joepie, Sam! Weer een ster erbij!", GuidanceLogic.compliment("speels", "Sam"))
    }

    @Test
    fun timerAndTimeBar() {
        val o = occ(7, "Een", mode = "steps", state = "started", step = 0).copy(
            steps = listOf(StepDto(1, "Een", timer_seconds = 60)), step_started_at = "2026-12-25T08:00:00",
            due_at = "2026-12-25T08:00:00", deadline = "2026-12-25T08:10:00",
        )
        val at = LocalDateTime.parse("2026-12-25T08:00:15")
        assertEquals(45L, GuidanceLogic.timerLeft(o, at))
        assertEquals(0L, GuidanceLogic.timerLeft(o, at.plusMinutes(5)))
        assertEquals(0.025f, GuidanceLogic.timeBar(o, at)!!, 0.001f)
        assertNull(GuidanceLogic.timeBar(o.copy(deadline = null), at))
        assertEquals("Over 10 minuten weer", GuidanceLogic.minutesText(10))
    }
}
