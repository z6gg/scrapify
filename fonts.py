"""the font arabic names are drawn in: ibm plex sans arabic, shipped in assets/fonts. segoe ui's own
arabic is small and thin next to its latin letters"""

import os
import sys
from tkinter import font as tkfont

from matcher import has_arabic

arabic_family = "IBM Plex Sans Arabic"
bigger = 2  # points over the latin text it sits next to
_folder = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "assets", "fonts")
_twins = {}


def load():
    """makes the font available to this process only, nothing is installed. before tk starts"""
    if sys.platform != "win32":
        return
    import ctypes
    for name in ("IBMPlexSansArabic-Regular.ttf", "IBMPlexSansArabic-Bold.ttf"):
        ctypes.windll.gdi32.AddFontResourceExW(os.path.join(_folder, name), 0x10, 0)  # FR_PRIVATE


def arabic(font, more=bigger):
    """font's twin for arabic text: the arabic family, a bit bigger, the same weight"""
    key = (str(font), more)
    if key not in _twins:
        look = font.actual()
        size = look["size"]
        _twins[key] = tkfont.Font(family=arabic_family, size=size - more if size < 0 else size + more,
                                  weight=look["weight"])
    return _twins[key]


def fitting(text, font, more=bigger):
    """font, or its arabic twin when text has arabic in it"""
    return arabic(font, more) if has_arabic(text) else font
