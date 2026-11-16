"""Offline tests for the Studio's logic: import flags and proposals, edits that keep your
choices, writing to the right sheet row, and the MakePlayingCards print run.

    python -m unittest discover tools/tests          (from the repo root)

Nothing here touches Google or private/: each test works on a throwaway local book.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playacourt import intake, localstore, printrun, render, rules, schema, store, suggest  # noqa: E402

HEADER = ["Timestamp", "Email Address", "Name for your card", "Camp", "Role", "Feature #1", "Feature #2",
          "Feature #3", "Do you give permission to use your image for AI art?", "Image to base your card on",
          "Flavor text idea", "Anything else?"]


def row(ts, email, name, camp, role, f1="", f2="", f3="", perm="I give permission", image="", flavor="", extra=""):
    return dict(zip(HEADER, [ts, email, name, camp, role, f1, f2, f3, perm, image, flavor, extra]))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.wb = localstore.open_local(self.dir / "book.json")     # seeded with the six sample cards

    def reopen(self):
        return localstore.open_local(self.dir / "book.json")


class Mapping(Base):
    def test_real_form_headers(self):
        m, extras = intake.map_columns(HEADER)
        self.assertEqual(m["name"], "Name for your card")
        self.assertEqual(m["class_requested"], "Role")
        self.assertEqual([m[f"known_for_{i}"] for i in (1, 2, 3)], ["Feature #1", "Feature #2", "Feature #3"])
        self.assertEqual(m["photo_consent"], "Do you give permission to use your image for AI art?")
        self.assertEqual(m["photo_file_id"], "Image to base your card on")
        self.assertEqual(m["flavor"], "Flavor text idea")
        self.assertEqual(extras, ["Anything else?"])

    def test_consent(self):
        for yes in ("yes", "Yes!", "I give permission to use my photo", "ok"):
            self.assertTrue(store.consent_ok(yes), yes)
        for no in ("", "no", "I do not give permission", "No thanks", "don't use it"):
            self.assertFalse(store.consent_ok(no), no)


class Proposals(Base):
    def test_tags_come_from_answers_first(self):
        t = suggest.tags({"known_for_1": "Playing guitar", "known_for_2": "Fire spinning", "camp_raw": "Snack Shack"})
        self.assertEqual([x["tag"] for x in t], ["Sound", "Fire"])
        self.assertIn("Playing guitar", t[0]["source"])

    def test_camp_matching(self):
        self.assertEqual(suggest.camp(self.wb, "the fire circle")["kind"], "existing")
        self.assertEqual(suggest.camp(self.wb, "Fire Circle")["kind"], "existing")          # alias
        near = suggest.camp(self.wb, "Fire Circl")
        self.assertEqual((near["kind"], near["camp"]), ("near", "The Fire Circle"))
        self.assertEqual(suggest.camp(self.wb, "staff camping")["kind"], "rogue")
        self.assertEqual(suggest.camp(self.wb, "Zed", "Zed")["kind"], "rogue")              # their own name
        new = suggest.camp(self.wb, "Feral Cats")
        self.assertEqual(new["kind"], "new")
        self.assertNotIn(new["badge"], {c["badge"] for c in self.wb.camps()})              # FC is taken

    def test_badge(self):
        self.assertEqual(suggest.auto_badge("The Corn'r Store"), "CS")
        self.assertEqual(suggest.auto_badge("UnCommissary"), "UC")


class ImportFlags(Base):
    def first_import(self):
        rows = [row("11/1/2026 10:00:00", "a@example.com", "Ember", "The Fire Circle", "Knight", "Fire spinning", "DJ sets"),
                row("11/1/2026 11:00:00", "b@example.com", "Biscuit", "Feral Cats", "Page", "Baking", flavor="Still warm.")]
        res = intake.classify(self.wb, rows, HEADER)
        self.assertEqual([e["flag"] for e in res["entries"]], ["new", "new"])
        rep = intake.commit(self.wb, res["entries"])
        self.assertEqual(len(rep["added"]), 2)
        return rows

    def test_new_cards_get_proposals(self):
        self.first_import()
        wb = self.reopen()
        ember, biscuit = wb.get("PC1-007"), wb.get("PC1-008")
        self.assertEqual((ember["tag1"], ember["tag2"], ember["tags_src"]), ("Fire", "Sound", "Placeholder"))
        self.assertEqual((ember["class"], ember["class_src"], ember["camp_key"]), ("Knight", "Placeholder", "The Fire Circle"))
        self.assertEqual((biscuit["flavor"], biscuit["flavor_src"]), ("Still warm.", "Form"))
        self.assertEqual(wb.find_camp("Feral Cats")["status"], "new")
        self.assertEqual(wb.people()["PC1-008"]["email"], "b@example.com")

    def test_reimport_is_quiet_then_flags_changes_and_duplicates(self):
        rows = self.first_import()
        res = intake.classify(self.wb, rows, HEADER)
        self.assertEqual([e["flag"] for e in res["entries"]], ["imported", "imported"])

        rows[0] = dict(rows[0], **{"Feature #2": "Welding"})                                          # edited answer
        rows.append(row("11/3/2026 09:00:00", "b@example.com", "Biscuit the Baker", "Feral Cats", "Queen", "Baking"))  # resubmitted
        rows.append(row("11/3/2026 09:30:00", "c@example.com", "Cinder", "none", "Joker", "Late night raves"))
        res = intake.classify(self.wb, rows, HEADER)
        flags = {e["name"]: e for e in res["entries"]}
        self.assertEqual(flags["Ember"]["flag"], "changed")
        self.assertEqual([(d["field"], d["old"], d["new"]) for d in flags["Ember"]["diff"]], [("known_for_2", "DJ sets", "Welding")])
        dup = flags["Biscuit the Baker"]
        self.assertEqual((dup["flag"], dup["match"], dup["match_why"], dup["action"]), ("duplicate", "PC1-008", "same email", "update"))
        self.assertEqual(flags["Cinder"]["flag"], "new")
        self.assertEqual(flags["Cinder"]["proposal"]["camp"]["kind"], "rogue")
        self.assertNotIn("person", intake.public_entry(dup))                                           # no contact details to the page

        rep = intake.commit(self.wb, res["entries"])
        self.assertEqual(len(rep["added"]), 1)
        self.assertEqual(len(rep["updated"]), 2)
        wb = self.reopen()
        self.assertEqual(len(wb.cards()), 9)                                                           # 6 samples + Ember, Biscuit, Cinder
        self.assertEqual(wb.get("PC1-007")["known_for_2"], "Welding")
        self.assertIn("Sign-up answers changed", wb.get("PC1-007")["review_note"])
        self.assertEqual(wb.get("PC1-008")["name"], "Biscuit the Baker")
        self.assertEqual(wb.get("PC1-009")["camp_src"], "Ethos")
        # everything is settled: a third check offers nothing
        again = intake.classify(wb, rows, HEADER)
        self.assertEqual({e["flag"] for e in again["entries"]}, {"imported"})

    def test_ignored_duplicate_is_remembered(self):
        rows = self.first_import()
        rows.append(row("11/4/2026 08:00:00", "a@example.com", "Ember", "The Fire Circle", "King"))
        res = intake.classify(self.wb, rows, HEADER)
        dup = res["entries"][-1]
        intake.commit(self.wb, res["entries"], {dup["key"]: {"action": "ignore"}})
        wb = self.reopen()
        self.assertEqual(wb.get("PC1-007")["class_requested"], "Knight")
        self.assertEqual(intake.classify(wb, rows, HEADER)["entries"][-1]["flag"], "imported")

    def test_two_submissions_in_one_import(self):
        rows = [row("11/1/2026 10:00:00", "d@example.com", "Dusty", "Feral Cats", "Page", "Cooking"),
                row("11/2/2026 10:00:00", "d@example.com", "Dusty", "Feral Cats", "King", "Building")]
        res = intake.classify(self.wb, rows, HEADER)
        self.assertEqual([(e["flag"], e["action"]) for e in res["entries"]], [("duplicate", "ignore"), ("new", "add")])
        rep = intake.commit(self.wb, res["entries"])
        self.assertEqual(len(rep["added"]), 1)
        self.assertEqual(self.reopen().get("PC1-007")["class_requested"], "King")

    def test_locked_card_is_not_updated(self):
        rows = self.first_import()
        self.wb.update("PC1-007", {"locked": "yes"})
        rows[0] = dict(rows[0], **{"Feature #1": "Juggling"})
        e = intake.classify(self.wb, rows, HEADER)["entries"][0]
        self.assertEqual((e["flag"], e["actions"]), ("changed", ["skip"]))

    def test_command_line_intake_adds_only_new(self):
        rows = self.first_import()
        rows.append(row("11/5/2026 08:00:00", "a@example.com", "Ember", "The Fire Circle", "King"))
        rep = intake.run(self.wb, rows, HEADER)
        self.assertEqual(rep["added"], [])
        self.assertEqual(len(rep["duplicates"]), 1)


class Editing(Base):
    def studio(self):
        from playacourt.studio import server
        s = server.Studio.__new__(server.Studio)
        s.local, s.wb, s.renderer, s.pending = True, self.wb, None, None
        return s

    def test_edit_claims_the_field(self):
        s = self.studio()
        self.wb.update("PC1-006", {"ability_src": "AI draft", "power_src": "AI draft"})
        v = s.save_card("PC1-006", {"ability": "Copy any ability in your camp."})
        self.assertEqual((v["ability"], v["ability_src"]), ("Copy any ability in your camp.", "Known"))
        self.assertEqual(v["power_src"], "AI draft")                    # untouched fields keep their why
        self.assertEqual(self.reopen().get("PC1-006")["ability_src"], "Known")
        # a redraft from Claude Code now leaves the ability alone
        from playacourt.generate import apply_draft
        draft = {"class": "Page", "camp": "", "badge": "", "power": 4, "tag1": "Fire", "tag2": "", "scope": "Self",
                 "timing": "", "ability": "Something else.", "flavor": "x", "rarity": "Uncommon", "ability_value": 1.0,
                 "art_brief": "A spinner.", "notes": "n"}
        updates, errs, _ = apply_draft(self.wb.get("PC1-006"), self.wb, draft)
        self.assertEqual(errs, [])
        self.assertNotIn("ability", updates)
        self.assertEqual(updates["power"], "4")

    def test_balance_why_is_kept(self):
        v = self.studio().save_card("PC1-001", {"power": "4"})
        self.assertEqual((v["power"], v["power_src"]), ("4", "Balance"))

    def test_checks_and_lock(self):
        s = self.studio()
        v = s.save_card("PC1-002", {"ability": "x" * 140})
        self.assertTrue(any("140 characters" in e for e in v["_errors"]))
        s.save_card("PC1-002", {"locked": "yes"})
        from playacourt.studio.server import Problem
        with self.assertRaises(Problem):
            s.save_card("PC1-002", {"ability": "All [Food] get +2."})
        s.save_card("PC1-002", {"locked": ""})
        self.assertEqual(s.save_card("PC1-002", {"ability": "All [Food] get +2."})["_errors"], [])

    def test_camp_badge_flows_to_members(self):
        s = self.studio()
        s.save_camp("The Fire Circle", {"badge": "TFC"})
        self.assertEqual(self.wb.get("PC1-006")["badge"], "TFC")
        s.save_camp("The Fire Circle", {"camp": "Fire Circle Camp"})
        self.assertEqual(self.wb.get("PC1-006")["camp"], "Fire Circle Camp")
        self.assertIsNotNone(self.wb.find_camp("The Fire Circle"))      # old name kept as an alias

    def test_ultra_rare(self):
        s = self.studio()
        made = s.new_ultra({"from": "PC1-002", "editions": ["Ultra rare · Queen", "Ultra rare"]})
        self.assertEqual(made, ["PC1-U01", "PC1-U02"])
        c = self.wb.get("PC1-U01")
        self.assertEqual((c["name"], c["class"], rules.court(c), rules.is_full(c)), ("Mama Rik", "Queen", "Queen", True))
        self.assertEqual(self.wb.next_card_id(), "PC1-007")              # ultras don't shift normal numbering
        s.save_card("PC1-U01", {"power": "9", "ability": "All [Food] get +3.", "label2": "If this wins:", "ability2": "Draw a card."})
        errs, _ = rules.check(self.wb.get("PC1-U01"))
        self.assertEqual(errs, [])
        body = render.card_body(self.wb.get("PC1-U01"), self.wb.settings())
        self.assertIn('class="card fa"', body)
        self.assertIn(">Q</div>", body)                                  # court letter in the corner
        self.assertIn("QUEEN OF QUEENS", body)
        self.assertIn("If this wins:", body)
        self.assertIn("--ar 11:15", s.view(self.wb.get("PC1-U01"))["_prompt"])


class SheetRows(unittest.TestCase):
    """Writes find their row by Card ID, so a sheet sorted while the Studio is open is safe."""

    def test_write_follows_a_moved_row(self):
        header = schema.TAB_HEADERS[schema.TAB_CARDS]
        cards = [{"Card ID": "PC1-001", "Status": "review", "Name": "A"}, {"Card ID": "PC1-002", "Status": "review", "Name": "B"}]

        class Sheet:      # the "live" sheet, which the user has re-sorted since it was read
            order = ["PC1-002", "PC1-001"]
            written = []

            def read_column(self, _id, tab, col):
                return list(self.order)

            def write_cells(self, _id, tab, hdr, row_index, fields):
                self.written.append((self.order[row_index], fields))

            def append_rows(self, *a):
                pass

        sheet = Sheet()
        wb = store.Workbook(tables={schema.TAB_CARDS: (cards, header)}, writer=sheet)
        wb.update("PC1-001", {"name": "A2"})
        self.assertEqual(sheet.written, [("PC1-001", {"Name": "A2"})])
        sheet.order = ["PC1-002"]                                        # the row was deleted in the sheet
        with self.assertRaises(SystemExit):
            wb.update("PC1-001", {"name": "A3"})


class PrintRun(Base):
    def test_run_and_tiers(self):
        run = printrun.parse_run('[{"id":"pc1-001","qty":2},{"id":"PC1-003"},{"bad":1}]')
        self.assertEqual(printrun.slots(run), ["PC1-001", "PC1-001", "PC1-003"])
        self.assertEqual([printrun.tier_for(n) for n in (1, 18, 19, 55, 56, 613)], [18, 18, 36, 55, 72, None])
        self.assertEqual(printrun.parse_run("not json"), [])

    def test_preflight_names_what_to_fix(self):
        pre = printrun.preflight(self.wb, [{"id": "PC1-001", "qty": 1}, {"id": "PC1-099", "qty": 1}])
        fixes = {(e["id"], e["fix"]) for e in pre["errors"]}
        self.assertIn(("PC1-001", "art"), fixes)          # no art yet
        self.assertIn(("PC1-001", "approve"), fixes)      # status review → would print "draft"
        self.assertIn(("PC1-099", "remove"), fixes)
        self.assertEqual((pre["count"], pre["tier"], pre["unused"]), (2, 18, 16))
        self.assertTrue(printrun.preflight(self.wb, [])["errors"])


if __name__ == "__main__":
    unittest.main()
