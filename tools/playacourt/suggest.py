"""Proposals made at import time, before anyone has designed the card.

These are keyword rules, not AI: quick first guesses the designer confirms or changes in the
Studio. Tags follow the ethos tag table (literal sources, "known for" answers before the camp).
"""
import re
from difflib import SequenceMatcher

from . import schema
from .store import is_rogue_answer, norm

# keyword → tag, from the ability ethos tag table. First matching rule wins for each answer.
TAG_RULES = [
    ("Food", r"cook|food|kitchen|commiss|tasting|serving|snack|store|\bbak|chef|drink|\btea\b|coffee|\bbar\b|grill|feed"),
    ("Sound", r"music|guitar|drum|dj\b|sing|song|sound|band|bass|instrument|piano|violin"),
    ("Dance", r"danc"),
    ("Fire", r"fire|\bpoi\b|flame|burn"),
    ("Glow", r"light|\bled\b|glow|lantern|neon"),
    ("Vehicle", r"art car|bike|mutant|vehicle"),      # before Art, so "art cars" is a vehicle
    ("Art", r"\bart\b|paint|craft|costume|piñata|pinata|mural|sculpt|draw|sew"),
    ("Build", r"plan|fix|build|execut|logistic|construct|weld|carpent"),
    ("Care", r"care|host|kind|medic|welcom|joy|smile|smiling|heart|hug"),
    ("Crew", r"staff|volunt|team|crew|getting (shit|things|stuff) done|organi[sz]"),
    ("Night", r"late night|rave|after dark|night|party"),
]
_RULES = [(tag, re.compile(rx, re.I)) for tag, rx in TAG_RULES]


def tags(answers):
    """Up to two tags with where each came from: [{"tag": "Sound", "source": "Known for 3: 'Playing guitar'"}].
    `answers` has known_for_1..3 and camp_raw."""
    out = []
    for key, label in (("known_for_1", "Known for 1"), ("known_for_2", "Known for 2"),
                       ("known_for_3", "Known for 3"), ("camp_raw", "Camp")):
        text = str(answers.get(key, "") or "").strip()
        if not text:
            continue
        for tag, rx in _RULES:
            if rx.search(text):
                if tag not in [t["tag"] for t in out]:
                    out.append({"tag": tag, "source": f"{label}: '{text}'"})
                break
    return out[:2]


def auto_badge(camp, taken=()):
    """Two capital letters for a camp, avoiding badges already in use."""
    camp = str(camp or "").strip()
    caps = re.findall(r"[A-Z]", camp)
    words = [w for w in re.split(r"[^A-Za-z0-9']+", camp) if w and w.lower() not in ("the", "of", "and", "a", "an")]
    letters = re.sub(r"[^A-Za-z0-9]", "", "".join(words)).upper()
    options = []
    if len(words) == 1 and len(caps) >= 2:
        options.append("".join(caps[:2]))
    if len(words) >= 2:
        options.append((words[0][0] + words[1][0]).upper())
        if len(words) >= 3:
            options.append("".join(w[0] for w in words[:3]).upper())
    if len(letters) >= 2:
        options += [letters[:2]] + [letters[0] + c for c in letters[2:]]
    taken = {str(t).upper() for t in taken if t}
    for b in options:
        if len(b) >= 2 and b not in taken:
            return b
    return options[0] if options else ""


def camp(wb, camp_raw, person_name=""):
    """What to do with the camp someone wrote:
    {"kind": "existing" | "near" | "rogue" | "new" | "none", "camp": name, "badge": proposed badge}."""
    raw = str(camp_raw or "").strip()
    hit = wb.find_camp(raw)
    if hit:
        return {"kind": "existing", "camp": hit["camp"], "badge": hit.get("badge", "")}
    if is_rogue_answer(raw, person_name):
        return {"kind": "rogue", "camp": "", "badge": ""}
    key = norm(raw)
    best, score = None, 0.0
    for c in wb.camps():
        for n in [c["camp"]] + [a for a in c.get("aliases", "").split(",") if a.strip()]:
            k = norm(n)
            if not k:
                continue
            s = SequenceMatcher(None, key, k).ratio()
            if min(len(key), len(k)) >= 5 and (key in k or k in key):
                s = max(s, 0.9)
            if s > score:
                best, score = c, s
    if best and score >= 0.82:
        return {"kind": "near", "camp": best["camp"], "badge": best.get("badge", ""), "wrote": raw}
    return {"kind": "new", "camp": raw, "badge": auto_badge(raw, [c.get("badge") for c in wb.camps()])}


def klass(answer):
    for c in schema.CLASSES:
        if c.lower() in str(answer or "").lower():
            return c
    return ""
