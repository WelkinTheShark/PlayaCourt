"""Local mode: the same workbook kept in one JSON file instead of the Google Sheet.

Used by `studio.py --local` (try the Studio without Google, or work offline) and by the tests.
The file is private/data/book.json; art and finished cards go in private/data/files/.
It has the same tabs and column headers as the sheet, so a backup of either reads the same.
"""
import json
from pathlib import Path

from . import schema
from .store import PRIVATE, LocalFiles, Workbook

DATA = PRIVATE / "data"
BOOK = DATA / "book.json"

# The six published PC1 cards (public information only), so local mode opens with something to look at.
SAMPLE_CARDS = [
    ("PC1-001", "Jonny 5", "Joker", "UnCommissary", "UC", "5", "Food", "", "Self", "", "+1 for each [Food] in any camp.",
     "Taste this one. No, this one.", "Spirit tastings", "Commissary", "Playing guitar"),
    ("PC1-002", "Mama Rik", "Queen", "UnCommissary", "UC", "8", "Food", "Dance", "Aura", "", "All [Food] get +2.",
     "Fed, fanned and flirted with.", "Cooking", "Fan dancing", ""),
    ("PC1-003", "Stu", "King", "", "", "7", "Build", "", "Aura", "", "Your [Build] get +2.",
     "Plan it. Fix it. Drop it.", "Planning", "Fixing things", ""),
    ("PC1-004", "ISHYne", "Joker", "", "", "4", "Care", "Crew", "Self", "", "+6 against a Knight.",
     "Not your ranger, not your adult.", "Getting things done", "Smiling", ""),
    ("PC1-005", "Zaddy", "Knight", "The Corn'r Store", "CS", "5", "Food", "Art", "Self", "", "+2 for each enemy [Food].",
     "Swing first. Ask about the candy later.", "Piñatas", "Snacks", ""),
    ("PC1-006", "Wob", "Page", "The Fire Circle", "FC", "3", "Fire", "", "Self", "", "Copy any ability in any camp.",
     "Slow down. Watch. Spin it back faster.", "Fire spinning", "", ""),
]
SAMPLE_CAMPS = [("UnCommissary", "UC", "", "The community kitchen."), ("The Corn'r Store", "CS", "", "Snacks and piñatas."),
                ("The Fire Circle", "FC", "Fire Circle", "Fire spinners.")]


class LocalBook:
    """Stands in for gapi as a Workbook writer: {tab: {"header": [...], "rows": [[...], ...]}} in a JSON file."""

    def __init__(self, path=BOOK):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        changed = not self.path.exists()
        for tab, header in schema.TAB_HEADERS.items():       # the local "upgrade-sheet"
            t = self.data.setdefault(tab, {"header": [], "rows": []})
            new = [h for h in header if h not in t["header"]]
            if new:
                t["header"] += new
                changed = True
        have = {r[0] for r in self.data[schema.TAB_SETTINGS]["rows"] if r}
        for _, label, default, note in schema.SETTINGS:
            if label not in have:
                self.data[schema.TAB_SETTINGS]["rows"].append([label, default, note])
                changed = True
        if changed:
            self.save()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def tables(self):
        out = {}
        for tab, t in self.data.items():
            h = t["header"]
            out[tab] = ([{k: (r[i] if i < len(r) else "") for i, k in enumerate(h)} for r in t["rows"]], list(h))
        return out

    # --- the two calls Workbook makes on its writer ---
    def write_cells(self, _id, tab, header, row_index, fields):
        t = self.data[tab]
        row = t["rows"][row_index]
        row += [""] * (len(t["header"]) - len(row))
        for h, v in fields.items():
            if h in t["header"]:
                row[t["header"].index(h)] = v
        self.save()

    def append_rows(self, _id, tab, rows):
        t = self.data[tab]
        for r in rows:
            t["rows"].append(list(r) + [""] * (len(t["header"]) - len(r)))
        self.save()

    def seed_samples(self):
        cards, camps = self.data[schema.TAB_CARDS], self.data[schema.TAB_CAMPS]
        ch, mh = schema.CARD_HEADER, schema.CAMP_HEADER
        for (cid, name, cls, camp, badge, power, t1, t2, scope, timing, ability, flavor, k1, k2, k3) in SAMPLE_CARDS:
            d = {"card_id": cid, "status": "review", "name": name, "class_requested": cls, "camp_raw": camp or "none",
                 "known_for_1": k1, "known_for_2": k2, "known_for_3": k3, "class": cls, "class_src": "Form",
                 "camp": camp, "camp_src": "" if camp else "Ethos", "badge": badge, "power": power, "power_src": "Balance",
                 "tag1": t1, "tag2": t2, "tags_src": "Known", "scope": scope, "timing": timing, "ability": ability,
                 "ability_src": "Known", "flavor": flavor, "flavor_src": "Known", "rarity": "Uncommon",
                 "camp_key": camp, "art_status": "none"}
            cards["rows"].append([d.get(k, "") for k in (next(k for k, h in ch.items() if h == col) for col in cards["header"])])
        for camp, badge, aliases, theme in SAMPLE_CAMPS:
            d = {"camp": camp, "badge": badge, "aliases": aliases, "theme": theme, "status": "ok"}
            camps["rows"].append([d.get(k, "") for k in (next(k for k, h in mh.items() if h == col) for col in camps["header"])])
        self.save()


def open_local(path=BOOK, files=None):
    fresh = not Path(path).exists()
    book = LocalBook(path)
    if fresh:
        book.seed_samples()
    return Workbook(tables=book.tables(), writer=book, files=files or LocalFiles(Path(path).parent / "files"))
