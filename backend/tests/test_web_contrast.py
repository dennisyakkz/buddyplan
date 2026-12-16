"""VER-BE-095 (REQ-BE-075, REQ-DSH-044): the web admin's colours are the shared palette, and the pairs it
draws are readable. Reads the stylesheet and the Tailwind config, since the colours live there."""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static" / "css" / "style.css"
TAILWIND = Path(__file__).resolve().parents[1] / "tailwind.config.js"


def _vars() -> dict[str, str]:
    root = re.search(r":root\s*\{(.*?)\}", STATIC.read_text(), re.S).group(1)
    return {m[0]: m[1].upper() for m in re.findall(r"--([a-z-]+):\s*(#[0-9A-Fa-f]{6})", root)}


def _lum(hex_: str) -> float:
    def ch(v: int) -> float:
        x = v / 255
        return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    x, y = sorted((_lum(a), _lum(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def test_palette_values():
    v = _vars()
    assert v["primary"] == "#2C6A6B" and v["text"] == "#2D3748" and v["bg"] == "#F7FAFC"
    assert v["text-muted"] == "#5A6A7E" and v["danger"] == "#C53030" and v["success"] == "#276749"
    assert v["control-border"] == "#7B8BA0" and v["accent-text"] == "#B5533F"
    tailwind = TAILWIND.read_text()
    for value in ("#5A6A7E", "#7B8BA0", "#C53030", "#276749", "#B5533F"):
        assert value in tailwind
    assert "#718096" not in tailwind


def test_text_contrast():
    v = _vars()
    for bg in (v["bg"], v["surface"]):
        for fg in ("text", "text-muted", "danger", "success", "primary", "accent-text"):
            assert contrast(v[fg], bg) >= 4.5, (fg, bg)
    for fg in ("completed", "text-muted"):  # a done task's title and description
        assert contrast(v[fg], v["tile-done"]) >= 4.5, fg
    for bg in ("primary", "primary-dark", "danger"):
        assert contrast("#FFFFFF", v[bg]) >= 4.5, bg
    assert contrast("#FFFFFF", "#4A5568") >= 4.5  # .btn-secondary


def test_control_contrast():
    v = _vars()
    for bg in (v["bg"], v["surface"]):
        assert contrast(v["control-border"], bg) >= 3
        assert contrast(v["primary"], bg) >= 3


def test_no_faded_done_state():
    css = STATIC.read_text()
    for rule in re.findall(r"\.(?:task-card|todo-tile)\.completed[^{]*\{([^}]*)\}", css):
        assert "opacity" not in rule
