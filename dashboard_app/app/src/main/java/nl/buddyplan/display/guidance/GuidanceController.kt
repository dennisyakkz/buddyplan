package nl.buddyplan.display.guidance

import android.graphics.BitmapFactory
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.media.AudioManager
import android.media.ToneGenerator
import android.util.Log
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import nl.buddyplan.display.AppPreferences
import nl.buddyplan.display.MaterialIconHelper
import nl.buddyplan.display.R
import nl.buddyplan.display.data.api.ApiClient
import nl.buddyplan.display.ui.ColorPalette
import java.time.LocalDateTime

/**
 * Task guidance on the wall tablet (REQ-DSH-060 .. 063): the 'now' cards on top of the tasks and the
 * full 'now' screen with the steps, 'Later', 'Lukt het?', 'Lukt niet' and the compliment. It asks the
 * server every few seconds (REQ-BE-187) while the dashboard is in front.
 */
class GuidanceController(
    private val activity: AppCompatActivity,
    private val cards: LinearLayout,
    private val overlay: FrameLayout,
    private val onDone: () -> Unit,
) {
    private var view: GuidanceDto? = null
    private val signals = mutableMapOf<Int, Int>()
    private val pulseUntil = mutableMapOf<Int, Long>()
    private val seen = mutableMapOf<String, Long>()
    private val asked = mutableSetOf<Int>()
    private val fired = mutableSetOf<String>()
    private val photos = mutableMapOf<String, android.graphics.Bitmap?>()
    private var opened: Int? = null
    private var praise: Triple<Int, String, Long>? = null // person, text, until
    private var acting = false
    private var tone: ToneGenerator? = null

    fun start() {
        activity.lifecycleScope.launch {
            activity.repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch {
                    while (isActive) {
                        poll()
                        delay(POLL_MS)
                    }
                }
                launch {
                    while (isActive) {
                        tick()
                        delay(1000)
                    }
                }
            }
        }
    }

    fun refreshNow() {
        activity.lifecycleScope.launch { poll() }
    }

    private suspend fun poll() {
        if (AppPreferences.getAuthToken(activity).isNullOrBlank()) {
            if (view != null) {
                view = null
                render()
            }
            return
        }
        val got = try {
            ApiClient.getApi(activity).getGuidance(System.currentTimeMillis())
        } catch (e: Exception) {
            Log.w(TAG, "guidance: ${e.message}")
            return // the last answer stays on screen
        }
        if (got.revision != null && got.revision == view?.revision) return
        apply(got)
    }

    private fun apply(got: GuidanceDto) {
        val first = view == null
        val now = System.currentTimeMillis()
        var beep = false
        for (p in got.persons.orEmpty()) {
            val last = signals[p.person_id]
            if ((last != null && p.signal > last) || (last == null && !first && p.signal > 0)) {
                pulseUntil[p.person_id] = now + PULSE_MS // REQ-DSH-060: at a 'now' and each reminder
                if (enabled(p.person_id)) beep = true
            }
            signals[p.person_id] = p.signal
            val o = p.now
            if (o != null) {
                seen.getOrPut(GuidanceLogic.key(p.person_id, o)) { now }
                if (o.cant != "offered") asked.remove(p.person_id)
                o.steps.orEmpty().mapNotNull { it.photo_url }.forEach { loadPhoto(it) }
            } else {
                asked.remove(p.person_id)
                if (opened == p.person_id && p.choices.isNullOrEmpty()) opened = null
            }
        }
        view = got
        if (beep) sound(ToneGenerator.TONE_PROP_BEEP2)
        render()
    }

    private fun enabled(personId: Int) = AppPreferences.getUserEnabled(activity)[personId] != false

    private fun persons() = view?.persons.orEmpty().filter { enabled(it.person_id) }

    private fun tick() {
        val now = System.currentTimeMillis()
        var redraw = false
        praise?.let { if (now >= it.third) { praise = null; redraw = true } }
        if (pulseUntil.values.removeAll { now >= it }) redraw = true
        val clock = LocalDateTime.now()
        for (p in persons()) {
            val o = p.now ?: continue
            if (!GuidanceLogic.inSteps(o)) continue
            val left = GuidanceLogic.timerLeft(o, clock) ?: continue
            redraw = true // the countdown
            val key = GuidanceLogic.key(p.person_id, o) + ":" + o.current_step
            if (left <= 0 && fired.add(key)) {
                sound(ToneGenerator.TONE_PROP_ACK) // REQ-DSH-061: on by itself, with a sound
                act(p, o, "step")
            }
        }
        if (redraw) render()
    }

    private fun sound(kind: Int) {
        try {
            val t = tone ?: ToneGenerator(AudioManager.STREAM_NOTIFICATION, 80).also { tone = it }
            t.startTone(kind, 300)
        } catch (e: RuntimeException) {
            Log.w(TAG, "tone: ${e.message}")
        }
    }

    private fun act(p: GuidancePersonDto, o: OccurrenceDto, action: String) {
        if (acting) return
        acting = true
        activity.lifecycleScope.launch {
            val result = try {
                ApiClient.getApi(activity).guidanceAction(o.task_id, action, o.date)
            } catch (e: Exception) {
                Log.w(TAG, "guidance $action: ${e.message}")
                null
            }
            acting = false
            if (result == null) {
                Toast.makeText(activity, "Dat lukte niet, probeer het nog eens", Toast.LENGTH_SHORT).show()
            } else {
                after(p, o, action, result)
            }
            poll()
            onDone()
        }
    }

    private fun after(p: GuidancePersonDto, o: OccurrenceDto, action: String, result: ActionResultDto) {
        when {
            result.status == "done" || result.status == "waiting" -> {
                praise = Triple(p.person_id, GuidanceLogic.compliment(p.settings?.tone, p.name), System.currentTimeMillis() + PRAISE_MS)
                if (opened == p.person_id) opened = null
                asked.remove(p.person_id)
                sound(ToneGenerator.TONE_PROP_ACK)
            }
            action == "later" -> {
                if (opened == p.person_id) opened = null
                toast(GuidanceLogic.minutesText(result.minutes))
            }
            action == "decline" -> {
                asked.remove(p.person_id)
                if (opened == p.person_id) opened = null
                toast(GuidanceLogic.CAREGIVER)
            }
            action == "cant" -> asked.add(p.person_id)
            action == "help" -> {
                asked.remove(p.person_id)
                // REQ-DSH-062: no AI buddy on the tablet, so help goes through the steps, or to the caregiver
                if (o.steps.isNullOrEmpty()) act(p, o, "decline") else act(p, o, "start")
            }
        }
        render()
    }

    private fun toast(text: String) = Toast.makeText(activity, text, Toast.LENGTH_LONG).show()

    private fun loadPhoto(url: String) {
        if (photos.containsKey(url)) return
        photos[url] = null
        activity.lifecycleScope.launch {
            val bitmap = try {
                withContext(Dispatchers.IO) {
                    ApiClient.getApi(activity).download(url.trimStart('/')).use { BitmapFactory.decodeStream(it.byteStream()) }
                }
            } catch (e: Exception) {
                Log.w(TAG, "step photo: ${e.message}")
                null
            }
            photos[url] = bitmap
            if (bitmap != null) render()
        }
    }

    // --- drawing -------------------------------------------------------------------------------

    private fun dp(v: Int) = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), activity.resources.displayMetrics).toInt()

    private fun color(id: Int) = ContextCompat.getColor(activity, id)

    private fun personColors(personId: Int): Pair<Int, Int> {
        val label = ColorPalette.resolveLabel(AppPreferences.getUserColors(activity)[personId])
        return label?.let { ColorPalette.chipColors(activity, it) } ?: ColorPalette.defaultChipColors(activity)
    }

    fun render() {
        renderCards()
        renderOverlay()
    }

    private fun renderCards() {
        cards.removeAllViews()
        val now = System.currentTimeMillis()
        val clock = LocalDateTime.now()
        for (p in persons()) {
            val o = p.now
            if (o == null && p.choices.isNullOrEmpty() && p.coming.isNullOrEmpty()) continue
            val (bg, fg) = personColors(p.person_id)
            val card = LinearLayout(activity).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(14), dp(10), dp(14), dp(10))
                val pulsing = (pulseUntil[p.person_id] ?: 0) > now && p.settings?.now_auto != false
                background = GradientDrawable().apply {
                    setColor(bg)
                    cornerRadius = dp(12).toFloat()
                    setStroke(dp(if (pulsing) 4 else 2), if (pulsing) color(R.color.accent_coral) else color(R.color.tile_border))
                }
            }
            card.addView(text(p.name, 16f, fg, bold = true))
            when {
                o != null -> {
                    val row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
                    val icon = TextView(activity).apply { setTextColor(fg) }
                    MaterialIconHelper.applyIcon(icon, o.icon, 32f)
                    row.addView(icon)
                    row.addView(text(o.title, 22f, fg, bold = true).apply { setPadding(dp(10), 0, 0, 0) })
                    card.addView(row)
                    GuidanceLogic.timeBar(o, clock)?.let { card.addView(bar(it, fg)) }
                    card.setOnClickListener { opened = p.person_id; render() }
                }
                !p.choices.isNullOrEmpty() -> {
                    card.addView(text(GuidanceLogic.PICK, 20f, fg, bold = true))
                    card.setOnClickListener { opened = p.person_id; render() }
                }
                else -> card.addView(text(GuidanceLogic.coming(p.coming!!.first().helper), 20f, fg, bold = true))
            }
            cards.addView(card, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = dp(6) })
        }
        cards.visibility = if (cards.childCount > 0) View.VISIBLE else View.GONE
    }

    private fun bar(fraction: Float, col: Int) = ProgressBar(activity, null, android.R.attr.progressBarStyleHorizontal).apply {
        max = 1000
        progress = (fraction * 1000).toInt()
        progressTintList = android.content.res.ColorStateList.valueOf(col)
        layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(10)).apply { topMargin = dp(6) }
    }

    private fun text(s: String, sp: Float, col: Int, bold: Boolean = false, center: Boolean = false) = TextView(activity).apply {
        text = s
        textSize = sp
        setTextColor(col)
        if (bold) setTypeface(typeface, Typeface.BOLD)
        if (center) gravity = Gravity.CENTER_HORIZONTAL
    }

    private fun renderOverlay() {
        val p = GuidanceLogic.fullPerson(persons(), seen, opened, praise?.first)
        overlay.removeAllViews()
        if (p == null) {
            overlay.visibility = View.GONE
            return
        }
        overlay.visibility = View.VISIBLE
        val praising = praise?.first == p.person_id
        val screen = GuidanceLogic.screen(p, p.person_id in asked, praising)
        val textCol = color(R.color.text_primary)
        val muted = color(R.color.text_secondary)
        val pulsing = (pulseUntil[p.person_id] ?: 0) > System.currentTimeMillis()
        val panel = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(32), dp(20), dp(32), dp(20))
            background = GradientDrawable().apply {
                setColor(color(R.color.popup_background))
                cornerRadius = dp(20).toFloat()
                setStroke(dp(6), if (pulsing) color(R.color.accent_coral) else personColors(p.person_id).first)
            }
        }
        overlay.addView(panel, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        val header = FrameLayout(activity)
        header.addView(text(p.name, 24f, textCol, bold = true))
        if (opened == p.person_id && !praising) {
            header.addView(
                text("✕", 28f, muted).apply { setOnClickListener { opened = null; render() }; setPadding(dp(16), 0, dp(8), 0) },
                FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.END),
            )
        }
        panel.addView(header)
        val body = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER }
        panel.addView(body, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        val o = p.now
        when (screen) {
            NowScreen.Compliment -> {
                body.addView(text("★", 96f, color(R.color.accent_coral), center = true))
                body.addView(text(praise!!.second, 34f, textCol, bold = true, center = true))
            }
            NowScreen.Choices -> choices(body, p)
            NowScreen.Steps -> step(body, o!!)
            NowScreen.Explanation -> explanation(body, o!!)
            NowScreen.Main -> {
                body.addView(icon(o!!.icon, 110f, textCol))
                body.addView(text(o.title, 40f, textCol, bold = true, center = true))
                GuidanceLogic.timeBar(o, LocalDateTime.now())?.let { f ->
                    body.addView(bar(f, color(R.color.buddy_teal)).apply {
                        layoutParams = LinearLayout.LayoutParams(dp(480), dp(12)).apply { topMargin = dp(16) }
                    })
                }
            }
            else -> {
                body.addView(text(o!!.title, 26f, textCol, bold = true, center = true))
                val msg = when (screen) {
                    NowScreen.AreYou -> GuidanceLogic.ARE_YOU
                    NowScreen.HelpAsk -> GuidanceLogic.HELP_ASK
                    NowScreen.Caregiver -> GuidanceLogic.CAREGIVER
                    else -> ""
                }
                body.addView(text(msg, 36f, textCol, bold = true, center = true).apply { setPadding(0, dp(24), 0, 0) })
            }
        }
        val buttons = GuidanceLogic.buttons(screen, o)
        if (buttons.isNotEmpty()) {
            val row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
            for (b in buttons) {
                row.addView(button(b) { act(p, o!!, b.action) }, LinearLayout.LayoutParams(0, dp(80), 1f).apply { marginStart = dp(8); marginEnd = dp(8) })
            }
            panel.addView(row)
        }
        if (p.settings?.show_next == true && p.next != null && !praising) {
            panel.addView(text("Daarna: ${p.next.title}", 18f, muted, center = true).apply { setPadding(0, dp(8), 0, 0) })
        }
    }

    private fun icon(id: String?, sp: Float, col: Int) = TextView(activity).apply {
        setTextColor(col)
        gravity = Gravity.CENTER
        MaterialIconHelper.applyIcon(this, id, sp)
    }

    private fun button(b: NowButton, onClick: () -> Unit) = Button(activity).apply {
        text = b.label
        textSize = 22f
        isAllCaps = false
        setTypeface(typeface, Typeface.BOLD)
        if (b.primary) {
            setBackgroundResource(R.drawable.button_done_background)
            setTextColor(color(R.color.text_on_primary))
        } else {
            background = GradientDrawable().apply {
                setColor(color(R.color.popup_background))
                cornerRadius = dp(12).toFloat()
                setStroke(dp(2), color(R.color.link))
            }
            setTextColor(color(R.color.link))
        }
        setOnClickListener { onClick() }
    }

    private fun choices(body: LinearLayout, p: GuidancePersonDto) {
        val textCol = color(R.color.text_primary)
        body.addView(text(GuidanceLogic.PICK, 32f, textCol, bold = true, center = true))
        val row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(20), 0, 0) }
        for (o in p.choices.orEmpty().take(3)) {
            val box = LinearLayout(activity).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER
                setPadding(dp(12), dp(24), dp(12), dp(24))
                background = GradientDrawable().apply {
                    setColor(color(R.color.tile_background))
                    cornerRadius = dp(20).toFloat()
                    setStroke(dp(2), color(R.color.control_border))
                }
                setOnClickListener { act(p, o, "pick") }
            }
            box.addView(icon(o.icon, 72f, textCol))
            box.addView(text(o.title, 24f, textCol, bold = true, center = true))
            row.addView(box, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = dp(8); marginEnd = dp(8) })
        }
        body.addView(row)
    }

    private fun step(body: LinearLayout, o: OccurrenceDto) {
        val textCol = color(R.color.text_primary)
        val steps = GuidanceLogic.steps(o)
        val i = o.current_step ?: 0
        val s = steps[i]
        val head = FrameLayout(activity)
        head.addView(text("Stap ${i + 1} van ${steps.size}", 20f, color(R.color.text_secondary), center = true), FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        GuidanceLogic.timerLeft(o, LocalDateTime.now())?.let { left ->
            head.addView(
                text("%d:%02d".format(left / 60, left % 60), 28f, color(R.color.accent_text), bold = true),
                FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.END),
            )
        }
        body.addView(head, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        val photo = s.photo_url?.let { photos[it] }
        if (photo != null) {
            body.addView(ImageView(activity).apply { setImageBitmap(photo); adjustViewBounds = true; scaleType = ImageView.ScaleType.FIT_CENTER }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        } else if (s.photo_url == null) {
            body.addView(icon(s.icon, 120f, textCol))
        }
        body.addView(text(s.text, 34f, textCol, bold = true, center = true))
    }

    private fun explanation(body: LinearLayout, o: OccurrenceDto) {
        val textCol = color(R.color.text_primary)
        body.gravity = Gravity.TOP
        body.addView(text(o.title, 32f, textCol, bold = true, center = true))
        GuidanceLogic.steps(o).forEachIndexed { i, s ->
            val row = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(0, dp(8), 0, 0) }
            val photo = s.photo_url?.let { photos[it] }
            if (photo != null) {
                row.addView(ImageView(activity).apply { setImageBitmap(photo); scaleType = ImageView.ScaleType.CENTER_CROP }, LinearLayout.LayoutParams(dp(48), dp(48)))
            } else {
                row.addView(icon(s.icon, 32f, textCol))
            }
            row.addView(text("${i + 1}. ${s.text}", 24f, textCol).apply { setPadding(dp(16), 0, 0, 0) })
            body.addView(row)
        }
    }

    companion object {
        private const val TAG = "Guidance"
        const val POLL_MS = 5_000L
        const val PULSE_MS = 4_000L
        const val PRAISE_MS = 2_000L
    }
}
