"""
the sync tab's activity feed: each sync as a card per playlist pair with a one line summary and
every song's outcome under it, instead of raw log lines. sync.log keeps the full detail.

newest first. songs a semi-automatic sync wasn't sure about wait in a card pinned at the top
with a yes and a no button, and songs that weren't found can be given a link or ignored. hovering a song's icon says what the icon means
"""

import os
import re
import time
import tkinter as tk
from tkinter import font as tkfont

import accent
import fonts
from matcher import has_arabic, normalize

# tags that were the stock blue, now the logo's green to purple
gradient_tags = {"link", "icon_version", "icon_kept", "chip_version", "chip_kept"}
gradient_steps = 24
small_tags = {"sub", "summary", "note", "note_warn", "error_line", "dir", "pending_hint"}  # text in the small font

# icon, what hovering it says, sort order in a card (problems first)
statuses = {
    "unsure": ("◇", "Needs your answer: Scrapify isn't sure this is the same song. Answer at the top of the feed.", 0),
    "error": ("⚠", "Error: something went wrong with this song. It's tried again on the next sync.", 1),
    "missing": ("?", "Possibly not on the other platform: no match was found. The closest song is shown "
                     "if there was one.", 2),
    "version": ("↺", "Different version: only another version (live, remix, another cut) was found, "
                     "and that one was added.", 3),
    "kept": ("↺", "Different version: only another version exists there, so the one already in the "
                  "playlist was kept.", 3),
    "added": ("✓", "Added: the same song was found and added.", 4),
    "removed": ("−", "Removed: it's no longer in the source playlist, so it was taken out.", 5),
}
chip_words = {"added": "added", "version": "other version", "kept": "other version kept", "unsure": "need your answer",
              "missing": "possibly missing", "error": "failed", "removed": "removed"}
dry_chip_words = {"added": "to add", "version": "other version", "kept": "other version kept",
                  "unsure": "would ask", "missing": "possibly missing", "error": "failed", "removed": "to remove"}
rows_shown = 6  # per card until "Show more"
runs_kept = 30

palette = {
    False: {"added": "#0f7b0f", "version": "#7a3fd6", "kept": "#7a3fd6", "missing": "#9d5d00", "unsure": "#7a3fd1",
            "error": "#c42b1c", "removed": "#6b6b6b", "link": "#7a3fd6", "button": "#f1f1f1",
            "button_hover": "#e2e2e2", "button_line": "#b9b9b9", "primary": "#7a3fd6", "primary_hover": "#8d57e0", "card_line": "#e5e5e5", "tip_bg": "#f9f9f9", "tip_border": "#d0d0d0"},
    True: {"added": "#6ccb5f", "version": "#a77bf0", "kept": "#a77bf0", "missing": "#f2c661", "unsure": "#c6a7ff",
           "error": "#ff99a4", "removed": "#9d9d9d", "link": "#a77bf0", "button": "#3a3a3a",
           "button_hover": "#4a4a4a", "button_line": "#6a6a6a", "primary": "#7a3fd6", "primary_hover": "#8d57e0", "card_line": "#3a3a3a", "tip_bg": "#2b2b2b", "tip_border": "#4a4a4a"},
}


def _clock(seconds):
    seconds = int(round(seconds or 0))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _when(stamp):
    t = time.localtime(stamp)
    if time.strftime("%Y%m%d", t) == time.strftime("%Y%m%d"):
        return time.strftime("%H:%M", t)
    return time.strftime("%b %d, %H:%M", t).replace(" 0", " ")


def _reads_rtl(text):
    # arabic with no latin letters in it: a name that reads right to left as a whole
    return has_arabic(text) and not re.search("[A-Za-z]", text)


def rtl_words(text):
    """text as tk on windows should be given it to show arabic right: tk joins and shapes the letters
    of each word but lays the words out left to right, so "سلام الله" comes out as "الله سلام".
    each stretch of arabic words (with the numbers and marks between them) is turned around, latin
    words keep their place"""
    if not text or not has_arabic(text):
        return text
    tokens = re.split(r"(\s+)", text)
    words = [i for i, t in enumerate(tokens) if t and not t.isspace()]
    out, run = list(tokens), []

    def flush():
        # a run is turned around between its first and last arabic word, spaces and all
        while run and not has_arabic(tokens[run[-1]]):
            run.pop()
        if len(run) > 1:
            span = tokens[run[0]:run[-1] + 1]
            out[run[0]:run[-1] + 1] = span[::-1]
        run.clear()

    for i in words:
        t = tokens[i]
        if has_arabic(t) and not re.search("[A-Za-z]", t):
            run.append(i)
        elif run and not re.search("[A-Za-z]", t):
            run.append(i)  # a number or a dash inside arabic words reads with them
        else:
            flush()
    flush()
    # a left to right mark after each arabic word pins this order: with a font that has arabic and the
    # spaces both, windows can lay a whole line out by itself and would turn it around once more
    return "".join(t + "\u200e" if has_arabic(t) else t for t in out)


def name_line(track):
    """"title - artist" as one line, turned around when both are arabic (see ActivityFeed._names)"""
    title, artist = track.get("title") or "?", track.get("artist")
    if not artist:
        return rtl_words(title)
    if _reads_rtl(title) and _reads_rtl(artist):
        title, artist = artist, title
    return f"{rtl_words(title)} - {rtl_words(artist)}"


def _gap(source, match):
    a, b = (source or {}).get("duration"), (match or {}).get("duration")
    if not a or not b or abs(a - b) <= 3:
        return ""
    diff = b - a
    amount = f"{abs(diff):.0f}s" if abs(diff) < 90 else _clock(abs(diff))
    return f" ({amount} {'longer' if diff > 0 else 'shorter'})"


class Tooltip:
    """a small label just above the mouse while it's over something"""

    def __init__(self, master):
        self.master = master
        self.window = None
        self.colors = {"bg": "#2b2b2b", "fg": "#fafafa", "border": "#4a4a4a"}
        self.font = None

    def show(self, text, x_root, y_root):
        self.hide()
        w = self.window = tk.Toplevel(self.master)
        w.overrideredirect(True)
        try:
            w.attributes("-topmost", True)
        except tk.TclError:
            pass
        frame = tk.Frame(w, bg=self.colors["border"], bd=0)
        frame.pack()
        tk.Label(frame, text=text, bg=self.colors["bg"], fg=self.colors["fg"], font=self.font, justify="left",
                 wraplength=320, padx=8, pady=5, bd=0).pack(padx=1, pady=1)
        w.update_idletasks()
        width, height = w.winfo_reqwidth(), w.winfo_reqheight()
        x = max(0, min(x_root - width // 2, w.winfo_screenwidth() - width))
        y = y_root - height - 8
        if y < 0:
            y = y_root + 22
        w.geometry(f"+{x}+{y}")

    def hide(self):
        if self.window is not None:
            self.window.destroy()
            self.window = None


class ActivityFeed(tk.Frame):
    def __init__(self, parent, on_answer=None, on_sync_now=None, on_link=None, on_choices=None):
        super().__init__(parent, bd=0, highlightthickness=0)
        self.on_answer, self.on_sync_now, self.on_choices = on_answer, on_sync_now, on_choices
        # on_link(service, pair, key, song) asks for the song's link on service, True once it's saved
        self.on_link = on_link
        self.items = []  # newest first: {"type": "run", ...} or {"type": "note", ...}
        self.pending = []
        self.answered = 0  # answers given since the last sync, so the card can offer to sync now
        self.dark = False
        self.colors = {}
        families = set(tkfont.families(self))
        face = "Segoe UI Variable Text" if "Segoe UI Variable Text" in families else "Segoe UI"
        self.fonts = {"body": tkfont.Font(self, family=face, size=10),
                      "bold": tkfont.Font(self, family=face, size=10, weight="bold"),
                      "small": tkfont.Font(self, family=face, size=9),
                      "icon": tkfont.Font(self, family="Segoe UI Symbol" if "Segoe UI Symbol" in families else face,
                                          size=10, weight="bold"),
                      "big": tkfont.Font(self, family=face, size=11, weight="bold")}
        self.fonts.update({f"arabic_{name}": fonts.arabic(self.fonts[name]) for name in ("body", "bold", "small")})
        self._unfolded = set()  # which of the lists of questions is shown whole
        self.text = tk.Text(self, wrap="word", state="disabled", cursor="arrow", bd=0, relief="flat",
                            highlightthickness=1, padx=14, pady=10, font=self.fonts["body"], takefocus=0)
        self.scrollbar = None
        self.text.pack(side="left", fill="both", expand=True)
        self.tooltip = Tooltip(self)
        self.tooltip.font = self.fonts["small"]
        self._widgets = []  # embedded buttons, rebuilt with every render
        self._drawing = []  # text and tags waiting to go in, see _insert
        self._links = {}  # a link's own tag -> what clicking it does
        self._link_count = 0
        self._drawn = None  # the items under the top one as they're drawn now
        self._corner = None  # the icon that opens the list of choices
        self._configure_tags()
        self.text.bind("<MouseWheel>", lambda e: self.tooltip.hide(), add="+")
        self.text.bind("<Leave>", lambda e: self.tooltip.hide(), add="+")
        self.text.tag_bind("link", "<Button-1>", self._link_clicked)

    def attach_scrollbar(self, scrollbar):
        self.scrollbar = scrollbar
        self.text.configure(yscrollcommand=scrollbar.set)
        scrollbar.configure(command=self.text.yview)

    # ------------------------------------------------------------- look

    def set_colors(self, dark, bg, fg, muted, border, select_bg):
        self.dark = dark
        self.colors = {"bg": bg, "fg": fg, "muted": muted, "border": border, **palette[dark]}
        self.configure(bg=bg)
        self.text.configure(bg=bg, fg=fg, insertbackground=fg, highlightbackground=border,
                            highlightcolor=border, selectbackground=select_bg, inactiveselectbackground=select_bg)
        self.tooltip.colors = {"bg": palette[dark]["tip_bg"], "fg": fg, "border": palette[dark]["tip_border"]}
        self._configure_tags()
        self._place_corner()
        self.render()

    def _configure_tags(self):
        c, f, t = self.colors, self.fonts, self.text
        fg, muted = c.get("fg", "#000"), c.get("muted", "#666")
        t.tag_configure("muted", foreground=muted, font=f["small"])
        t.tag_configure("note", foreground=muted, font=f["small"], lmargin1=0, lmargin2=44, spacing1=4)
        t.tag_configure("note_warn", foreground=c.get("error", "#c42b1c"), font=f["small"], lmargin2=44, spacing1=4)
        t.tag_configure("run", font=f["small"], foreground=muted, spacing1=16, spacing3=2)
        t.tag_configure("run_first", spacing1=2)
        t.tag_configure("pair", font=f["bold"], foreground=fg, spacing1=8)
        t.tag_configure("dir", font=f["small"], foreground=muted)
        t.tag_configure("summary", font=f["small"], foreground=muted, spacing1=1, spacing3=4)
        t.tag_configure("row", lmargin1=6, lmargin2=28, spacing1=3)
        t.tag_configure("sub", lmargin1=28, lmargin2=28, font=f["small"], foreground=muted, spacing1=0)
        t.tag_configure("title", foreground=fg)
        t.tag_configure("artist", foreground=muted)
        t.tag_configure("sep", foreground=muted)
        t.tag_configure("mtitle", foreground=fg, font=f["small"])
        t.tag_configure("martist", foreground=muted, font=f["small"])
        t.tag_configure("link", foreground=c.get("link", "#7a3fd6"), font=f["small"], lmargin1=28, spacing1=3)
        t.tag_configure("error_line", foreground=c.get("error", "#c42b1c"), font=f["small"], lmargin1=6,
                        lmargin2=28, spacing1=3)
        t.tag_configure("pending_head", font=f["big"], foreground=fg, spacing1=2)
        t.tag_configure("pending_hint", font=f["small"], foreground=muted, spacing3=4)
        t.tag_configure("pending_gap", spacing1=14)  # a second section under the first
        t.tag_configure("empty", foreground=muted, font=f["body"], spacing1=8)
        t.tag_configure("buttons", lmargin1=28, spacing1=8, spacing3=6)
        t.tag_configure("rule", font=("Segoe UI", 2), spacing1=10)
        for status in statuses:
            t.tag_configure(f"icon_{status}", foreground=c.get(status, fg), font=f["icon"])
            t.tag_configure(f"chip_{status}", foreground=c.get(status, fg), font=f["small"])
            t.tag_bind(f"icon_{status}", "<Enter>", lambda e, s=status: self._show_tip(e, statuses[s][1]))
            t.tag_bind(f"icon_{status}", "<Leave>", lambda e: self.tooltip.hide())
        for name in ("body", "bold", "small"):  # over whatever font the text around it has
            t.tag_configure(f"arabic_{name}", font=f[f"arabic_{name}"])
            t.tag_raise(f"arabic_{name}")
        for step in range(gradient_steps):  # created last, so above the tags they sit on
            t.tag_configure(f"grad_{step}", foreground=accent.hex_at(step / (gradient_steps - 1)))
            t.tag_raise(f"grad_{step}")
        t.tag_bind("link", "<Enter>", lambda e: (t.configure(cursor="hand2"),
                                                 t.tag_configure("link", underline=True)))
        t.tag_bind("link", "<Leave>", lambda e: (t.configure(cursor="arrow"),
                                                 t.tag_configure("link", underline=False)))
        t.tag_raise("sel")

    def _show_tip(self, event, text):
        # above the icon itself, not the mouse: centered on it so it reads as its label
        index = self.text.index(f"@{event.x},{event.y}")
        box = self.text.bbox(index)
        if box:
            x = self.text.winfo_rootx() + box[0] + box[2] // 2
            y = self.text.winfo_rooty() + box[1]
        else:
            x, y = event.x_root, event.y_root
        self.tooltip.show(text, x, y)

    # ------------------------------------------------------------- events

    def add_event(self, event, render=True):
        kind = event.get("kind")
        stamp = event.get("time") or time.time()
        run = self.items[0] if self.items and self.items[0]["type"] == "run" and not self.items[0]["done"] else None
        if kind == "run_start":
            self.items.insert(0, {"type": "run", "time": stamp, "dry_run": event.get("dry_run"), "pairs": [],
                                  "notes": [], "done": False})
        elif kind == "pair_start":
            if run is None:
                run = {"type": "run", "time": stamp, "dry_run": event.get("dry_run"), "pairs": [], "notes": [],
                       "done": False}
                self.items.insert(0, run)
            run["pairs"].append({"name": event.get("pair", ""), "source": event.get("source", ""),
                                 "dest": event.get("dest", ""), "time": stamp, "songs": None, "error": None,
                                 "notes": [], "expanded": False, "done": False})
        elif kind in ("pair_end", "pair_note"):
            pair = self._open_pair(run, event.get("pair"))
            if pair is None:
                return
            if kind == "pair_note":
                pair["notes"].append(event.get("note", ""))
            else:
                pair.update(songs=event.get("songs"), error=event.get("error"), total=event.get("total"), done=True)
        elif kind == "run_end":
            if run is not None:
                run["done"] = True
                if not run["pairs"] and not run["notes"]:
                    self.items.remove(run)  # nothing happened worth a card (busy, no pairs: said in a note)
        del self.items[runs_kept:]
        if render:
            self.render()

    @staticmethod
    def _open_pair(run, name):
        if run is None:
            return None
        for pair in reversed(run["pairs"]):
            if pair["name"] == name and not pair["done"]:
                return pair
        return None

    def add_note(self, text, warning=False, render=True):
        run = self.items[0] if self.items and self.items[0]["type"] == "run" and not self.items[0]["done"] else None
        note = {"time": time.time(), "text": text, "warning": warning}
        if run is not None:
            run["notes"].append(note)
        else:
            self.items.insert(0, {"type": "note", **note})
            del self.items[runs_kept:]
        if render:
            self.render()

    def set_pending(self, pending, answered=0):
        self.pending, self.answered = list(pending or []), answered
        self.render(top_only=True)

    def clear(self):
        self.items = [item for item in self.items if item["type"] == "run" and not item["done"]]
        self.render()

    # ------------------------------------------------------------- drawing

    def render(self, top_only=False):
        """draws the feed. top_only when just the questions or the newest card changed: the older cards
        stay as they are, a long history takes a while to draw"""
        t = self.text
        top = t.yview()[0]
        rest = [id(item) for item in self.items[1:]]
        top_only = top_only and self._drawn == rest
        self.tooltip.hide()
        t.configure(state="normal")
        if top_only:
            t.delete("1.0", "older")
            gone = [tag for tag in self._links if not t.tag_ranges(tag)]
        else:
            t.delete("1.0", "end")
            gone = list(self._links)
        for tag in gone:
            del self._links[tag]
        for widget in self._widgets:
            widget.destroy()
        self._widgets = []
        t.mark_set("pen", "1.0")
        first = True
        if self.pending or self.answered:
            self._render_pending()
            first = False
        if not self.items and not self.pending and not self.answered:
            self._insert("Nothing yet. Sync results show up here, newest first.", "empty")
        for i, item in enumerate(self.items[:1] if top_only else self.items):
            if i == 1:
                self._mark_older()
            if item["type"] == "note":
                self._render_note(item, standalone=True, first=first)
            else:
                self._render_run(item, first)
            first = False
        if len(self.items) < 2 or top_only:
            self._mark_older()
        self._flush()
        self._drawn = rest
        t.configure(state="disabled")
        t.yview_moveto(top)

    def _insert(self, text, *tags):
        # collected and handed to tk in one go, a call for every bit of text is what made drawing slow
        if has_arabic(text):
            tags += ("arabic_bold" if "pair" in tags else "arabic_small" if small_tags.intersection(tags) else
                     "arabic_body",)
        elif text.strip() and any(t in gradient_tags for t in tags):
            # the logo's green to purple along the text, a letter at a time (a tag has one color)
            n = len(text)
            for i, ch in enumerate(text):
                step = round(i / max(1, n - 1) * (gradient_steps - 1))
                self._drawing += (ch, tags + (f"grad_{step}",))
            return
        if text:
            self._drawing += (text, tags)

    def _flush(self):
        if self._drawing:
            self.text.insert("pen", *self._drawing)
            self._drawing = []

    def _mark_older(self):
        # where the older cards start
        self._flush()
        self.text.mark_set("older", "pen")
        self.text.mark_gravity("older", "left")

    def _insert_link(self, text, action, *tags):
        self._link_count += 1
        tag = f"link_{self._link_count}"
        self._links[tag] = action
        self._insert(text, *tags, "link", tag)

    def _link_clicked(self, event):
        for tag in self.text.tag_names(f"@{event.x},{event.y}"):
            if tag in self._links:
                self._links[tag]()
                return

    def _render_note(self, note, standalone=False, first=False):
        tags = ("note_warn" if note.get("warning") else "note",) + (("run_first",) if first else ())
        if standalone:
            self._insert("\n" if not first else "", *tags)
            self._insert(f"{_when(note['time'])}   ", *tags)
        else:
            self._insert("\n", *tags)
        self._insert(("⚠ " if note.get("warning") else "") + note["text"], *tags)

    def _render_run(self, run, first):
        label = "Preview, nothing was changed" if run.get("dry_run") else "Sync"
        if not run["done"]:
            label += " · running"
        if not first:
            self._insert("\n")
        self._insert(f"{_when(run['time'])}   {label}", "run", *(("run_first",) if first else ()))
        for note in run["notes"]:
            self._render_note(note)
        for pair in run["pairs"]:
            self._render_pair(pair, run.get("dry_run"))

    def _render_pair(self, pair, dry_run):
        self._insert("\n")
        self._insert(rtl_words(pair["name"]) or "Playlist pair", "pair")
        if pair["source"]:
            self._insert(f"   {pair['source']} → {pair['dest']}", "dir")
        for note in pair["notes"]:
            self._insert("\n")
            self._insert(note, "summary")
        if pair.get("error"):
            self._insert("\n")
            self._insert(f"⚠  {pair['error']}", "error_line")
            return
        if not pair["done"]:
            self._insert("\n")
            self._insert("Checking songs…", "summary")
            return
        songs = pair.get("songs") or []
        self._insert("\n")
        if not songs:
            total = pair.get("total")
            self._insert("Nothing else to change." if pair["notes"] else
                         f"Already in sync{f', {total} songs' if total else ''}. Nothing to change.", "summary")
            return
        counts = {}
        for song in songs:
            counts[song["status"]] = counts.get(song["status"], 0) + 1
        words = dry_chip_words if dry_run else chip_words
        chips = [s for s in ("added", "version", "kept", "removed", "unsure", "missing", "error") if s in counts]
        for i, status in enumerate(chips):
            if i:
                self._insert("  ·  ", "summary")
            self._insert(f"{counts[status]} {words[status]}", "summary", f"chip_{status}")
        ordered = sorted(songs, key=lambda s: statuses[s["status"]][2])
        shown = ordered if pair["expanded"] else ordered[:rows_shown]
        for song in shown:
            self._render_song(song, pair, dry_run)
        hidden = len(ordered) - len(shown)
        if hidden or (pair["expanded"] and len(ordered) > rows_shown):
            self._insert("\n")
            self._insert_link(f"Show {hidden} more" if hidden else "Show less", lambda: self._toggle(pair))

    def _toggle(self, pair):
        pair["expanded"] = not pair["expanded"]
        self.render(top_only=bool(self.items) and pair in self.items[0].get("pairs", ()))

    def _names(self, track, title_tag, artist_tag, extra=()):
        # title and artist in tags of their own so tk draws them as separate runs: an arabic name then
        # comes out right to left in place, and the words around it stay in order. when both are arabic
        # the pair is read right to left too, so the title goes on the right: "artist - title" on screen
        # reads "title - artist" like an english line does
        title, artist = track.get("title") or "?", track.get("artist")
        parts = [(title, title_tag), (" - ", "sep"), (artist, artist_tag)] if artist else [(title, title_tag)]
        if artist and _reads_rtl(title) and _reads_rtl(artist):
            parts.reverse()
        for text, tag in parts:
            self._insert(rtl_words(text), tag, *extra)

    def _render_song(self, song, pair, dry_run):
        status, match = song["status"], song.get("match")
        self._insert("\n", "row")
        self._insert(statuses[status][0], "row", f"icon_{status}")
        self._insert("  ", "row")
        self._names(song, "title", "artist", ("row",))
        dest = pair.get("dest") or "the other platform"
        note = song.get("note")
        sub = []
        if status == "added":
            if match and (normalize(match.get("title", "")) != normalize(song["title"])
                          or normalize(match.get("artist", "")) != normalize(song["artist"])):
                sub = [("→ ", None), match]
            if note:
                sub += [("  ·  " if sub else "", None), (note, None)]
        elif status in ("version", "kept"):
            sub = [("Only a different version: " if status == "version" else "Kept the other version: ", None)]
            sub += [match] if match else []
            sub += [(_gap(song, match), None)]
        elif status == "missing":
            sub = [(f"Possibly not on {dest}", None)]
            if match:
                sub += [("  ·  closest: ", None), match, (_gap(song, match), None)]
            sub += [("  ·  ", None), ("link", song, pair.get("name"), pair.get("dest"))]
        elif status == "unsure":
            sub = [("Is it ", None)] + ([match] if match else []) + [(_gap(song, match), None),
                                                                    ("?  Answer at the top.", None)]
        elif status == "error":
            sub = [(note or "Something went wrong", "error")]
        elif status == "removed":
            sub = [(f"{'Would be removed' if dry_run else 'Removed'} from {dest}", None)]
        if not sub:
            return
        self._insert("\n", "sub")
        for part in sub:
            if isinstance(part, dict):
                self._names(part, "mtitle", "martist", ("sub",))
            elif part[0] == "link":
                self._link_action(*part[1:])
            else:
                text, kind = part
                if text:
                    self._insert(text, "sub", *(("chip_error",) if kind == "error" else ()))

    def _render_pending(self):
        offers = [q for q in self.pending if q.get("weak")]
        questions = [q for q in self.pending if not q.get("weak")]
        n = len(questions)
        if n:
            self._insert(f"Needs your answer  ·  {n}", "pending_head", "run_first")
            self._insert("\n")
            self._insert("Scrapify wasn't sure these are the same song. Your answer is remembered and used on "
                         "every sync from now on.", "pending_hint")
            self._answer_all(questions, ("Accept All", "yes", "Every one is the same song: add them all"),
                             ("Deny All", "no", "None of them is the same song"))
        elif not offers:
            self._insert("All answered", "pending_head", "run_first")
            self._insert("\n")
            self._insert(f"{self.answered} answer{'s' if self.answered != 1 else ''} saved. They're used on the "
                         "next sync.", "pending_hint")
        for item in self._folded("questions", questions):
            self._render_choice(item, statuses["unsure"][0], "icon_unsure", "{} has: ",
                                "Same song: add it", "Not the same song")
        self._fold_link("questions", questions)
        if offers:
            self._insert("\n" if n else "")
            self._insert(f"Possibly missing  ·  {len(offers)}", "pending_head", *(("pending_gap",) if n else ("run_first",)))
            self._insert("\n")
            self._insert("No match was found for these. Give a song's link to use that one, or ignore the song so it "
                         "isn't looked for again. Both are remembered. Leave them and they're searched for on "
                         "every sync.", "pending_hint")
            self._answer_all(offers, ("Ignore All", "ignore", "Stop looking for all of these"))
            for item in self._folded("offers", offers):
                self._render_choice(item, statuses["missing"][0], "icon_missing", "closest on {}: ",
                                    "Add the closest song", "Don't add it")
            self._fold_link("offers", offers)
        if self.on_sync_now and self.answered:
            self._insert("\n")
            if n:
                self._insert(f"{self.answered} answered so far.  ", "sub")
            self._insert_link("Sync now", self.on_sync_now)

    def _folded(self, name, items):
        return items if name in self._unfolded else items[:rows_shown]

    def _fold_link(self, name, items):
        if len(items) <= rows_shown:
            return

        def toggle():
            self._unfolded ^= {name}
            self.render(top_only=True)
        self._insert("\n")
        self._insert_link("Show less" if name in self._unfolded else f"Show {len(items) - rows_shown} more", toggle)

    def _put_button(self, *args, **options):
        button = self._button(*args, **options)
        self._flush()
        self.text.window_create("pen", window=button, padx=4, pady=1, align="center")

    def _answer_all(self, items, *kinds):
        # one click for the whole list, shown or folded away. each can be changed under song choices
        if len(items) < 2 or not self.on_answer:
            return
        self._insert("\n", "buttons")
        for text, how, tip in kinds:
            self._put_button(text, lambda h=how: self.on_answer(items, h), primary=how == "yes", tip=tip)
            self._insert(" ", "buttons")

    def _render_choice(self, item, icon, icon_tag, has_text, yes_tip, no_tip):
        """one song and the closest one found on the other platform, with a tick and a cross at the
        end of its line: the tick adds that song, the cross says it isn't the same"""
        source, candidate = item.get("source") or {}, item.get("candidate") or {}
        self._insert("\n", "row")
        self._insert(icon, "row", icon_tag)
        self._insert("  ", "row")
        self._names(source, "title", "artist", ("row",))
        if source.get("duration"):
            self._insert(f"  {_clock(source['duration'])}", "row", "muted")
        if candidate:
            self._insert("   ", "row")
            for glyph, how, tip in (("✓", "yes", yes_tip), ("✗", "no", no_tip)):
                self._put_button(glyph, lambda h=how: self.on_answer and self.on_answer([item], h),
                                 primary=how == "yes", tip=tip)
                self.text.tag_add("row", "pen-1c", "pen")
                self._insert(" ", "row")
        self._insert("\n", "sub")
        if candidate:
            self._insert(has_text.format(item.get("service", "")), "sub")
            self._names(candidate, "mtitle", "martist", ("sub",))
        else:
            self._insert(f"nothing close on {item.get('service', '')}", "sub")
        if candidate.get("duration"):
            self._insert(f"  {_clock(candidate['duration'])}", "sub")
        if item.get("pair"):
            self._insert(f"   ·   {rtl_words(item['pair'])}", "sub")
        if item.get("weak"):
            self._insert("   ·   ", "sub")
            self._link_action(item, item.get("pair"), item.get("service"))
            self._insert("   ·   ", "sub")
            self._insert_link("Ignore", lambda: self.on_answer and self.on_answer([item], "ignore"), "sub")

    def _link_action(self, song, pair, service):
        """"Give its link" on a song scrapify can't find: the user pastes the song's link on the other
        platform and that song is used from then on. once given, says so instead"""
        if song.get("linked"):
            self._insert("Link saved, used from the next sync", "sub", "chip_added")
            return
        key = song.get("key")
        if not (self.on_link and key and service):
            return
        source = song.get("source") or song  # a question carries the song under source, a feed row is it
        self._insert_link(f"Give its {service} link", lambda: self._give_link(song, pair, service, key, source), "sub")

    def _give_link(self, song, pair, service, key, source):
        self.tooltip.hide()
        if not self.on_link(service, pair, key, source):
            return
        song["linked"] = True
        # the same song in the other cards (earlier syncs) is linked as well
        for item in self.items:
            for p in item.get("pairs") or []:
                for s in p.get("songs") or []:
                    if s.get("key") == key and p.get("dest") == service:
                        s["linked"] = True
        self.render()

    # the look of the app's own buttons: rounded, the logo's green to purple for the main action,
    # a plain outlined one (like "All pairs") for the rest
    _button_colors = {False: {"fill": "#ffffff", "hover": "#f3f3f3", "pressed": "#e8e8e8", "line": "#bcbcbc"},
                      True: {"fill": "#2b2b2b", "hover": "#363636", "pressed": "#222222", "line": "#4a4a4a"}}
    _shade = {"rest": 0, "hover": 0.12, "pressed": -0.18}

    @staticmethod
    def _split_label(label):
        # "✓  Same song" is a glyph, two spaces, the words
        if len(label) > 3 and label[1:3] == "  " and label[0] in "✓✗":
            return label[0], label[3:]
        if label in ("✓", "✗"):
            return label, ""
        return "", label

    def _fonts_for_buttons(self):
        """(words font, glyph font, words' pixel size) from the feed's small font, for drawing a button's label"""
        if not hasattr(self, "_button_fonts"):
            from PIL import ImageFont
            scale = float(self.tk.call("tk", "scaling")) / (96 / 72)
            px = max(9, round(abs(self.fonts["small"].actual("size")) * float(self.tk.call("tk", "scaling"))))
            fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")

            def load(names, size):
                for name in names:
                    try:
                        return ImageFont.truetype(os.path.join(fonts, name), size)
                    except OSError:
                        pass
                return ImageFont.load_default()
            self._button_fonts = (load(("segoeui.ttf",), px * 4), load(("seguisym.ttf", "segoeui.ttf"), round(px * 4 * 1.04)),
                                  px, scale)
        return self._button_fonts

    def _button_size(self, label):
        glyph, words = self._split_label(label)
        text_font, glyph_font, px, scale = self._fonts_for_buttons()
        width = text_font.getlength(words) / 4
        if glyph and words:
            width += glyph_font.getlength(glyph) / 4 + 6 * scale
        elif glyph:  # just the icon: a small button
            return round(px + 10 * scale), round(px + 6 * scale)
        return round(width + 24 * scale), round(px + 15 * scale)

    def _button_image(self, w, h, primary, state, label):
        key = (w, h, primary, state, self.dark, label)
        cache = self.__dict__.setdefault("_button_cache", {})
        if key not in cache:
            from PIL import Image, ImageDraw, ImageTk
            big = 4
            text_font, glyph_font, px, scale = self._fonts_for_buttons()
            radius = max(3, round(4 * scale))
            size = (w * big, h * big)
            mask = Image.new("L", size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=radius * big, fill=255)
            if primary:
                image = accent.gradient_image(*size)
                shade = self._shade[state]
                if shade:
                    image = image.point(lambda v: int(v + shade * ((255 - v) if shade > 0 else v)))
                image.putalpha(mask)
            else:
                colors = self._button_colors[self.dark]
                image = Image.new("RGBA", size, (0, 0, 0, 0))
                draw = ImageDraw.Draw(image)
                draw.rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=radius * big, fill=colors["line"])
                draw.rounded_rectangle((big, big, size[0] - 1 - big, size[1] - 1 - big),
                                       radius=max(0, radius * big - big),
                                       fill=colors["fill" if state == "rest" else state])
            # the label, drawn here so the glyph and the words share one middle line: the words by their
            # capitals' height, the glyph by its own ink
            fg = "#ffffff" if primary else self.colors.get("fg", "#000000")
            draw = ImageDraw.Draw(image)
            glyph, words = self._split_label(label)
            gap = 6 * scale * big if words else 0
            glyph_w = glyph_font.getlength(glyph) if glyph else 0
            words_w = text_font.getlength(words)
            x = (size[0] - (glyph_w + (gap if glyph else 0) + words_w)) / 2
            mid = size[1] / 2
            if glyph:
                top, bottom = glyph_font.getbbox(glyph, anchor="ls")[1::2]
                draw.text((x, mid - (top + bottom) / 2), glyph, font=glyph_font, fill=fg, anchor="ls")
                x += glyph_w + gap
            cap_top, cap_bottom = text_font.getbbox("H", anchor="ls")[1::2]
            draw.text((x, mid - (cap_top + cap_bottom) / 2), words, font=text_font, fill=fg, anchor="ls")
            cache[key] = ImageTk.PhotoImage(image.resize((w, h), Image.LANCZOS), master=self)
        return cache[key]

    def _place_corner(self):
        # over the feed's bottom right corner, clear of the scrollbar. made again for a new theme
        if not self.on_choices:
            return
        if self._corner is not None:
            self._corner.destroy()
        side = round(30 * self._fonts_for_buttons()[3])
        self._corner = self._button("", self.on_choices, tip="Song choices: see and change your answers",
                                    images={s: self._corner_image(side, s) for s in ("rest", "hover", "pressed")})
        self._widgets.remove(self._corner)  # stays through renders
        self._corner.place(relx=1, rely=1, x=-round(side * 0.75), y=-round(side * 0.4), anchor="se")

    def _corner_image(self, side, state):
        """a list with a tick and a cross in front of its lines"""
        from PIL import Image, ImageDraw, ImageTk
        n, colors = side * 4, self._button_colors[self.dark]
        image = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((0, 0, n - 1, n - 1), radius=n // 7, fill=colors["line"])
        draw.rounded_rectangle((4, 4, n - 5, n - 5), radius=n // 7 - 4, fill=colors["fill" if state == "rest" else state])

        def line(points, color):
            draw.line([(x * n, y * n) for x, y in points], fill=color, width=round(n * 0.065), joint="curve")
        line(((0.22, 0.36), (0.29, 0.43), (0.42, 0.28)), self.colors["added"])
        line(((0.24, 0.58), (0.39, 0.73)), self.colors["error"])
        line(((0.39, 0.58), (0.24, 0.73)), self.colors["error"])
        for y in (0.36, 0.655):
            line(((0.53, y), (0.79, y)), self.colors["fg"])
        return ImageTk.PhotoImage(image.resize((side, side), Image.LANCZOS), master=self)

    def _button(self, label, command, primary=False, tip=None, images=None):
        if images is None:
            w, h = self._button_size(label)
            images = {state: self._button_image(w, h, primary, state, label) for state in ("rest", "hover", "pressed")}
        button = tk.Label(self.text, image=images["rest"], bg=self.colors.get("bg", "#fff"), bd=0,
                          highlightthickness=0, cursor="hand2")
        button._images = images  # a label doesn't keep its pictures alive
        def enter(e):
            button.configure(image=images["hover"])
            if tip:
                self.tooltip.show(tip, button.winfo_rootx() + button.winfo_width() // 2, button.winfo_rooty())

        def leave(e):
            button.configure(image=images["rest"])
            self.tooltip.hide()
        button.bind("<Enter>", enter)
        button.bind("<Leave>", leave)
        button.bind("<ButtonPress-1>", lambda e: button.configure(image=images["pressed"]))
        button.bind("<ButtonRelease-1>", lambda e: (self.tooltip.hide(), command()))
        self._widgets.append(button)
        return button
