"""The Studio: a small local web app over the card pipeline.

    python tools/studio.py            the Google Sheet (needs private/config.toml and private/secrets/)
    python tools/studio.py --local    a local JSON book in private/data/ (no Google needed)

It serves one page (static/) and a JSON API on 127.0.0.1 only. Every card edit is written
straight to the workbook; nothing lives only in the browser. The card preview is drawn from
the same template as the print files (render.card_body).
"""
import csv
import datetime
import io
import json
import mimetypes
import os
import re
import tempfile
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from .. import art, intake, printrun, render, rules, schema, store
from ..generate import camp_fixed

STATIC = Path(__file__).parent / "static"
CACHE = store.PRIVATE / "cache" / "art"
OUT = store.PRIVATE / "out"
BACKUPS = store.PRIVATE / "backups"

# Which "why" column a hand edit claims. Editing a field in the Studio marks it as yours
# (why = Known), so drafting, intake and the Camps tab never overwrite it.
EDIT_SRC = {**{k: v for k, v in schema.SRC_OF.items() if v}, "label2": "ability_src", "ability2": "ability_src"}
READ_ONLY = {"card_id", "camp_key", "checks", "rules_hash", "rendered_hash", "art_file_id",
             "print_file_id", "trim_file_id", "display_file_id", "mj_prompt"}
EDITABLE_SETTINGS = ["set_code", "event_line", "art_style", "mj_params", "mj_sref", "bleed_in",
                     "responses_sheet_id", "responses_tab"]
KEPT_SOURCES = {"Known", "Balance", "Ethos"}


class Problem(Exception):
    """Something the user can fix; shown as a message in the page."""

    def __init__(self, msg, status=400, extra=None):
        super().__init__(msg)
        self.status, self.extra = status, extra or {}


class Studio:
    def __init__(self, local=False):
        self.local = local
        self.lock = threading.RLock()
        self.renderer = None
        self.pending = None      # the last import check, waiting for decisions
        self.load()
        self.backup()

    # ---------- data ----------
    def load(self):
        if self.local:
            from .. import localstore
            self.wb = localstore.open_local()
        else:
            self.wb = store.Workbook()
        self.pending = None

    def backup(self, to_drive=False):
        BACKUPS.mkdir(parents=True, exist_ok=True)
        path = BACKUPS / f"{datetime.datetime.now():%Y-%m-%d_%H%M%S}.json"
        path.write_text(json.dumps(self.wb.snapshot(), ensure_ascii=False, indent=1), encoding="utf-8")
        for old in sorted(BACKUPS.glob("*.json"))[:-30]:
            old.unlink()
        where = [str(path)]
        if to_drive and self.wb.source == "google" and self.wb.settings().get("drive_backups_id"):
            self.wb.files.put(path, "drive_backups_id", f"Playa Court backup {path.stem}.json", mime="application/json")
            where.append("Drive › PlayaCourt › Backups")
        return where

    def card(self, cid):
        c = self.wb.get(cid)
        if not c:
            raise Problem(f"No card {cid}.", 404)
        return c

    def view(self, c, people=None):
        """A card plus everything the page shows about it that isn't a column."""
        wb = self.wb
        errs, warns = rules.check(c)
        p = (people if people is not None else wb.people()).get(c["card_id"], {})
        camp = wb.camp_for(c)
        s = wb.settings()
        return {**c, "_errors": errs, "_warnings": warns, "_locked": wb.locked(c),
                "_stale": c.get("status") not in ("submitted", "withdrawn") and rules.needs_render(c),
                "_full": rules.is_full(c),
                "_photo": f"https://drive.google.com/file/d/{p['photo_file_id']}/view" if p.get("photo_file_id") else "",
                "_consent": store.consent_ok(p.get("photo_consent")),
                "_prompt": art.build_prompt(c, s, camp),
                "_parts": [[k, v] for k, v in art.prompt_parts(c, s, camp)] + [["parameters", art.mj_params(c, s)]],
                "_camp_row": camp["camp"] if camp else "",
                "_art": self.art_url(c)}

    def art_url(self, c):
        fid = c.get("art_file_id", "")
        return f"/art/{c['card_id']}?v={abs(hash(fid)) % 10 ** 8}" if fid else ""

    def state(self):
        wb = self.wb
        people = wb.people()
        s = wb.settings()
        run = printrun.parse_run(s.get("print_run"))
        return {
            "source": wb.source,
            "sheet_url": f"https://docs.google.com/spreadsheets/d/{wb.id}/edit" if wb.id else "",
            "needs_upgrade": wb.needs_upgrade() if wb.source == "google" else {},
            "cards": [self.view(c, people) for c in wb.cards()],
            "camps": [{**c, "_locked": wb.locked(c), "_members": [m["card_id"] for m in wb.camp_members(c)]}
                      for c in wb.camps()],
            "settings": {k: s.get(k, "") for k in EDITABLE_SETTINGS},
            "settings_help": {k: {"label": label, "note": note} for k, label, _, note in schema.SETTINGS
                              if k in EDITABLE_SETTINGS},
            "run": run, "preflight": printrun.preflight(wb, run),
            "lists": {"classes": schema.CLASSES, "tags": schema.TAGS, "scopes": schema.SCOPES,
                      "timings": schema.TIMINGS, "rarities": schema.RARITIES, "statuses": schema.STATUSES,
                      "sources": schema.SOURCES, "editions": schema.EDITIONS, "tiers": printrun.MPC_TIERS,
                      "headers": schema.CARD_HEADER, "camp_headers": schema.CAMP_HEADER},
        }

    # ---------- cards ----------
    def merged(self, c, fields):
        """The card as it would be after this edit, and the columns that change."""
        changed = {}
        for k, v in (fields or {}).items():
            if k not in schema.CARD_HEADER or k in READ_ONLY:
                continue
            v = "" if v is None else str(v)
            if v != str(c.get(k, "")):
                changed[k] = v
        for k in list(changed):
            src = EDIT_SRC.get(k)
            if src and src not in (fields or {}) and c.get(src, "") not in KEPT_SOURCES:
                changed[src] = "Known"
        return dict(c, **changed), changed

    def preview(self, cid, fields):
        c = self.card(cid)
        m, _ = self.merged(c, fields)
        v = self.view(m)
        return {"html": render.card_body(m, self.wb.settings(), self.art_url(m) or None, "display"),
                **{k: v[k] for k in ("_errors", "_warnings", "_prompt", "_parts", "_full")}}

    def save_card(self, cid, fields):
        c = self.card(cid)
        m, changed = self.merged(c, fields)
        if not changed:
            return self.view(c)
        if self.wb.locked(c) and set(changed) - {"locked", "status"}:
            raise Problem(f"{cid} is locked. Unlock it to edit.", 409)
        if c.get("status") == "submitted" and "status" not in changed and set(changed) & set(schema.GENERATED_FIELDS):
            changed["status"] = m["status"] = "drafting"
        errs, warns = rules.check(m)
        changed["checks"] = "ok" if not (errs or warns) else "; ".join([f"ERROR {x}" for x in errs] + warns)
        changed["rules_hash"] = rules.rules_hash(m)
        self.wb.update(cid, changed)
        return self.view(self.card(cid))

    def prompt_ready(self, cid):
        c = self.card(cid)
        fields = {"mj_prompt": art.build_prompt(c, self.wb.settings(), self.wb.camp_for(c))}
        if c.get("art_status", "") in ("", "none"):
            fields["art_status"] = "prompt"
        if not self.wb.locked(c):
            self.wb.update(cid, fields)
        return self.view(self.card(cid))

    def new_ultra(self, body):
        wb = self.wb
        base = wb.get(body.get("from", "")) if body.get("from") else None
        name = (body.get("name") or (base or {}).get("name") or "").strip()
        cls = body.get("class") or (base or {}).get("class") or ""
        if not name or cls not in schema.CLASSES:
            raise Problem("An ultra rare needs a name and a class.")
        made = []
        for edition in body.get("editions") or ["Ultra rare"]:
            if edition not in schema.EDITIONS or not edition:
                raise Problem(f"Unknown edition '{edition}'.")
            card = {"card_id": wb.next_ultra_id(), "status": "drafting", "name": name, "class": cls, "class_src": "Known",
                    "edition": edition, "rarity": "Rare", "art_status": "none", "scope": "Self"}
            if base:
                card.update({k: base.get(k, "") for k in ("camp", "camp_src", "badge", "camp_key", "tag1", "tag2", "tags_src",
                                                         "known_for_1", "known_for_2", "known_for_3", "my_input",
                                                         "art_notes", "art_brief", "power", "power_src")})
            wb.add_card(card)
            made.append(card["card_id"])
        return made

    # ---------- art and rendering ----------
    def art_file(self, c):
        fid = c.get("art_file_id", "")
        if not fid:
            return None
        CACHE.mkdir(parents=True, exist_ok=True)
        path = CACHE / (re.sub(r"[^A-Za-z0-9_.-]", "_", fid)[-120:] + ".img")
        if not path.exists():
            self.wb.files.get(fid, path)
        return path

    def set_art(self, cid, data, filename):
        c = self.card(cid)
        if self.wb.locked(c):
            raise Problem(f"{cid} is locked. Unlock it to change its art.", 409)
        kind = _image_kind(data)
        if not kind:
            raise Problem("That file isn't a PNG, JPEG or WebP image.")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / f"art{kind}"
            path.write_bytes(data)
            fid = art.set_art(self.wb, c, str(path))
            CACHE.mkdir(parents=True, exist_ok=True)
            (CACHE / (re.sub(r"[^A-Za-z0-9_.-]", "_", fid)[-120:] + ".img")).write_bytes(data)
        self.wb.update(cid, {"art_zoom": "", "rules_hash": rules.rules_hash(self.card(cid))})
        return self.view(self.card(cid))

    def render(self, cid, kinds):
        import pc
        c = self.card(cid)
        bad = [k for k in kinds if k not in render.KINDS]
        if bad or not kinds:
            raise Problem(f"Unknown version: {', '.join(bad) or 'none'}")
        if self.renderer is None:
            self.renderer = render.Renderer()
        out = OUT / "cards"
        with tempfile.TemporaryDirectory() as tmp:
            shots = self.renderer.render([c], self.wb.settings(), Path(tmp), {cid: self.art_file(c)}, tuple(kinds))[cid]
            out.mkdir(parents=True, exist_ok=True)
            safe = re.sub(r"[^A-Za-z0-9]+", "-", c.get("name", "")).strip("-")
            files = []
            for kind, path in shots.items():
                dest = out / f"{cid}-{safe}-{kind}.png"
                dest.write_bytes(Path(path).read_bytes())
                files.append({"kind": kind, "label": render.KIND_LABEL[kind], "name": dest.name,
                              "url": f"/out/cards/{dest.name}", "path": str(dest)})
            saved = ""
            if not self.wb.locked(c):
                try:
                    if pc.store_renders(self.wb, c, shots):
                        saved = "Drive › 3 - Finished Cards" if self.wb.source == "google" else "private/data/files"
                except SystemExit as ex:     # e.g. a Drive folder isn't set up: the local files still stand
                    saved = f"not saved to Drive: {ex}"
        return {"files": files, "saved": saved, "card": self.view(self.card(cid))}

    # ---------- import ----------
    def import_check(self, csv_text=None):
        if csv_text and csv_text.strip():
            text = csv_text.lstrip("﻿")
            delim = "\t" if "\t" in text.split("\n", 1)[0] else ","
            table = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(x.strip() for x in r)]
            if len(table) < 2:
                raise Problem("No rows found. Include the header row.")
            header = [h.strip() for h in table[0]]
            rows = [{h: (r[i].strip() if i < len(r) else "") for i, h in enumerate(header) if h} for r in table[1:]]
            source = "pasted or uploaded CSV"
        elif self.wb.source != "google":
            raise Problem("Local mode has no Drive form to read. Load or paste the responses CSV instead.")
        else:
            import pc
            rows, header = pc.read_responses(self.wb)
            source = "Form responses sheet in Drive"
        res = intake.classify(self.wb, rows, header)
        if "name" not in res["mapping"]:
            raise Problem("Couldn't find a name column in the responses. Columns seen: " + ", ".join(h for h in header if h))
        self.pending = res
        entries = [intake.public_entry(e) for e in res["entries"]]
        counts = {f: sum(e["flag"] == f for e in entries) for f in ("new", "duplicate", "changed", "imported")}
        return {"source": source, "mapping": res["mapping"], "extras": res["extras"], "entries": entries, "counts": counts}

    def import_commit(self, decisions):
        if not self.pending:
            raise Problem("Check for sign-ups first.")
        report = intake.commit(self.wb, self.pending["entries"], decisions or {})
        self.pending = None
        return report

    # ---------- camps, settings, print ----------
    def save_camp(self, name, fields, create=False):
        wb = self.wb
        camp = wb.find_camp(name)
        if not camp:
            if not create:
                raise Problem(f"No camp '{name}'.", 404)
            if not str(name).strip():
                raise Problem("The camp needs a name.")
            camp = wb.add_camp({"camp": str(name).strip(), "status": "new"})
        fields = {k: str(v) for k, v in (fields or {}).items() if k in schema.CAMP_HEADER and str(v) != str(camp.get(k, ""))}
        if not fields:
            return
        if wb.locked(camp) and set(fields) - {"locked"}:
            raise Problem(f"{camp['camp']} is locked.", 409)
        old = camp["camp"]
        if "camp" in fields:
            if not fields["camp"].strip():
                raise Problem("The camp needs a name.")
            other = wb.find_camp(fields["camp"])
            if other and other is not camp:
                raise Problem(f"There is already a camp called {other['camp']}.")
            aliases = [a.strip() for a in fields.get("aliases", camp.get("aliases", "")).split(",") if a.strip()]
            if store.norm(old) != store.norm(fields["camp"]) and old not in aliases:
                fields["aliases"] = ", ".join(aliases + [old])     # so members' answers still match
        members = wb.camp_members(camp)
        wb.update_camp(old, fields)
        for m in members:      # camp name and badge follow the Camps tab unless the card claimed them
            if wb.locked(m):
                continue
            upd = {"camp_key": camp["camp"]} if m.get("camp_key") != camp["camp"] else {}
            if m.get("camp_src", "") not in schema.OWNED_SOURCES and m.get("ability"):
                want = camp_fixed(m, wb)
                upd.update({k: v for k, v in want.items() if m.get(k, "") != v})
            if upd:
                wb.update(m["card_id"], upd)
                wb.update(m["card_id"], {"rules_hash": rules.rules_hash(wb.get(m["card_id"]))})

    def save_settings(self, fields):
        for k, v in (fields or {}).items():
            if k in EDITABLE_SETTINGS and str(v) != str(self.wb.settings().get(k, "")):
                self.wb.set_setting(k, str(v))

    def save_run(self, run):
        self.wb.set_setting("print_run", printrun.dump_run(run or []))
        return printrun.preflight(self.wb, printrun.parse_run(self.wb.settings().get("print_run")))

    def approve(self, ids):
        for cid in ids or []:
            c = self.card(cid)
            errs, _ = rules.check(dict(c, status="approved"))
            if errs:
                raise Problem(f"{cid} can't be approved yet: {'; '.join(errs)}")
            self.wb.update(cid, {"status": "approved"})
            self.wb.update(cid, {"rules_hash": rules.rules_hash(self.card(cid))})

    def export_print(self, proof):
        run = printrun.parse_run(self.wb.settings().get("print_run"))
        pre = printrun.preflight(self.wb, run)
        if pre["errors"] and not proof:
            raise Problem("Fix the problems listed first, or make a proof copy.", extra={"preflight": pre})
        if self.renderer is None:
            self.renderer = render.Renderer()
        res = printrun.export(self.wb, run, renderer=self.renderer, proof=bool(pre["errors"]))
        res["zip_url"] = "/out/print/" + Path(res["zip"]).name
        return res

    def set_back(self, data):
        from PIL import Image
        if not _image_kind(data):
            raise Problem("That file isn't a PNG, JPEG or WebP image.")
        printrun.BACK_CUSTOM.parent.mkdir(parents=True, exist_ok=True)
        Image.open(io.BytesIO(data)).convert("RGB").save(printrun.BACK_CUSTOM)


def _image_kind(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:2] == b"\xff\xd8":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ""


def make_handler(studio, port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "PlayaCourtStudio"

        def log_message(self, *a):
            pass

        # ----- plumbing -----
        def send(self, status, body, ctype="application/json", headers=None):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            elif isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith(("text/", "application/json")) else ""))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def send_file(self, path, download=False, cache=False):
            path = Path(path)
            if not path.is_file():
                return self.send(404, {"error": "Not found"})
            data = path.read_bytes()
            ctype = {".img": "image/png" if data[:4] == b"\x89PNG" else "image/webp" if data[8:12] == b"WEBP" else "image/jpeg"
                     }.get(path.suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            headers = {}
            if download:
                headers["Content-Disposition"] = f'attachment; filename="{path.name}"'
            if cache:
                headers["Cache-Control"] = "private, max-age=31536000, immutable"
            self.send(200, data, ctype, headers)

        def guard(self, post):
            # Local only: refuse other sites' pages (DNS rebinding, cross-site form posts).
            if self.headers.get("Host", "") not in hosts:
                self.send(403, {"error": "Open the Studio at http://127.0.0.1:%d" % port})
                return False
            if post and self.headers.get("X-Studio") != "1":
                self.send(403, {"error": "Not from the Studio page"})
                return False
            return True

        def run(self, fn):
            try:
                with studio.lock:
                    out = fn()
                self.send(200, out if out is not None else {"ok": True})
            except Problem as ex:
                self.send(ex.status, {"error": str(ex), **ex.extra})
            except SystemExit as ex:      # the pipeline's own user-facing errors
                self.send(400, {"error": str(ex)})
            except Exception as ex:
                traceback.print_exc()
                self.send(500, {"error": f"{type(ex).__name__}: {ex}"})

        # ----- routes -----
        def do_GET(self):
            if not self.guard(False):
                return
            path = unquote(urlparse(self.path).path)
            if path == "/":
                return self.send_file(STATIC / "index.html")
            if path.startswith("/static/"):
                f = (STATIC / path[8:]).resolve()
                return self.send_file(f) if STATIC.resolve() in f.parents else self.send(404, {"error": "Not found"})
            if path == "/card-frame":
                return self.send(200, render.TEMPLATE.replace("{{CARD}}", ""), "text/html")
            if path == "/api/state":
                return self.run(studio.state)
            if path.startswith("/art/"):
                def art_path():
                    with studio.lock:
                        return studio.art_file(studio.card(path[5:]))
                try:
                    p = art_path()
                except (Problem, SystemExit, OSError) as ex:
                    return self.send(404, {"error": str(ex)})
                return self.send_file(p, cache=True) if p else self.send(404, {"error": "No art"})
            if path == "/back":
                return self.send_file(printrun.back_path())
            if path.startswith("/out/"):
                f = (OUT / path[5:]).resolve()
                return self.send_file(f, download=True) if OUT.resolve() in f.parents else self.send(404, {"error": "Not found"})
            self.send(404, {"error": "Not found"})

        def do_POST(self):
            if not self.guard(True):
                return
            path = unquote(urlparse(self.path).path)
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            is_json = self.headers.get("Content-Type", "").startswith("application/json")
            try:
                body = json.loads(raw or b"{}") if is_json else {}
            except ValueError:
                return self.send(400, {"error": "Bad request"})
            m = re.fullmatch(r"/api/card/([^/]+)(?:/(prompt|art|render))?", path)
            if m:
                cid, what = m.group(1), m.group(2)
                if what == "prompt":
                    return self.run(lambda: studio.prompt_ready(cid))
                if what == "art":
                    return self.run(lambda: studio.set_art(cid, raw, self.headers.get("X-Name", "art")))
                if what == "render":
                    return self.run(lambda: studio.render(cid, body.get("kinds") or []))
                return self.run(lambda: studio.save_card(cid, body.get("fields")))
            routes = {
                "/api/preview": lambda: studio.preview(body.get("id"), body.get("fields")),
                "/api/ultra": lambda: {"made": studio.new_ultra(body), "state": studio.state()},
                "/api/import/check": lambda: studio.import_check(body.get("csv")),
                "/api/import/commit": lambda: {"report": studio.import_commit(body.get("decisions")), "state": studio.state()},
                "/api/camp": lambda: (studio.save_camp(body.get("name"), body.get("fields"), body.get("create")), studio.state())[1],
                "/api/settings": lambda: (studio.save_settings(body.get("fields")), studio.state())[1],
                "/api/print/run": lambda: studio.save_run(body.get("run")),
                "/api/print/export": lambda: studio.export_print(body.get("proof")),
                "/api/print/back": lambda: (studio.set_back(raw), studio.state())[1],
                "/api/approve": lambda: (studio.approve(body.get("ids")), studio.state())[1],
                "/api/reload": lambda: (studio.load(), studio.state())[1],
                "/api/backup": lambda: {"saved": studio.backup(to_drive=True)},
                "/api/upgrade": lambda: (store.upgrade_sheet(log=lambda *_: None), studio.load(), studio.state())[2],
                "/api/open": lambda: _open_folder(body.get("path")),
            }
            if path in routes:
                return self.run(routes[path])
            self.send(404, {"error": "Not found"})

    return Handler


def _open_folder(path):
    p = Path(str(path or "")).resolve()
    if store.PRIVATE.resolve() not in [p, *p.parents] or not p.exists():
        raise Problem("That folder isn't part of the Studio's output.")
    os.startfile(str(p if p.is_dir() else p.parent))  # Windows Explorer


def serve(local=False, port=8765, open_browser=True):
    studio = Studio(local=local)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(studio, port))
    url = f"http://127.0.0.1:{port}/"
    print(f"Playa Court Studio: {url}   (data: {'local file private/data/book.json' if local else 'Google Sheet'})")
    print("Leave this window open while you work. Close it, or press Ctrl+C, to stop.")
    if open_browser:
        import webbrowser
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
