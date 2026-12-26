"""Bilingual text helper: tx(en, tr[, lang]) picks the string for the current UI language."""
_current = "tr"


def set_language(lang: str) -> None:
    global _current
    _current = "en" if lang == "en" else "tr"


def current() -> str:
    return _current


def is_en(lang: str | None = None) -> bool:
    return (lang if lang is not None else _current) == "en"


def tx(en: str, tr: str, lang: str | None = None) -> str:
    return en if is_en(lang) else tr


def search_key(text: str) -> str:
    """Text for a case-blind search; lower() alone does not match "İstanbul" with "istanbul" or "IŞIK" with "ışık"."""
    return text.replace("İ", "i").replace("I", "i").replace("ı", "i").lower()
