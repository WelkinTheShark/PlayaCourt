"""Import sign-up responses into the processing sheet, with every response flagged first.

`classify` reads the Form responses and writes nothing. Each response gets one flag:

- new        never seen, and nobody on the Cards tab looks like the same person.
- duplicate  a response not imported before, from someone who already has a card (same email,
             full name or card name), or an earlier response replaced by a newer one in the
             same import.
- changed    imported before, but the sign-up answers are different now.
- imported   already in, nothing to do (or already decided: see the Intake log tab).

New entries come with proposals from suggest.py (class, tags, camp/badge). `commit` then
carries out one decision per response: add / update / ignore / skip.

- Cards: a new row (next card ID, status submitted) with the sign-up answers; anything the
  form asked that isn't mapped goes to Form extras.
- People (private): contact details, photo link and photo consent.
- Camps: matched by name or alias. Unknown camps get a new row with Status = new. Answers that
  aren't real camps (staff, volunteer, none, their own name …) make the card a Rogue
  (Camp: why = Ethos).
- Intake log: responses that were ignored or replaced, so they are not offered again.
"""
import datetime
import re

from . import schema, suggest
from .store import consent_ok, norm

PERSON_LABEL = {"photo_file_id": "Reference photo", "photo_consent": "Photo consent"}


def _norm_header(h):
    return re.sub(r"[#\s]+", " ", str(h).lower()).strip()


def map_columns(header):
    """{field key: response column header} using schema.FORM_MAP, plus unmapped columns."""
    used, mapping = set(), {}
    for key, phrases in schema.FORM_MAP:
        for h in header:
            if h in used or not h:
                continue
            if any(p in _norm_header(h) for p in phrases):
                mapping[key] = h
                used.add(h)
                break
    extras = [h for h in header if h and h not in used]
    return mapping, extras


def _drive_id(value):
    m = re.search(r"(?:id=|/d/)([A-Za-z0-9_-]{20,})", value or "")
    return m.group(1) if m else (value or "").strip()


def response_key(timestamp, name):
    """Responses are identified by their timestamp (unique per submission), falling back to
    the name only when the form has no timestamp. Renaming a card later doesn't re-import it."""
    ts = str(timestamp or "").strip()
    return f"ts:{ts}" if ts else f"name:{norm(name)}"


def _read(row, mapping, extras):
    get = lambda k: str(row.get(mapping[k], "") if k in mapping else "").strip()
    name = get("name") or get("full_name")
    form = {"name": name, "class_requested": suggest.klass(get("class_requested")), "camp_raw": get("camp_raw"),
            "known_for_1": get("known_for_1"), "known_for_2": get("known_for_2"), "known_for_3": get("known_for_3"),
            "form_extras": "; ".join(f"{h}: {str(row.get(h, '')).strip()}" for h in extras if str(row.get(h, "")).strip()),
            "flavor": get("flavor")}
    if get("class_requested") and not form["class_requested"]:
        form["form_extras"] = f"Class answer: {get('class_requested')}; " + form["form_extras"]
    person = {"full_name": get("full_name"), "email": get("email"), "phone": get("phone"),
              "photo_file_id": _drive_id(get("photo_file_id")), "photo_consent": get("photo_consent"),
              "form_timestamp": get("form_timestamp")}
    return form, person


def _identities(form, person):
    ids = []
    if person.get("email"):
        ids.append(("email", person["email"].lower(), "same email"))
    if norm(person.get("full_name")):
        ids.append(("full", norm(person["full_name"]), "same full name"))
    if norm(form.get("name")):
        ids.append(("name", norm(form["name"]), "same card name"))
    return ids


def _diff(card, old_person, form, person, with_name):
    out = []
    for f in (["name"] if with_name else []) + schema.FORM_CARD_FIELDS:
        old, new = str(card.get(f, "")).strip(), str(form.get(f, "")).strip()
        if old != new:
            out.append({"field": f, "label": schema.CARD_HEADER[f], "old": old, "new": new})
    for f, label in PERSON_LABEL.items():
        old, new = str(old_person.get(f, "")).strip(), str(person.get(f, "")).strip()
        if old != new and new:
            shown = (lambda v: ("on file" if v else "none")) if f == "photo_file_id" else (lambda v: v or "blank")
            out.append({"field": f, "label": label, "old": shown(old), "new": "new photo" if f == "photo_file_id" else shown(new)})
    if any(str(person.get(f, "")).strip() and str(person.get(f, "")).strip() != str(old_person.get(f, "")).strip()
           for f in ("email", "phone", "full_name")):
        out.append({"field": "_contact", "label": "Contact details", "old": "", "new": "updated (People tab)"})
    return out


def classify(wb, rows, header):
    """Flag every response. Nothing is written."""
    mapping, extras = map_columns(header)
    people = wb.people()
    by_ts = {p["form_timestamp"]: cid for cid, p in people.items() if p.get("form_timestamp")}
    logged = {(r["form_timestamp"] if r["form_timestamp"].startswith("name:") else "ts:" + r["form_timestamp"]): r
              for r in wb.intake_log()}
    known = {}      # identity → card id, for people who already have a card
    for c in wb.cards():
        if c.get("status") == "withdrawn" or str(c.get("edition", "")).startswith("Ultra"):
            continue
        for kind, value, why in _identities(c, people.get(c["card_id"], {})):
            known.setdefault((kind, value), (c["card_id"], why))
    batch = {}      # identity → index in `entries`, for new people in this import
    entries = []
    for i, r in enumerate(rows):
        form, person = _read(r, mapping, extras)
        if not form["name"]:
            continue
        ts = person["form_timestamp"]
        e = {"key": response_key(ts, form["name"]), "row": i + 2, "name": form["name"], "timestamp": ts,
             "form": form, "person": person, "match": None, "match_why": "", "diff": [], "note": "",
             "proposal": None, "flag": "new", "action": "add", "actions": ["add", "ignore", "skip"]}
        entries.append(e)
        cid = by_ts.get(ts) if ts else None
        if not cid and not ts:      # a form without timestamps: the card name is all there is
            cid = known.get(("name", norm(form["name"])), (None,))[0]
        if cid and wb.get(cid):
            card = wb.get(cid)
            e.update(match=cid, diff=_diff(card, people.get(cid, {}), form, person, with_name=False))
            if e["diff"] and wb.locked(card):
                e.update(flag="changed", action="skip", actions=["skip"], note=f"{cid} is locked, so it stays as it is")
            elif e["diff"]:
                e.update(flag="changed", action="update", actions=["update", "skip"])
            else:
                e.update(flag="imported", action="skip", actions=["skip"])
            continue
        if e["key"] in logged:
            e.update(flag="imported", action="skip", actions=["skip"],
                     note=f"decided earlier: {logged[e['key']].get('decision', '')}", match=logged[e["key"]].get("card_id") or None)
            continue
        ids = _identities(form, person)
        hit = next((known[(k, v)] for k, v, _ in ids if (k, v) in known), None)
        if hit and wb.get(hit[0]):
            card = wb.get(hit[0])
            e.update(flag="duplicate", match=hit[0], match_why=hit[1],
                     diff=_diff(card, people.get(hit[0], {}), form, person, with_name=True))
            if wb.locked(card):
                e.update(action="ignore", actions=["ignore", "add", "skip"], note=f"{hit[0]} is locked, so it can't be updated")
            else:
                e.update(action="update", actions=["update", "add", "ignore", "skip"])
            continue
        earlier = next((batch[(k, v)] for k, v, _ in ids if (k, v) in batch), None)
        if earlier is not None:
            old = entries[earlier]
            old.update(flag="duplicate", action="ignore", actions=["ignore", "add", "skip"], proposal=None,
                       match_why="same person, older answers",
                       note=f"replaced by their newer submission ({ts or 'row ' + str(e['row'])})")
            e["note"] = f"replaces their earlier submission ({old['timestamp'] or 'row ' + str(old['row'])})"
        for k, v, _ in ids:
            batch[(k, v)] = len(entries) - 1
        e["proposal"] = {"class": form["class_requested"], "tags": suggest.tags(form),
                         "camp": suggest.camp(wb, form["camp_raw"], form["name"])}
    return {"mapping": mapping, "extras": extras, "entries": entries}


def _apply_camp(wb, card, choice, name, report):
    """Fill the card's camp fields from the chosen camp proposal; create or alias camps as needed."""
    kind, camp_name = choice.get("kind"), str(choice.get("camp", "")).strip()
    if kind == "rogue" or not camp_name:
        card.update(camp="", badge="", camp_src="Ethos", camp_key="")
        report["rogues"].append(f"{card['card_id']} {name} ({card.get('camp_raw') or 'blank'})")
        return
    camp = wb.find_camp(camp_name)
    if kind == "near" and camp:
        wrote = card.get("camp_raw", "").strip()
        aliases = [a.strip() for a in camp.get("aliases", "").split(",") if a.strip()]
        if wrote and norm(wrote) not in {norm(a) for a in aliases + [camp["camp"]]}:
            wb.update_camp(camp["camp"], {"aliases": ", ".join(aliases + [wrote])})
            report["aliases"].append(f"'{wrote}' → {camp['camp']}")
    if not camp:
        badge = choice.get("badge") or suggest.auto_badge(camp_name, [c.get("badge") for c in wb.camps()])
        camp = wb.add_camp({"camp": camp_name, "badge": badge, "status": "new"})
        report["new_camps"].append(camp_name)
    card["camp_key"] = camp["camp"]


def commit(wb, entries, decisions=None):
    """Carry out one decision per entry. decisions: {entry key: {"action": ..., "class": ...,
    "tag1": ..., "tag2": ..., "camp": {...}}}; anything missing falls back to the entry's own
    default action and proposal."""
    decisions = decisions or {}
    today = datetime.date.today().isoformat()
    report = {"added": [], "updated": [], "ignored": [], "skipped": 0, "new_camps": [], "rogues": [],
              "aliases": [], "errors": []}
    for e in entries:
        d = decisions.get(e["key"], {})
        action = d.get("action") or e["action"]
        if action not in e["actions"]:
            report["errors"].append(f"{e['name']}: '{action}' isn't possible here")
            continue
        form, person = e["form"], e["person"]
        if action == "skip":
            report["skipped"] += 1
        elif action == "ignore":
            wb.log_intake({"form_timestamp": e["key"].removeprefix("ts:"), "name": e["name"], "card_id": e["match"] or "",
                           "decision": "ignored" + (f" (duplicate of {e['match']})" if e["match"] else
                                                    " (replaced by a newer response)" if e["flag"] == "duplicate" else ""),
                           "when": today})
            report["ignored"].append(e["name"])
        elif action == "add":
            prop = e["proposal"] or {"class": form["class_requested"], "tags": suggest.tags(form),
                                     "camp": suggest.camp(wb, form["camp_raw"], form["name"])}
            cid = wb.next_card_id()
            card = {"card_id": cid, "status": "submitted", "name": form["name"], "art_status": "none",
                    **{f: form[f] for f in schema.FORM_CARD_FIELDS}}
            cls = d.get("class", prop["class"])
            if cls in schema.CLASSES:
                card.update({"class": cls, "class_src": "Placeholder"})
            picked = [t for t in (d["tag1"], d.get("tag2", "")) if t] if "tag1" in d else [t["tag"] for t in prop["tags"]]
            picked = [t for t in dict.fromkeys(picked) if t in schema.TAGS][:2]
            if picked:
                card.update(tag1=picked[0], tag2=picked[1] if len(picked) > 1 else "", tags_src="Placeholder")
            if form.get("flavor"):
                card.update(flavor=form["flavor"], flavor_src="Form")
            _apply_camp(wb, card, d.get("camp") or prop["camp"], form["name"], report)
            wb.add_card(card)
            wb.add_person(dict(person, card_id=cid))
            report["added"].append(f"{cid} {form['name']}")
        elif action == "update":
            card = wb.get(e["match"])
            if not card or wb.locked(card):
                report["errors"].append(f"{e['name']}: {e['match']} is locked or missing")
                continue
            fields = {x["field"]: x["new"] for x in e["diff"] if x["field"] in schema.CARD_HEADER}
            if "camp_raw" in fields and card.get("camp_src", "") not in schema.OWNED_SOURCES:
                found = wb.find_camp(fields["camp_raw"])
                if found:
                    fields["camp_key"] = found["camp"]
            labels = ", ".join(x["label"] for x in e["diff"] if x["field"] in schema.CARD_HEADER)
            if labels:
                fields["review_note"] = f"Sign-up answers changed {today}: {labels}"
                wb.update(card["card_id"], fields)
            old_ts = wb.people().get(card["card_id"], {}).get("form_timestamp", "")
            wb.update_person(card["card_id"], {k: v for k, v in person.items() if v})
            if old_ts and old_ts != person.get("form_timestamp"):
                wb.log_intake({"form_timestamp": old_ts, "name": e["name"], "card_id": card["card_id"],
                               "decision": "replaced by a newer response", "when": today})
            report["updated"].append(f"{card['card_id']} {card.get('name', '')}")
    return report


def public_entry(e):
    """An entry without contact details, for showing in the Studio."""
    out = {k: v for k, v in e.items() if k != "person"}
    out["has_photo"] = bool(e["person"].get("photo_file_id"))
    out["consent"] = consent_ok(e["person"].get("photo_consent"))
    return out


def run(wb, rows, header, dry_run=False):
    """Command-line intake: add the new responses, report the rest for review in the Studio."""
    res = classify(wb, rows, header)
    entries = res["entries"]
    by_flag = {f: [e for e in entries if e["flag"] == f] for f in ("new", "duplicate", "changed", "imported")}
    decisions = {e["key"]: {"action": "add" if e["flag"] == "new" else "skip"} for e in entries}
    report = {"added": [f"(new) {e['name']}" for e in by_flag["new"]], "new_camps": [], "rogues": []} if dry_run \
        else commit(wb, entries, decisions)
    report.update(mapping=res["mapping"], extras=res["extras"],
                  duplicates=[f"{e['name']}: {e['match_why']}" + (f" as {e['match']}" if e["match"] else "") for e in by_flag["duplicate"]],
                  changed=[f"{e['match']} {e['name']}: " + ", ".join(x["label"] for x in e["diff"]) for e in by_flag["changed"]])
    return report
