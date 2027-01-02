"""Vega Launcher accent palette and profile banner presets. The colours follow the app icon: night blue, star blue."""

from typing import Any, Dict, List
from PySide6.QtGui import QColor

THEME: Dict[str, Any] = {
    "primary": "#3A78CF",
    "primary_light": "#5C9DEB",
    "glow": "#8CC4F5",
    "gradient_start": "#2F66B8",
    "pressed": "#24519A",
    "secondary": "#06B6D4",
    "secondary_light": "#22D3EE",
    "text_tint": "#DCEEFD",
    "bevel_top": "#7DB4F0",
    "bevel_bottom": "#1B3A73",
    "rgb": (58, 120, 207),
    "grad_start_rgb": (47, 102, 184),
    "glow_rgb": (140, 196, 245),
    "secondary_rgb": (6, 182, 212),
    "particles": [
        QColor(92, 157, 235),
        QColor(140, 196, 245),
        QColor(58, 120, 207),
        QColor(34, 211, 238),
    ],
}

BANNER_PRESETS: Dict[str, Dict[str, str]] = {
    "end_void": {
        "name_tr": "Gece Boşluğu",
        "name_en": "Night Void",
        "gradient": "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #0B1C3D, stop:0.55 #070F22, stop:1 #03060D)",
        "accent": "#8CC4F5",
    },
    "nether_fortress": {
        "name_tr": "Kor Kalesi",
        "name_en": "Ember Keep",
        "gradient": "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #3D080D, stop:0.55 #220407, stop:1 #0F0203)",
        "accent": "#F87171",
    },
    "lush_caves": {
        "name_tr": "Yeşil Mağara",
        "name_en": "Green Hollow",
        "gradient": "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #083320, stop:0.55 #041C11, stop:1 #020B07)",
        "accent": "#34D399",
    },
    "deep_dark": {
        "name_tr": "Derin Mavi",
        "name_en": "Deep Blue",
        "gradient": "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #062238, stop:0.55 #03121F, stop:1 #01060B)",
        "accent": "#38BDF8",
    },
    "cyber_void": {
        "name_tr": "Siber Boşluk",
        "name_en": "Cyber Void",
        "gradient": "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #13294F, stop:0.55 #0C1730, stop:1 #0A0A12)",
        "accent": "#5C9DEB",
    },
}


def get_banner_preset_names(lang: str = "tr") -> List[tuple]:
    is_en = lang == "en"
    result = []
    for k, b in BANNER_PRESETS.items():
        name = b["name_en"] if is_en else b["name_tr"]
        result.append((k, name))
    return result
