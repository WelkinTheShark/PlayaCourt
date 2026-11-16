"""The card workbook: the Google Sheet "Playa Court Cards" in Drive/PlayaCourt.

This is the only place card data lives. Scripts read it, write their results back to it,
and keep nothing on disk except gitignored work files (drafting packets/drafts) and
short-lived temp files while rendering.

Tabs are read by header text, so column order in the sheet doesn't matter, and columns added
by `upgrade-sheet` simply appear at the end.
"""
import os
import re
import shutil
import uuid
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10: pip install tomli
    import tomli as tomllib

from . import schema

REPO = Path(__file__).resolve().parents[2]
PRIVATE = REPO / "private"          # gitignored: credentials, config, work files
SECRETS = PRIVATE / "secrets"
CONFIG = PRIVATE / "config.toml"
WORK = PRIVATE / "work"             # packets/ and drafts/ for Claude Code drafting

ROGUE_ANSWERS = {"", "none", "na", "n/a", "no", "nope", "wherever", "anywhere", "open camping",
                 "open camp", "staff", "staff camping", "volunteer", "volunteers", "crew", "tbd", "?"}


def load_config():
    if CONFIG.exists():
        with open(CONFIG, "rb") as f:
            return tomllib.load(f)
    return {}


def sheet_id():
    sid = os.environ.get("PC_SHEET_ID") or load_config().get("google", {}).get("spreadsheet_id")
    if not sid:
        raise SystemExit("Set [google] spreadsheet_id in private/config.toml (the ID in the "
                         "Playa Court Cards sheet URL), or the PC_SHEET_ID environment variable.")
    return sid


def norm(s):
    """Loose match key for camp names: case, 'the', punctuation and spaces ignored."""
    s = re.sub(r"^\s*the\s+", "", str(s or "").lower())
    return re.sub(r"[^a-z0-9]", "", s)


def is_rogue_answer(camp_raw, person_name=""):
    raw = str(camp_raw or "").strip().lower()
    if raw in ROGUE_ANSWERS or any(w in raw for w in ("staff", "volunteer")):
        return True
    return bool(person_name) and norm(raw) == norm(person_name)


def consent_ok(answer):
    """True when a photo-consent answer says yes: 'yes', or a sentence such as
    'I give permission to use my photo'. Anything negative or blank is no."""
    a = str(answer or "").strip().lower()
    if not a or re.search(r"\b(no|not|don't|dont|do not|never)\b", a):
        return False
    return a in schema.YES or a.startswith("yes") or "permission" in a or "consent" in a or "i give" in a or a == "ok"


class _Tab:
    """One sheet tab: rows as dicts keyed by code field names."""

    def __init__(self, name, rows, header, header_of):
        self.name, self.header, self.header_of = name, header, header_of
        to_key = {h: k for k, h in header_of.items()}
        self.rows = []
        for r in rows:
            d = {k: "" for k in header_of}
            d.update({to_key[h]: v for h, v in r.items() if h in to_key})
            self.rows.append(d)
        self.missing = [h for h in header_of.values() if h not in header]


class DriveFiles:
    """Card art and finished cards in Google Drive. Folders are named by their Settings key."""

    def __init__(self, wb):
        self.wb = wb

    def put(self, path, folder_key, name, mime="image/png"):
        from . import gapi
        folder = self.wb.settings().get(folder_key)
        if not folder:
            raise SystemExit(f"Settings has no '{schema.SETTINGS_LABEL.get(folder_key, folder_key)}'. "
                             "Run `python tools/pc.py upgrade-sheet`.")
        return gapi.upload(Path(path), folder, name, mime=mime)

    def replace(self, file_id, path, mime="image/png"):
        from . import gapi
        gapi.replace_content(file_id, Path(path), mime=mime)

    def get(self, file_id, dest):
        from . import gapi
        return gapi.download(file_id, Path(dest))


class LocalFiles:
    """The same, as plain files under a folder (local mode and tests). A file's ID is its
    path relative to that folder."""

    def __init__(self, root):
        self.root = Path(root)

    def put(self, path, folder_key, name, mime="image/png"):
        fid = f"{folder_key}/{uuid.uuid4().hex[:8]}-{name}"
        (self.root / fid).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, self.root / fid)
        return fid

    def replace(self, file_id, path, mime="image/png"):
        shutil.copyfile(path, self.root / file_id)

    def get(self, file_id, dest):
        src = self.root / file_id
        if not src.is_file():
            raise FileNotFoundError(f"No stored file '{file_id}'")
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        return Path(dest)


class Workbook:
    """Reads every tab once; update/add methods write straight back to the sheet.

    For local mode and offline tests pass tables={tab: (rows, header)} and a writer with
    write_cells/append_rows (writer=None keeps writes in memory), plus files= for art storage.
    """

    def __init__(self, spreadsheet_id=None, tables=None, writer="google", files=None):
        if tables is None:
            from . import gapi  # needs the Google client libraries
            self.g = gapi
            self.id = spreadsheet_id or sheet_id()
            self.source = "google"
            self.files = files or DriveFiles(self)
            read = lambda tab: gapi.read_tab(self.id, tab, missing_ok=True)
        else:
            self.g = None if writer in (None, "google") else writer
            self.id = None
            self.source = "local"
            self.files = files or LocalFiles(PRIVATE / "data" / "files")
            read = lambda tab: tables.get(tab, ([], []))
        self.cards_tab = _Tab(schema.TAB_CARDS, *read(schema.TAB_CARDS), schema.CARD_HEADER)
        if not self.cards_tab.header:
            raise SystemExit("The Cards tab is empty or missing.")
        core = {"Card ID", "Status", "Name"} & set(self.cards_tab.missing)
        if core:
            raise SystemExit(f"Cards tab is missing core columns: {', '.join(sorted(core))}")
        self.camps_tab = _Tab(schema.TAB_CAMPS, *read(schema.TAB_CAMPS), schema.CAMP_HEADER)
        self.people_tab = _Tab(schema.TAB_PEOPLE, *read(schema.TAB_PEOPLE), schema.PEOPLE_HEADER)
        self.guides_tab = _Tab(schema.TAB_GUIDELINES, *read(schema.TAB_GUIDELINES), schema.GUIDELINE_HEADER)
        self.intake_tab = _Tab(schema.TAB_INTAKE, *read(schema.TAB_INTAKE), schema.INTAKE_HEADER)

        settings, _ = read(schema.TAB_SETTINGS)
        s_key = {label: k for k, label in schema.SETTINGS_LABEL.items()}
        self._settings = dict(schema.SETTINGS_DEFAULTS)
        self._settings_rows = {}
        self._settings_n = len(settings)
        for i, r in enumerate(settings):
            k = s_key.get(r.get("Setting", ""))
            if k:
                self._settings[k] = r.get("Value", "")
                self._settings_rows[k] = i
        self._cards = [c for c in self.cards_tab.rows if c["card_id"]]

    # ---------- reading ----------
    def cards(self):
        return self._cards

    def camps(self):
        return [c for c in self.camps_tab.rows if c["camp"]]

    def people(self):
        return {p["card_id"]: p for p in self.people_tab.rows if p.get("card_id")}

    def settings(self):
        return self._settings

    def intake_log(self):
        return [r for r in self.intake_tab.rows if r.get("form_timestamp")]

    def needs_upgrade(self):
        need = {t.name: t.missing for t in (self.cards_tab, self.camps_tab, self.people_tab, self.guides_tab,
                                            self.intake_tab) if t.missing}
        missing = [label for key, label, _, _ in schema.SETTINGS if key not in self._settings_rows]
        if missing:
            need[schema.TAB_SETTINGS] = missing
        return need

    def snapshot(self):
        """Every tab as {tab: [row as {sheet header: value}]}, for backups."""
        out = {t.name: [{t.header_of[k]: v for k, v in r.items() if v != ""} for r in t.rows]
               for t in (self.cards_tab, self.camps_tab, self.people_tab, self.guides_tab, self.intake_tab)}
        out[schema.TAB_SETTINGS] = [{"Setting": schema.SETTINGS_LABEL[k], "Value": v}
                                    for k, v in self._settings.items()]
        return out

    def locked(self, row):
        return str(row.get("locked", "")).strip().lower() in schema.YES

    def find_camp(self, name):
        """Camps row whose name or any alias loosely matches `name`, else None."""
        key = norm(name)
        if not key:
            return None
        for c in self.camps():
            names = [c["camp"]] + [a for a in c.get("aliases", "").split(",") if a.strip()]
            if key in {norm(n) for n in names}:
                return c
        return None

    def camp_for(self, card):
        return (self.find_camp(card.get("camp_key")) or self.find_camp(card.get("camp"))
                or self.find_camp(card.get("camp_raw")))

    def camp_members(self, camp):
        return [c for c in self._cards if self.camp_for(c) is camp]

    def guidelines_for(self, card):
        """Everything that should steer this card, broadest first, the card's own last
        (later lines win where they conflict)."""
        out = []
        for g in self.guides_tab.rows:
            if g.get("active", "").strip().lower() not in schema.YES or not g.get("guideline"):
                continue
            kind, which = g.get("applies_to", ""), g.get("which", "").strip()
            camp = self.camp_for(card)
            hit = (kind == "All cards"
                   or (kind == "Camp" and (self.find_camp(which) is camp if camp else
                                           norm(which) in (norm(card.get("camp")), norm(card.get("camp_raw")))))
                   or (kind == "Class" and which.lower() == card.get("class", "").lower())
                   or (kind == "Tag" and which.strip("[]").lower() in {t.lower() for t in (card.get("tag1"), card.get("tag2")) if t})
                   or (kind == "Card ID" and which.lower() == card["card_id"].lower()))
            if hit:
                out.append(f"[{kind}{': ' + which if which else ''}] {g['guideline']}")
        camp = self.camp_for(card)
        if camp:
            for k, label in (("theme", "theme"), ("rule_themes", "rule themes")):
                if camp.get(k):
                    out.append(f"[Camp {camp['camp']} {label}] {camp[k]}")
        if card.get("guidelines"):
            out.append(f"[This card] {card['guidelines']}")
        return out

    # ---------- writing ----------
    def _sheet_row(self, tab, index):
        """Where this row is in the sheet right now. Rows are found again by their first column
        (Card ID / Camp) just before writing, so sorting, inserting or deleting rows in the
        sheet while the tools are open can never send a write to the wrong row."""
        find = getattr(self.g, "read_column", None)
        key_field = next(iter(tab.header_of))
        key_header = tab.header_of[key_field]
        want = tab.rows[index].get(key_field, "")
        if not find or tab is self.guides_tab or not want or key_header not in tab.header:
            return index
        col = find(self.id, tab.name, tab.header.index(key_header))
        if index < len(col) and col[index] == want:
            return index
        hits = [i for i, v in enumerate(col) if v == want]
        if len(hits) != 1:
            raise SystemExit(f"Can't save: '{want}' appears {len(hits)} times in the {tab.name} tab "
                             "of the sheet. Reload from the sheet and try again.")
        return hits[0]

    def _write(self, tab, index, fields):
        fields = {k: ("" if v is None else str(v)) for k, v in fields.items()}
        if self.g:
            self.g.write_cells(self.id, tab.name, tab.header, self._sheet_row(tab, index),
                               {tab.header_of[k]: v for k, v in fields.items() if k in tab.header_of})
        for k, v in fields.items():
            tab.rows[index][k] = v

    def _append(self, tab, fields):
        row = {k: "" for k in tab.header_of}
        row.update(fields)
        tab.rows.append(row)
        if self.g:
            by_header = {tab.header_of[k]: v for k, v in row.items()}
            self.g.append_rows(self.id, tab.name, [[by_header.get(h, "") for h in tab.header]])
        return row

    def update(self, card_id, fields):
        for i, c in enumerate(self.cards_tab.rows):
            if c["card_id"] == card_id:
                self._write(self.cards_tab, i, fields)

    def add_card(self, fields):
        row = self._append(self.cards_tab, fields)
        self._cards.append(row)
        return row

    def add_person(self, fields):
        return self._append(self.people_tab, fields)

    def update_person(self, card_id, fields):
        for i, p in enumerate(self.people_tab.rows):
            if p.get("card_id") == card_id:
                return self._write(self.people_tab, i, fields)
        self.add_person(dict(fields, card_id=card_id))

    def log_intake(self, fields):
        return self._append(self.intake_tab, fields)

    def get(self, card_id):
        for c in self._cards:
            if c["card_id"].upper() == str(card_id).upper():
                return c
        return None

    def add_camp(self, fields):
        return self._append(self.camps_tab, fields)

    def update_camp(self, name, fields):
        camp = self.find_camp(name)
        if not camp:
            raise SystemExit(f"No camp '{name}' on the Camps tab.")
        self._write(self.camps_tab, self.camps_tab.rows.index(camp), fields)
        return camp

    def set_setting(self, key, value):
        self._settings[key] = value
        if not self.g:
            return
        if key in self._settings_rows:
            self.g.write_cells(self.id, schema.TAB_SETTINGS, ["Setting", "Value"],
                               self._settings_rows[key], {"Value": value})
        else:
            self.g.append_rows(self.id, schema.TAB_SETTINGS, [[schema.SETTINGS_LABEL[key], value, ""]])
            self._settings_rows[key] = self._settings_n
            self._settings_n += 1

    def next_card_id(self):
        prefix = self._settings.get("set_code") or "PC1"
        nums = [int(m.group(1)) for c in self._cards
                if (m := re.fullmatch(rf"{re.escape(prefix)}-(\d+)", c["card_id"]))]
        return f"{prefix}-{(max(nums) if nums else 0) + 1:03d}"

    def next_ultra_id(self):
        prefix = self._settings.get("set_code") or "PC1"
        nums = [int(m.group(1)) for c in self._cards
                if (m := re.fullmatch(rf"{re.escape(prefix)}-U(\d+)", c["card_id"]))]
        return f"{prefix}-U{(max(nums) if nums else 0) + 1:02d}"


def upgrade_sheet(sid=None, log=print):
    """Add any tab, column, setting or Drive folder the sheet is missing. Safe to re-run."""
    from . import gapi
    sid = sid or sheet_id()
    tabs = gapi.list_tabs(sid)
    for tab, header in schema.TAB_HEADERS.items():
        if tab not in tabs:
            gapi.add_tab(sid, tab, header)
            log(f"  added tab {tab}")
            continue
        _, current = gapi.read_tab(sid, tab)
        new = [h for h in header if h not in current]
        if new:
            gapi.add_columns(sid, tab, current, new)
            log(f"  {tab}: added columns {', '.join(new)}")
    wb = Workbook(sid)
    for key, label, default, note in schema.SETTINGS:
        if key not in wb._settings_rows:
            gapi.append_rows(sid, schema.TAB_SETTINGS, [[label, default, note]])
            log(f"  Settings: added {label}")
    wb = Workbook(sid)
    s = wb.settings()
    for key, name, parent in (("drive_trim_id", "Print (no bleed)", "drive_renders_id"),
                              ("drive_backups_id", "Backups", "drive_root_id")):
        if not s.get(key) and s.get(parent):
            wb.set_setting(key, gapi.create_folder(name, s[parent]))
            log(f"  created Drive folder {name}")
    log("Sheet is up to date.")
    return Workbook(sid)


def open_workbook(_args=None):
    """The Google Sheet, or the local book when PC_LOCAL is set (see localstore.py)."""
    if os.environ.get("PC_LOCAL"):
        from . import localstore
        return localstore.open_local()
    return Workbook()
