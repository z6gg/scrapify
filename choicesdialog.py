"""
the window behind the icon in the activity feed's corner: every yes, no and link the user gave about
a song, the ones to ignore, and the questions still waiting, to look through, change or take back
"""

import tkinter as tk
from tkinter import ttk

import choices
import fonts
from activityfeed import name_line, rtl_words
from managetab import SearchBox, _matches, _search_text

states = {"waiting": "◇  Waiting", "yes": "✓  Same Song", "link": "✓  Your Link", "no": "✗  Different Song",
          "ignored": "–  Ignored"}
views = {"All": tuple(states), "Approved": ("yes", "link"), "Denied": ("no",), "Ignored": ("ignored",),
         "Waiting": ("waiting",)}


class ChoicesWindow(tk.Toplevel):
    def __init__(self, app, on_change):
        """on_change(items, answered): something was changed here, answered when it was a yes or no"""
        super().__init__(app.root)
        self.app, self.on_change = app, on_change
        self.rows = {}  # tree item -> (state, choice)
        self.title("Song Choices")
        self.configure(bg=ttk.Style().lookup("TFrame", "background") or "SystemButtonFace")
        self.transient(app.root)  # before _decorate: see there
        app._decorate(self, self.title())
        x, y = (max(0, at + (size - mine) // 2) for at, size, mine in (
            (app.root.winfo_rootx(), app.root.winfo_width(), 760), (app.root.winfo_rooty(), app.root.winfo_height(), 480)))
        self.geometry(f"760x480+{x}+{y}")
        self.minsize(560, 320)

        top = ttk.Frame(self)
        top.pack(fill="x", padx=12, pady=(8, 6))
        self.search = SearchBox(top, "Search songs", self.fill)
        self.search.pack(side="left", fill="x", expand=True)
        self.view = tk.StringVar(value="All")
        view = ttk.Combobox(top, textvariable=self.view, values=list(views), state="readonly", width=12)
        view.pack(side="left", padx=(8, 0))
        view.bind("<<ComboboxSelected>>", lambda e: (view.selection_clear(), self.fill()))

        bottom = ttk.Frame(self)
        bottom.pack(side="bottom", fill="x", padx=12, pady=(6, 12))
        self.status = ttk.Label(bottom, style="Muted.TLabel")
        self.status.pack(side="left")
        self.buttons = {}
        for text, command in (("Forget", self.forget), ("Ignore", lambda: self.answer("ignore")),
                              ("Give Link", self.give_link), ("Different Song", lambda: self.answer("no")),
                              ("Same Song", lambda: self.answer("yes"))):
            button = self.buttons[text] = ttk.Button(bottom, text=text, command=command)
            button.pack(side="right", padx=(8, 0))

        box = ttk.Frame(self)
        box.pack(fill="both", expand=True, padx=12)
        self.tree = ttk.Treeview(box, columns=("state", "song", "match", "pair"), show="headings", selectmode="extended")
        for column, text, width in (("state", "Answer", 135), ("song", "Song", 230), ("match", "Compared With", 230),
                                    ("pair", "Playlist Pair", 110)):
            self.tree.heading(column, text=text, anchor="w")
            self.tree.column(column, width=width, anchor="w", stretch=column in ("song", "match"))
        bar = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.tag_configure("arabic", font=app.arabic_list_font)
        bar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._selection_changed())
        self.tree.bind("<Delete>", lambda e: self.forget())
        self.tree.bind("<Control-a>", lambda e: self.tree.selection_set(self.tree.get_children()))
        self.bind("<Escape>", lambda e: self.destroy())
        self.reload()

    def reload(self):
        """reads the file again, keeping what's selected and where the list is scrolled to"""
        try:
            self.choices = choices.everything()
        except OSError as e:
            self.app.messages.showerror("Scrapify", f"Couldn't read your choices:\n{e}", parent=self)
            self.choices = []
        self.fill()

    def fill(self):
        chosen = {choices.item_key(c) for _s, c in self.selected()}
        top, query, wanted = self.tree.yview()[0], self.search.query(), views[self.view.get()]
        self.tree.delete(*self.tree.get_children())
        self.rows, again = {}, []
        for state, c in self.choices:
            if state not in wanted or (query and not _matches(
                    f"{_search_text(c['source'])} {_search_text(c.get('candidate') or {})} {(c.get('pair') or '').casefold()}", query)):
                continue
            song = name_line(c["source"])
            match = name_line(c["candidate"]) if c.get("candidate") else "" if state == "ignored" else "Nothing found"
            row = self.tree.insert("", "end", values=(states[state], song, match, rtl_words(c.get("pair") or "")),
                                   tags=("arabic",) if fonts.has_arabic(song + match) else ())
            self.rows[row] = (state, c)
            if choices.item_key(c) in chosen:
                again.append(row)
        self.tree.selection_set(again)
        self.tree.yview_moveto(top)
        self._selection_changed()

    def selected(self):
        return [self.rows[row] for row in self.tree.selection() if row in self.rows]

    def _selection_changed(self):
        chosen = self.selected()
        n = len(chosen)
        comparable = any(c.get("candidate") for _s, c in chosen)
        for text, usable in (("Forget", n), ("Ignore", n), ("Give Link", n == 1), ("Different Song", comparable),
                             ("Same Song", comparable)):
            self.buttons[text].state(["!disabled" if usable else "disabled"])
        if n:
            text = f"{n} selected"
        elif self.rows:
            text = f"{len(self.rows)} choice{'s' if len(self.rows) != 1 else ''}. Select some to change them."
        else:
            text = "No choices match." if self.choices else "No choices yet. Your answers about songs show up here."
        self.status.configure(text=text)

    def _change(self, items, change, answered):
        if not items:
            return
        try:
            change(items)
        except OSError as e:
            self.app.messages.showerror("Scrapify", f"Couldn't save that:\n{e}", parent=self)
        self.on_change(items, answered)
        self.reload()

    def answer(self, how):
        already = {"yes": ("yes", "link"), "no": ("no",), "ignore": ("ignored",)}[how]
        self._change([c for state, c in self.selected() if state not in already and (how == "ignore" or c.get("candidate"))],
                     lambda items: choices.answer(items, how), how != "ignore")

    def give_link(self):
        chosen = self.selected()
        if len(chosen) == 1:
            c = chosen[0][1]
            self.app._link_song(c["service"], c["pair"], c["key"], c["source"])

    def forget(self):
        items = [c for _state, c in self.selected()]
        if len(items) > 1 and not self.app.messages.askyesno(
                "Scrapify", f"Forget these {len(items)} choices?\n\nScrapify will search for the songs again on the "
                "next sync.", parent=self):
            return
        if items:
            self._change(items, choices.forget, False)
