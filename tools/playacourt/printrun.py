"""The print run: an ordered list of cards and quantities, exported as a ready-to-upload
order folder for MakePlayingCards (MPC).

MPC's poker-size card (63 x 88 mm, "custom blank card") takes one image per card face:
822 x 1122 px at 300 dpi, which is the 2.5 x 3.5 in card plus 36 px (1/8 in) of bleed on every
side, with important content a further 36 px inside the cut. These files are that template
at 600 dpi: exactly 1644 x 2244, opaque RGB PNG.

The fronts are numbered 001, 002, … in run order with quantities expanded, so uploading the
whole `fronts` folder fills MPC's card slots in deck order.
"""
import datetime
import json
import re
import shutil
import tempfile
from pathlib import Path

from . import art, rules, schema
from .store import PRIVATE, REPO

MPC_URL = "https://www.makeplayingcards.com/design/custom-blank-card.html"
MPC_TIERS = [18, 36, 55, 72, 90, 108, 126, 144, 162, 180, 198, 216, 234, 396, 504, 612]
SIZE = (1644, 2244)          # MPC template at 600 dpi
MPC_MIN = (822, 1122)        # MPC's stated minimum (300 dpi)
OUT = PRIVATE / "out" / "print"
BACK_CUSTOM = PRIVATE / "print" / "card-back.png"      # set from the Studio's Print view
BACK_DEFAULT = REPO / "art" / "card-back.jpg"


def parse_run(text):
    """Settings → Print run is JSON: [{"id": "PC1-007", "qty": 2}, …]. Anything unreadable is an empty run."""
    try:
        run = json.loads(text or "[]")
    except (TypeError, ValueError):
        return []
    out = []
    for r in run if isinstance(run, list) else []:
        if isinstance(r, dict) and r.get("id"):
            try:
                qty = max(1, min(99, int(r.get("qty", 1))))
            except (TypeError, ValueError):
                qty = 1
            out.append({"id": str(r["id"]).upper(), "qty": qty})
    return out


def dump_run(run):
    return json.dumps(parse_run(json.dumps(run)), separators=(",", ":"))


def slots(run):
    """Card IDs in deck order, one per printed card."""
    return [r["id"] for r in run for _ in range(r["qty"])]


def tier_for(count):
    return next((t for t in MPC_TIERS if t >= count), None)


def back_path():
    return BACK_CUSTOM if BACK_CUSTOM.exists() else BACK_DEFAULT


def back_info():
    from PIL import Image
    p = back_path()
    if not p.exists():
        return {"path": "", "size": None, "custom": False}
    with Image.open(p) as im:
        return {"path": str(p), "size": list(im.size), "custom": p == BACK_CUSTOM}


def preflight(wb, run):
    """Everything that would make a bad order, found before any file is written.
    Returns {"errors": [{"id", "msg", "fix"}], "warnings": [...], "count", "tier", "unused"}."""
    errors, warnings = [], []
    err = lambda cid, msg, fix="": errors.append({"id": cid, "msg": msg, "fix": fix})
    count = len(slots(run))
    if not run:
        err("", "The print run is empty. Add cards first.")
    seen = set()
    for r in run:
        cid = r["id"]
        if cid in seen:
            warnings.append({"id": cid, "msg": f"{cid} is in the run more than once (use its quantity instead?)"})
        seen.add(cid)
        c = wb.get(cid)
        if not c:
            err(cid, f"{cid} is not in the sheet.", "remove")
            continue
        label = f"{cid} {c.get('name', '')}".strip()
        if c.get("status") == "withdrawn":
            err(cid, f"{label} is withdrawn.", "remove")
            continue
        if not c.get("art_file_id"):
            err(cid, f"{label} has no art: it would print 'ART PENDING'.", "art")
        errs, warns = rules.check(c)
        for e in errs:
            err(cid, f"{label}: {e}", "edit")
        for w in warns:
            warnings.append({"id": cid, "msg": f"{label}: {w}"})
        if c.get("status") not in schema.PUBLISHED_STATUSES:
            err(cid, f"{label} is '{c.get('status') or 'no status'}', not approved: its footer would print 'draft'.", "approve")
    tier = tier_for(count)
    if count > MPC_TIERS[-1]:
        err("", f"{count} cards is more than MPC's largest deck ({MPC_TIERS[-1]}). Split the run.")
    back = back_info()
    if not back["size"]:
        err("", "There is no card back image. Set one in the Print view.", "back")
    else:
        w, h = back["size"]
        if w < MPC_MIN[0] or h < MPC_MIN[1]:
            err("", f"The card back is {w} × {h} px, below MPC's minimum of {MPC_MIN[0]} × {MPC_MIN[1]}. "
                    f"It would print blurry. Set a back of {SIZE[0]} × {SIZE[1]} or larger.", "back")
        elif w < SIZE[0] or h < SIZE[1]:
            warnings.append({"id": "", "msg": f"The card back is {w} × {h} px. It meets MPC's minimum but is below the "
                                              f"{SIZE[0]} × {SIZE[1]} the fronts use, so it will be a little softer."})
        if abs(w / h - SIZE[0] / SIZE[1]) > 0.02:
            warnings.append({"id": "", "msg": "The card back isn't the card's shape, so its edges will be cropped to fit."})
    return {"errors": errors, "warnings": warnings, "count": count, "tier": tier,
            "unused": (tier - count) if tier else 0, "back": back}


def _cover(im, size):
    """Resize and centre-crop to fill `size` exactly."""
    from PIL import Image
    scale = max(size[0] / im.width, size[1] / im.height)
    im = im.resize((max(size[0], round(im.width * scale)), max(size[1], round(im.height * scale))), Image.LANCZOS)
    left, top = (im.width - size[0]) // 2, (im.height - size[1]) // 2
    return im.crop((left, top, left + size[0], top + size[1]))


def _flat_rgb(path):
    """Open an image as opaque RGB (transparency flattened onto the card's dark base)."""
    from PIL import Image
    im = Image.open(path)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        base = Image.new("RGB", im.size, (35, 31, 27))
        base.paste(im, mask=im.split()[-1])
        return base
    return im.convert("RGB")


def _proof(pages_dir, files, back, path, title):
    """A letter-size contact sheet (9 per page) with each front's slot number, then the back."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        font, small = ImageFont.truetype("arial.ttf", 26), ImageFont.truetype("arial.ttf", 20)
    except OSError:
        font = small = ImageFont.load_default()
    W, H, tw, th = 1275, 1650, 366, 500
    pages = []
    items = [(f.name[:3], f.stem[4:].replace("_", " "), f) for f in files] + [("back", "same on every card", back)]
    for start in range(0, len(items), 9):
        page = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(page)
        d.text((60, 36), f"{title}   page {start // 9 + 1}", fill="black", font=small)
        for n, (slot, label, f) in enumerate(items[start:start + 9]):
            x, y = 60 + (n % 3) * (tw + 30), 90 + (n // 3) * (th + 20)
            with Image.open(f) as im:
                page.paste(im.convert("RGB").resize((tw, th - 34), Image.LANCZOS), (x, y + 34))
            d.text((x, y), f"{slot}  {label}"[:34], fill="black", font=font)
        pages.append(page)
    pages[0].save(path, save_all=True, append_images=pages[1:], resolution=150)


HOW_TO = """PLAYA COURT · MakePlayingCards order · {date}{proof}

{count} card fronts, numbered in deck order. Deck size to choose: {tier} cards{unused}.

WHAT IS IN THIS FOLDER
  fronts\\   {count} PNG files, 001_… to {last:03d}_…  One file per printed card.
  back\\     card-back.png, used for every card.
  proof.pdf  Every front with its slot number. Check it before you order.

EVERY IMAGE IS ALREADY THE RIGHT SIZE
  {w} x {h} px = MPC's 63 x 88 mm poker template (822 x 1122) at double resolution,
  with the 1/8 in bleed included. Do not resize, crop or add borders.

HOW TO ORDER (the site's wording may differ slightly)
  1. Open {url}
  2. Pick the number of cards: {tier}. Pick card stock and finish.
  3. Start the design. For the FRONTS choose different images for each card.
  4. Upload every file in the fronts folder at once (Ctrl+A in the file picker).
  5. Place them in filename order. If the site offers to fill the slots automatically
     from the uploaded images, use it: the numbers put them in deck order.
     Check slot 1 is {first} and slot {count} is {lastname}.
  6. For the BACKS choose the same image for all cards and upload back\\card-back.png.
  7. Skip "add text". In the preview, compare a few cards with proof.pdf.
     If the site warns about low resolution or shows white edges, stop: do not order.
  8. Tick the approval boxes and add to cart.
{unused_note}
CARDS IN THIS RUN
{listing}
"""


def export(wb, run, renderer=None, out_root=OUT, proof=False):
    """Write the order folder and a zip of it. Call preflight first; `proof=True` writes a
    folder marked PROOF for checking only (used when preflight has errors)."""
    from PIL import Image
    from . import render
    ids = slots(run)
    if not ids:
        raise SystemExit("The print run is empty.")
    cards = {cid: wb.get(cid) for cid in dict.fromkeys(ids)}
    missing = [cid for cid, c in cards.items() if not c]
    if missing:
        raise SystemExit("Not in the sheet: " + ", ".join(missing))
    date = datetime.date.today().isoformat()
    out = Path(out_root) / f"{date}-mpc{'-PROOF' if proof else ''}"
    n = 2
    while out.exists():
        out = Path(out_root) / f"{date}-mpc{'-PROOF' if proof else ''}-{n}"
        n += 1
    fronts, back_dir = out / "fronts", out / "back"
    fronts.mkdir(parents=True)
    back_dir.mkdir()
    with tempfile.TemporaryDirectory() as tmp:
        arts = {cid: art.download_art(c, Path(tmp), wb) for cid, c in cards.items()}
        shots = (renderer.render if renderer else render.render)(list(cards.values()), wb.settings(), Path(tmp), arts, ("mpc",))
        flat = {}
        for cid in cards:
            im = _flat_rgb(shots[cid]["mpc"])
            if im.size != SIZE:
                raise SystemExit(f"{cid} rendered at {im.size[0]} × {im.size[1]}, expected {SIZE[0]} × {SIZE[1]}. Nothing was exported.")
            flat[cid] = im
        files = []
        for i, cid in enumerate(ids, 1):
            name = re.sub(r"[^A-Za-z0-9]+", "-", cards[cid].get("name", "")).strip("-")
            f = fronts / f"{i:03d}_{cid}_{name}.png"
            flat[cid].save(f, dpi=(600, 600))
            files.append(f)
    back_file = back_dir / "card-back.png"
    if back_path().exists():
        _cover(_flat_rgb(back_path()), SIZE).save(back_file, dpi=(600, 600))
    else:
        Image.new("RGB", SIZE, (35, 31, 27)).save(back_file, dpi=(600, 600))
    tier = tier_for(len(ids))
    unused = (tier - len(ids)) if tier else 0
    _proof(out, files, back_file, out / "proof.pdf", f"Playa Court print run {date}{'  PROOF ONLY' if proof else ''}")
    listing = "\n".join(f"  {f.name[:3]}  {f.stem[4:].replace('_', '  ')}" for f in files)
    (out / "HOW-TO-ORDER.txt").write_text(HOW_TO.format(
        date=date, proof="\n*** PROOF ONLY: preflight found problems. Do not order from this folder. ***" if proof else "",
        count=len(ids), tier=tier or "more than MPC's largest deck", last=len(ids), w=SIZE[0], h=SIZE[1], url=MPC_URL,
        unused=f" ({unused} slot{'s' if unused != 1 else ''} left over)" if unused else "",
        unused_note=(f"\nSPARE SLOTS\n  The {tier}-card deck has {unused} more slot{'s' if unused != 1 else ''} than this run. "
                     "Leave them blank, or go back to the Studio and raise some quantities.\n") if unused else "",
        first=files[0].stem[4:].replace("_", " "), lastname=files[-1].stem[4:].replace("_", " "), listing=listing),
        encoding="utf-8")
    zip_path = shutil.make_archive(str(out), "zip", out)
    return {"folder": str(out), "zip": zip_path, "count": len(ids), "tier": tier, "unused": unused,
            "files": [f.name for f in files], "proof": proof}
