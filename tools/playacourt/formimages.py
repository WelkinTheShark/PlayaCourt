"""`pc.py form-images`: annotated card pictures for the sign-up form's question headers.

Each image shows a real card with the part a question feeds circled (the rest dimmed) and a
short note beside it, so people see where their answer ends up. 1600 x 900, PNG.
Upload them to the Google Form by hand (question → image).
"""
import html

from . import render

# (file name, form question it goes on, note, highlighted boxes in card layout px (x, y, w, h)).
# Boxes match the positions in card.html. No boxes = the whole card is outlined.
# A 5th item "line" underlines the box instead of ringing it (for thin text lines that sit
# right under other text, where a ring would cross it).
SHOTS = [
    ("name", "Name on your card",
     "Your name or playa name, printed big across the top. Short names read best across a table.",
     [(150, 22, 587, 98)]),
    ("real-name", "Your real name",
     "Never printed. It's how we reach you with questions, and who we hand your finished card to.",
     []),
    ("involvement", "How you're part of unSCruz",
     "Your camp prints under your name. The art you make or the team you're on can shape your tags "
     "and ability.",
     [(168, 86, 564, 32, "line"), (18, 560, 714, 50)]),
    ("camp", "Your theme camp",
     "Prints next to your class, and camp-mates' cards are designed together. No camp? "
     "Your card is a Rogue, which some abilities count on.",
     [(168, 86, 564, 32, "line")]),
    ("class", "Your class",
     "Affects what class you trump, and the thematics on your image and powers.",
     [(4, 4, 148, 118), (28, 612, 694, 68)]),
    ("known-for", "Three things you're known for",
     "These become your tags, like [Food] or [Fire], and inspire what your card does.",
     [(18, 560, 714, 50), (32, 682, 686, 222)]),
    ("flavor", "Flavor text",
     "A short blurb printed on your card. It doesn't affect the game. Leave blank for something random.",
     [(34, 902, 682, 54)]),
    ("photo", "Your photo",
     "Reference for your portrait. Only used if you say it's OK.",
     [(18, 124, 714, 440)]),
]

W, H, SCALE = 1600, 900, 0.8  # card drawn at 600 x 840

STYLE = """
html,body{background:#14110F}
.stage{position:relative;width:%(W)dpx;height:%(H)dpx;overflow:hidden;
  background:radial-gradient(circle at 22%% 50%%,#2A2420,#14110F 70%%)}
.cardbox{position:absolute;left:70px;top:30px;width:750px;height:1050px;transform:scale(%(S)s);transform-origin:0 0}
.cardbox>svg.hl{position:absolute;left:0;top:0;width:750px;height:1050px;overflow:visible}
.panel{position:absolute;left:740px;top:0;width:790px;height:%(H)dpx;display:flex;flex-direction:column;justify-content:center}
.eyebrow{font:600 26px/1 var(--disp);letter-spacing:.22em;text-transform:uppercase;color:#3FD9C8}
.title{margin-top:22px;font:700 74px/1.02 var(--disp);color:#F4ECDD}
.note{margin-top:26px;font:400 36px/1.4 var(--serif);color:#D9CDBA}
""" % {"W": W, "H": H, "S": SCALE}


def _overlay(boxes):
    """Dim the card except the boxes, and outline the boxes in teal."""
    if not boxes:
        return ('<svg class="hl" viewBox="0 0 750 1050"><rect x="-6" y="-6" width="762" height="1062" rx="42" '
                'fill="none" stroke="#3FD9C8" stroke-width="10"/></svg>')
    holes = "".join(f'<rect x="{b[0]}" y="{b[1]}" width="{b[2]}" height="{b[3]}" rx="16" fill="#000"/>' for b in boxes)
    rings = ""
    for x, y, w, h, *kind in boxes:
        if kind == ["line"]:
            # A filled bar, not a <line>: a zero-height shape gets clipped away by the glow filter.
            rings += (f'<rect x="{x}" y="{y + h}" width="{w}" height="7" rx="3.5" fill="#3FD9C8" '
                      f'filter="url(#glow)"/>')
        else:
            rings += (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="16" fill="none" stroke="#3FD9C8" '
                      f'stroke-width="9" filter="url(#glow)"/>')
    return ('<svg class="hl" viewBox="0 0 750 1050"><defs>'
            '<mask id="m"><rect width="750" height="1050" fill="#fff"/>' + holes + '</mask>'
            '<filter id="glow" x="-10%" y="-10%" width="120%" height="120%">'
            '<feGaussianBlur stdDeviation="5" result="b"/><feMerge><feMergeNode in="b"/>'
            '<feMergeNode in="SourceGraphic"/></feMerge></filter></defs>'
            '<rect width="750" height="1050" rx="38" fill="rgba(10,8,6,.62)" mask="url(#m)"/>' + rings + '</svg>')


def page_html(card, settings, art_path, title, note, boxes):
    doc = render.card_html(card, settings, art_path, "display")
    e = html.escape
    doc = doc.replace("</style>", STYLE + "</style>", 1)
    head, _, rest = doc.partition("<body>")
    body, _, tail = rest.rpartition("</body>")
    return (f'{head}<body><div class="stage"><div class="cardbox">{body}{_overlay(boxes)}</div>'
            f'<div class="panel"><div class="eyebrow">Playa Court · Become a card</div>'
            f'<div class="title">{e(title)}</div><div class="note">{e(note)}</div></div></div></body>{tail}')


def build(card, settings, art_path, out_dir, only=None):
    """Write <out_dir>/<name>.png for each shot. Returns the paths."""
    from playwright.sync_api import sync_playwright
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    with sync_playwright() as p:
        br = p.chromium.launch(channel="chrome")
        page = br.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
        for name, title, note, boxes in SHOTS:
            if only and name not in only:
                continue
            render.load_card(page, page_html(card, settings, art_path, title, note, boxes))
            path = out_dir / f"{name}.png"
            page.locator(".stage").screenshot(path=str(path))
            paths.append(path)
        br.close()
    return paths
