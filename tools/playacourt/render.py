"""Render finished card PNGs from card data + art, with headless Chrome (Playwright).

Versions, all at 600 dpi (the 750 x 1050 layout at 2x):
- mpc:     MakePlayingCards print file. 36 px bleed per side at 300 dpi -> exactly 1644 x 2244.
- bleed:   print file. The card plus bleed on every side (default 0.125 in -> 1650 x 2250),
           square corners, band and background colours running past the cut line.
- trim:    print file without bleed. Exactly 2.5 x 3.5 in (1500 x 2100), square corners, opaque.
- display: the card (1500 x 2100) with rounded corners on transparency, for screens.
"""
import base64
import html
import mimetypes
from pathlib import Path

from . import rules

TEMPLATE = (Path(__file__).parent / "card.html").read_text(encoding="utf-8")
DARK = "#1E1A16"


def symbol_svg(kind, fill, stroke=DARK, sw=7, box="0 0 136 112"):
    """Element symbols from the card back: fire △, water ▽, air △ with bar, earth ▽ with bar, spirit ●."""
    up, down = "68,6 130,104 6,104", "6,8 130,8 68,106"
    shape = {
        "fire": f'<polygon points="{up}"/>',
        "air": f'<polygon points="{up}"/><line x1="2" y1="70" x2="134" y2="70"/>',
        "water": f'<polygon points="{down}"/>',
        "earth": f'<polygon points="{down}"/><line x1="2" y1="42" x2="134" y2="42"/>',
        "spirit": '<circle cx="68" cy="56" r="50"/>',
    }[kind]
    return (f'<svg viewBox="{box}" xmlns="http://www.w3.org/2000/svg"><g fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round">{shape}</g></svg>')


# Outlined rarity marks, as printed: Common ○, Uncommon △, Rare ☆.
_R = '<svg viewBox="0 0 24 24"><g fill="none" stroke="#F4ECDD" stroke-width="2.5" stroke-linejoin="round">{}</g></svg>'
RARITY_SVG = {
    "Common": _R.format('<circle cx="12" cy="12.5" r="8"/>'),
    "Uncommon": _R.format('<path d="M12 4L21 20H3z"/>'),
    "Rare": _R.format('<path d="M12 3.2l2.6 5.6 6.1.7-4.5 4.2 1.2 6-5.4-3-5.4 3 1.2-6-4.5-4.2 6.1-.7z"/>'),
}

# Vertical position of the power digit inside each symbol (centroid differs).
GEM_TOP = {"fire": 26, "air": 26, "water": 2, "earth": 2, "spirit": 16}
SET_SYMBOL = ('<svg class="set" viewBox="0 0 24 24"><path d="M2.5 12.5C2.5 7 6.8 3 12 3s9.5 4 9.5 9.5z" fill="#3FD9C8" '
              'stroke="#0E3B37" stroke-width="1.2" stroke-linejoin="round"/><path d="M9.3 12.5h5.4l.8 7.2a1.6 1.6 0 0 1-1.6 '
              '1.8h-3.8a1.6 1.6 0 0 1-1.6-1.8z" fill="#D8FBF5" stroke="#0E3B37" stroke-width="1.2" stroke-linejoin="round"/></svg>')


ULTRA_RARITY = ('<svg viewBox="0 0 24 24"><path d="M12 1.5C13 8 16 11 22.5 12C16 13 13 16 12 22.5C11 16 8 13 1.5 12C8 11 '
                '11 8 12 1.5Z" fill="#D4AF6A" stroke="#1E1A16" stroke-width="1" stroke-linejoin="round"/></svg>')
MPC_BLEED_PX = 36   # MakePlayingCards: 36 px per side at 300 dpi → 822 x 1122, rendered at 2x = 1644 x 2244
DEFAULT_FOCUS = "50% 30%"


def art_style(card):
    """CSS that frames the art: Art crop is the point kept in view, Art zoom scales around it."""
    focus = str(card.get("art_focus") or "").strip() or DEFAULT_FOCUS
    try:
        zoom = max(1.0, min(4.0, float(str(card.get("art_zoom") or 1).strip())))
    except ValueError:
        zoom = 1.0
    return f"object-position:{focus};transform-origin:{focus};transform:scale({zoom:g})"


def _art_src(art):
    """`art` is a local image path (embedded, for print files) or a URL (the Studio preview)."""
    if isinstance(art, str) and art.startswith(("/", "http")):
        return art
    raw = Path(art).read_bytes()
    mime = ("image/jpeg" if raw[:2] == bytes([0xFF, 0xD8]) else "image/webp" if raw[8:12] == b"WEBP"
            else mimetypes.guess_type(str(art))[0] or "image/png")
    return f"data:{mime};base64,{base64.b64encode(raw).decode()}"


def card_body(card, settings, art=None, mode="display"):
    """The card's HTML without the page around it. mode: display | trim | bleed | mpc."""
    e = lambda s: html.escape(str(s or ""))
    cls = card.get("class", "Joker")
    st = rules.CLASS_STYLE.get(cls, rules.CLASS_STYLE["Joker"])
    beats = rules.BEATS.get(cls, "")
    bst = rules.CLASS_STYLE.get(beats, st)
    full, court = rules.is_full(card), rules.court(card)
    power = str(card.get("power", "")).strip()
    corner = rules.COURT_LETTER.get(court, power)      # courts show J / Q / K in the corner
    gem_fill = f"color-mix(in srgb,{st['band']} 80%,#000)"
    rank = f"{court} of {cls}s" if court else cls
    sub = rank.upper() + (f" · {card['camp']}" if card.get("camp") else "")
    typeline = cls + " · " + " ".join(f"[{t}]" for t in rules.tags(card))
    set_code, _, num = card.get("card_id", "").partition("-")
    footer = f"{set_code} · {num}" + ("" if card.get("status") in ("approved", "printed", "example") else " · draft")
    art_html = (f'<img class="art" src="{e(_art_src(art))}" style="{e(art_style(card))}" alt="">' if art
                else '<div class="pending">ART PENDING</div>')
    gem_style = f"top:{GEM_TOP[st['symbol']]}px" + (";text-decoration:underline;text-decoration-thickness:6px;text-underline-offset:4px" if corner in ("6", "9") else "")
    if court:
        tile = f'<div class="pw">{e(power)}</div>' if power else ""
    else:
        tile = f'<div class="badge">{e(card.get("badge"))}</div>' if card.get("camp") and card.get("badge") else ""
    abilities = [(rules.label(card), str(card.get("ability") or "").strip()),
                 (str(card.get("label2") or "").strip(), str(card.get("ability2") or "").strip())]
    abil = "".join('<div class="ab">' + (f'<div class="lb">{e(lb)}</div>' if lb else "") + f'<div class="tx">{e(tx)}</div></div>'
                   for lb, tx in abilities if tx)
    flavor = str(card.get("flavor") or "").strip()
    parts = [
        f'<div class="card{" fa" if full else ""}" style="--band:{st["band"]};--ink:{st["ink"]};--bink:{bst["ink"]}">',
        f'<div class="fullart">{art_html}</div>' if full else "",
        '<div class="band"></div><div class="plate"></div>',
        f'<div class="name" data-fit="w">{e(card.get("name"))}</div><div class="sub" data-fit="w">{e(sub)}</div>',
        tile,
        f'<div class="gemsym">{symbol_svg(st["symbol"], gem_fill)}</div>',
        f'<div class="gem" style="{gem_style}">{e(corner)}</div>',
        "" if full else f'<div class="artwin">{art_html}</div>',
        '<div class="fade"></div>' if full else "",
        f'<div class="typebar"></div><div class="typeline" data-fit="w">{e(typeline)}</div>{SET_SYMBOL}',
        '<div class="rules"></div>',
        f'<div class="beats"><span class="lbl">Beats</span>{symbol_svg(bst["symbol"], bst["band"], sw=9)}'
        f'<span class="cls">{e(beats)}</span></div>',
        f'<div class="abil{"" if flavor else " tall"}" data-fit="h">{abil}</div>',
        f'<div class="flavor" data-fit="w">{e(flavor)}</div>' if flavor else "",
        f'<div class="rarity">{ULTRA_RARITY if full else RARITY_SVG.get(card.get("rarity", ""), "")}</div>',
        f'<div class="footer" data-fit="w">{e(footer)}</div>',
        f'<div class="event" data-fit="w">{e(settings.get("event_line"))}</div>',
        "</div>",
    ]
    body = "".join(parts)
    if mode == "trim":
        body = f'<div class="trim">{body}</div>'
    if mode in ("bleed", "mpc"):
        bleed = MPC_BLEED_PX if mode == "mpc" else float(settings.get("bleed_in") or 0.125) * 300  # 300 px per inch
        body = (f'<div class="sheet" style="--bleed:{bleed:g}px;--band:{st["band"]}">'
                f'<div class="strip"></div>{body}</div>')
    return body


def card_html(card, settings, art=None, mode="display"):
    return TEMPLATE.replace("{{CARD}}", card_body(card, settings, art, mode))


KINDS = {"bleed": ".sheet", "trim": ".card", "display": ".card", "mpc": ".sheet"}
STANDARD_KINDS = ("bleed", "trim", "display")
KIND_LABEL = {"bleed": "print, with bleed", "trim": "print, no bleed", "display": "display",
              "mpc": "MakePlayingCards, 1644 x 2244"}


def shoot(page, cards, settings, out_dir, art_paths, kinds=STANDARD_KINDS):
    """Screenshot each card and kind on an open Playwright page. Returns {card_id: {kind: path}}."""
    out = {}
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for c in cards:
        out[c["card_id"]] = {}
        for kind in kinds:
            page.set_content(card_html(c, settings, art_paths.get(c["card_id"]), kind), wait_until="networkidle")
            page.evaluate("whenReady()")      # fonts and art loaded, text fitted
            path = out_dir / f"{c['card_id']}-{kind}.png"
            page.locator(KINDS[kind]).screenshot(path=str(path), omit_background=(kind == "display"))
            out[c["card_id"]][kind] = path
    return out


def _open(p):
    br = p.chromium.launch(channel="chrome")
    return br, br.new_page(viewport={"width": 900, "height": 1200}, device_scale_factor=2)


def render(cards, settings, out_dir, art_paths, kinds=STANDARD_KINDS):
    """Write <out_dir>/<id>-<kind>.png for each card and kind.
    art_paths: {card_id: local image path or None}. Returns {card_id: {kind: path}}."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        br, page = _open(p)
        try:
            return shoot(page, cards, settings, out_dir, art_paths, kinds)
        finally:
            br.close()


class Renderer:
    """Keeps one headless Chrome open on its own thread (Playwright's sync API must stay on
    the thread that started it), so the Studio renders a card in about a second."""

    def __init__(self):
        import queue
        import threading
        self.jobs = queue.Queue()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="card-renderer")
        self.thread.start()

    def _loop(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            br = page = None
            while True:
                fn, fut = self.jobs.get()
                try:
                    if page is None or not br.is_connected():
                        br, page = _open(p)
                    fut.set_result(fn(page))
                except Exception as ex:  # report to the caller; reopen Chrome next time
                    page = None
                    fut.set_exception(ex)

    def render(self, cards, settings, out_dir, art_paths, kinds=STANDARD_KINDS):
        from concurrent.futures import Future
        fut = Future()
        self.jobs.put((lambda page: shoot(page, cards, settings, out_dir, art_paths, kinds), fut))
        return fut.result(timeout=600)
