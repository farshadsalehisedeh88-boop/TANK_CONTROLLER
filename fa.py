"""پشتیبانی فارسی: ثبت فونت Vazirmatn و شکل‌دهی متن فارسی در Kivy."""
import os
import re

FONT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "Vazirmatn.ttf")

try:
    from kivy.core.text import LabelBase

    if os.path.exists(FONT_PATH):
        LabelBase.register(
            name="Roboto",
            fn_regular=FONT_PATH,
        )
        FONT_OK = True
    else:
        FONT_OK = False
except Exception:
    FONT_OK = False

try:
    import arabic_reshaper
    from bidi.algorithm import get_display

    _RESHAPER = arabic_reshaper.ArabicReshaper(configuration={"delete_harakat": True})
    HAS_FA = True
except Exception:
    HAS_FA = False

_FA_RE = None
try:
    _FA_RE = re.compile(r"[\u0600-\u06FF]")
except Exception:
    pass


def fa(text):
    if not text or not HAS_FA:
        return text
    try:
        if _FA_RE is not None and not _FA_RE.search(text):
            return text
        return get_display(_RESHAPER.reshape(text))
    except Exception:
        return text
