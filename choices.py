"""
the user's answers about songs scrapify wasn't sure of (semi-automatic matching), and the
questions still waiting for one. kept in match_choices.json in the data folder, so the background
sync and the window share them. an answer is used by every later sync, in either mode and either
direction: a yes adds that exact song without searching, a no keeps it from being picked again, and
an ignored song isn't looked for anymore
"""

import json
import os
import threading
import time
import uuid
from contextlib import contextmanager

import sysutil
from matcher import choice_key

choices_file = "match_choices.json"
_kept_fields = ("title", "artist", "duration", "id", "uri", "aliases")
_guard = threading.Lock()


def _slim(track):
    return {k: track[k] for k in _kept_fields if track.get(k) not in (None, "", {})}


def _candidate_id(track):
    return track.get("uri") or track.get("id")


def item_key(item):
    """what makes a question or an answer the same one: the song, and the song it was held against"""
    return item["service"], item["key"], _candidate_id(item.get("candidate") or {})


# ------------------------------------------------------------------- file

def load(path=None):
    path = path or choices_file
    data = None
    for attempt in range(5):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            break
        except FileNotFoundError:
            break
        except ValueError:  # damaged: kept aside rather than written over
            try:
                os.replace(path, f"{path}.damaged")
            except OSError:
                pass
            break
        except OSError:  # the other process is replacing it this instant
            if attempt == 4:
                raise  # carrying on as if there were no answers would save it empty
            time.sleep(0.05 * (attempt + 1))
    if not isinstance(data, dict):
        data = {}
    return {**data, "pending": data.get("pending") or [], "answers": data.get("answers") or []}


def save(data, path=None):
    path = path or choices_file
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    for attempt in range(5):  # the other process may be reading it this instant
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.1 * (attempt + 1))
    os.replace(tmp, path)


@contextmanager
def _editing(path=None):
    """the data to change in place, saved after. one at a time across the window and a background
    sync, or an answer given while a sync writes its questions would be lost"""
    path = path or choices_file
    with _guard:
        lock, until = sysutil.SyncLock(f"{path}.lock"), time.time() + 5
        while not lock.acquire() and time.time() < until:
            time.sleep(0.02)
        try:
            data = load(path)
            before = json.dumps(data)
            yield data
            if json.dumps(data) != before:
                save(data, path)
        finally:
            lock.release()


# --------------------------------------------------------- used by a sync

def _seen_from(answer, service):
    """(song's key, its match on service). an answer holds both ways, so one given while syncing to
    the other platform is turned around. None when that isn't possible"""
    if answer["service"] == service:
        return answer["key"], answer["candidate"]
    key, song = answer["key"], dict(answer["source"])
    if key.startswith("spotify:track:"):
        song["uri"] = key
    elif key.startswith("anghami:"):
        song["id"] = key.split(":", 1)[1]
    else:
        return None
    return choice_key(answer["candidate"]), song


def _answers_for(service, data, same):
    # turned around ones first, so one given in this direction has the last word
    answers = sorted((a for a in data["answers"] if a["same"] == same and not a.get("ignored")), key=lambda a: a["service"] == service)
    for a in answers:
        seen = _seen_from(a, service)
        if seen:
            yield a, *seen


def known(service, data=None):
    """{source song's choice_key: the song the user said it is} on service"""
    return {key: {**song, **({"linked": True} if a.get("linked") else {})}
            for a, key, song in _answers_for(service, data or load(), True)}


def rejected(service, data=None):
    """{source song's choice_key: ids of songs the user said it isn't} on service"""
    out = {}
    for _a, key, song in _answers_for(service, data or load(), False):
        out.setdefault(key, set()).add(_candidate_id(song))
    return out


def ignored(service, data=None):
    """choice_keys of songs the user doesn't want looked for on service"""
    return {a["key"] for a in (data or load())["answers"] if a["service"] == service and a.get("ignored")}


def update_pending(pair, service, asked, open_keys, path=None):
    """after a sync: asked is [(source, candidate, score, weak)], open_keys the choice_keys of songs
    still without a match. keeps the questions that still matter, drops the rest, adds the new ones.
    weak: no match was found and candidate is only the closest song, or None. it never needs an answer.
    returns how many new questions there are"""
    with _editing(path) as data:
        answered = {item_key(a) for a in data["answers"]}
        items = {}
        for source, candidate, score, weak in asked:
            item = {"id": uuid.uuid4().hex[:12], "pair": pair, "service": service, "key": choice_key(source),
                    "source": _slim(source), "candidate": _slim(candidate or {}),
                    "score": round(score) if score is not None else None, "asked": time.time(),
                    **({"weak": True} if weak else {})}
            if item_key(item) not in answered:
                items.setdefault(item_key(item), item)
        kept = []
        for p in data["pending"]:
            again = items.get(item_key(p))
            if again and bool(again.get("weak")) == bool(p.get("weak")):
                del items[item_key(p)]
            elif again or (p["pair"] == pair and p["service"] == service
                           and (p.get("weak") or p["key"] not in open_keys)):
                continue
            kept.append(p)
        data["pending"] = kept + list(items.values())
    return sum(not i.get("weak") for i in items.values())


# ----------------------------------------------------------- the user's side

def pending(path=None):
    return load(path)["pending"]


def _file(data, item, how, linked=False):
    this, song = item_key(item), (item["service"], item["key"])
    # a yes or an ignore is about the song as a whole: one per song, and it closes its other questions
    whole = how != "no"
    data["answers"] = [a for a in data["answers"] if item_key(a) != this
                       and not (whole and (a["same"] or a.get("ignored")) and (a["service"], a["key"]) == song)]
    data["pending"] = [p for p in data["pending"] if item_key(p) != this
                       and not (whole and (p["service"], p["key"]) == song)]
    data["answers"].append({**{k: item[k] for k in ("pair", "service", "key", "source")},
                            "candidate": {} if how == "ignore" else item["candidate"], "same": how == "yes",
                            **({"linked": True} if linked else {}), **({"ignored": True} if how == "ignore" else {}),
                            "answered": time.time()})
    if item.get("weak") and how == "no":  # still not found, so it can still get a link or be ignored
        data["pending"].append({**item, "id": uuid.uuid4().hex[:12], "candidate": {}, "score": None})


def answer(items, how, path=None):
    """files "yes", "no" or "ignore" for questions, or in place of earlier answers. it counts even when a
    sync has dropped the question meanwhile. one without a song to compare with can only be ignored"""
    with _editing(path) as data:
        for item in items:
            if how == "ignore" or item.get("candidate"):
                _file(data, item, how, linked=how == "yes" and bool(item.get("linked")))


def add_link(pair, service, key, source, candidate, path=None):
    """the user gave the song's link on service: that song is used for source (filed under key) from
    now on"""
    with _editing(path) as data:
        _file(data, {"pair": pair, "service": service, "key": key, "source": _slim(source),
                     "candidate": _slim(candidate)}, "yes", linked=True)


def forget(items, path=None):
    """drops questions and answers as if they never came up. the song is searched for again"""
    gone = {item_key(i) for i in items}
    with _editing(path) as data:
        for part in ("pending", "answers"):
            data[part] = [i for i in data[part] if item_key(i) not in gone]


def everything(path=None):
    """[(state, item)] of every question and answer: "waiting" ones first, then "yes", "link", "no" and
    "ignored", newest first"""
    data = load(path)
    waiting = sorted(data["pending"], key=lambda p: p.get("asked") or 0, reverse=True)
    done = sorted(data["answers"], key=lambda a: a.get("answered") or 0, reverse=True)
    return [("waiting", p) for p in waiting] + [
        ("ignored" if a.get("ignored") else "no" if not a["same"] else "link" if a.get("linked") else "yes", a) for a in done]


def pair_changed(old, new=None, path=None):
    """a pair was renamed, or removed (new is None): its questions go with it, its answers stay"""
    with _editing(path) as data:
        if new is None:
            data["pending"] = [p for p in data["pending"] if p["pair"] != old]
        else:
            for item in data["pending"] + data["answers"]:
                if item["pair"] == old:
                    item["pair"] = new
