package nl.buddyplan.display.ui

import java.io.File
import kotlin.math.pow
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * VER-TAB-044 (REQ-DSH-044, REQ-DSH-045): the colours in values{,-night}/colors.xml have the shared
 * palette, and every pair the tablet draws is readable. Reads the resource files directly, since
 * android.* is not available in JVM tests.
 */
class ThemeContrastTest {

    private fun colors(dir: String): Map<String, String> {
        val file = listOf("src/main/res/$dir/colors.xml", "app/src/main/res/$dir/colors.xml")
            .map(::File).first { it.exists() }
        return Regex("""<color name="([a-z_]+)">#([0-9A-Fa-f]{6,8})</color>""")
            .findAll(file.readText()).associate { it.groupValues[1] to it.groupValues[2].uppercase().takeLast(6) }
    }

    private val light = colors("values")
    private val dark = colors("values-night")

    private fun luminance(hex: String): Double {
        fun ch(i: Int): Double {
            val x = hex.substring(i, i + 2).toInt(16) / 255.0
            return if (x <= 0.04045) x / 12.92 else ((x + 0.055) / 1.055).pow(2.4)
        }
        return 0.2126 * ch(0) + 0.7152 * ch(2) + 0.0722 * ch(4)
    }

    private fun contrast(a: String, b: String): Double {
        val (x, y) = luminance(a) to luminance(b)
        return (maxOf(x, y) + 0.05) / (minOf(x, y) + 0.05)
    }

    private fun check(c: Map<String, String>, min: Double, pairs: List<Pair<String, String>>) {
        for ((fg, bg) in pairs) {
            val r = contrast(c.getValue(fg), c.getValue(bg))
            assertTrue("$fg on $bg is ${"%.2f".format(r)}:1, want $min:1", r >= min)
        }
    }

    @Test
    fun paletteValues() {
        val want = mapOf(
            "background" to ("F7FAFC" to "1A202C"),
            "text_primary" to ("2D3748" to "EDF2F7"),
            "text_secondary" to ("5A6A7E" to "A0AEC0"),
            "control_border" to ("7B8BA0" to "8090A6"),
            "header_todo" to ("2C6A6B" to "1F4A4B"),
            "button_done" to ("2C6A6B" to "4FB3B3"),
            "text_on_primary" to ("FFFFFF" to "1A202C"),
            "button_done_pressed" to ("1F4A4B" to "3D9A9A"),
            "error" to ("C53030" to "FC8181"),
            "success" to ("276749" to "68D391"),
            "accent_text" to ("B5533F" to "E8957F"),
        )
        for ((name, v) in want) {
            assertEquals(name, v.first, light[name])
            assertEquals(name, v.second, dark[name])
        }
    }

    @Test
    fun textContrast() {
        val fills = listOf("background", "panel_todo", "panel_calendar", "tile_background", "popup_background", "calendar_cell_bg")
        val texts = listOf("text_primary", "text_secondary", "error", "success", "link", "accent_text")
        for (c in listOf(light, dark)) {
            check(c, 4.5, fills.flatMap { bg -> texts.map { it to bg } })
            check(c, 4.5, listOf(
                "text_completed" to "tile_background_completed",
                "text_primary" to "calendar_header_bg",
                "text_primary" to "calendar_name_bg",
                "text_primary" to "calendar_today_cell_bg",
                "calendar_today_header_text" to "calendar_today_header_bg",
                "text_on_button" to "header_todo",
                "text_on_button" to "header_calendar",
                "connection_status_tint" to "header_todo",
                "text_on_primary" to "button_done",
                "text_on_primary" to "button_done_pressed",
                "tab_selected_text" to "tab_selected",
            ))
        }
    }

    @Test
    fun controlContrast() {
        for (c in listOf(light, dark)) {
            check(c, 3.0, listOf(
                "control_border" to "popup_background",
                "control_border" to "panel_todo",
                "button_done" to "popup_background",
                "thumb_green" to "tile_background_completed",
                "tab_selected" to "header_calendar",
            ))
        }
    }
}
