"""72x72 remote-control icons for the 15-key screen, drawn with Pillow (no image files)."""
import io

from PIL import Image, ImageDraw, ImageFont

SIZE = 72
BG = (0, 0, 0)
WHITE = (255, 255, 255)
SILVER = (176, 178, 184)
GREY = (120, 122, 128)
CREAM = (236, 228, 205)  # the one accent key, like the light rocker on old remotes
SPECTRUM = [(230, 60, 60), (240, 150, 40), (240, 220, 60), (60, 190, 90), (50, 140, 230), (150, 80, 210)]

# (main word, small line under it); the label states the key's function (Liam's standing rule)
LABEL = {"POWER": ("POWER", "ON  OFF"), "UP": ("UP", ""), "DOWN": ("DOWN", ""), "LEFT": ("LEFT", ""),
         "RIGHT": ("RIGHT", ""), "ENTER": ("OK", "SELECT"), "HOME": ("HOME", "LAUNCHER"), "BACK": ("BACK", "RETURN"),
         "MORE": ("MORE", "SETTINGS"), "CLOSE": ("CLOSE", "MAIN"), "INPUT": ("INPUT", "SOURCE"),
         "MENU": ("TV MENU", "QUICK"), "SOUNDOUT": ("AUDIO OUT", ""), "SCREEN": ("SCREEN", "OFF"),
         "DIM": ("HUB DIM", "MED"), "RESET": ("RESET", "HOLD 1 S"),
         "REWIND": ("REWIND", "HOLD"), "FASTFORWARD": ("FAST FWD", "HOLD"), "PLAYPAUSE": ("PLAY", "PAUSE"),
         "CC": ("CAPTIONS", "CC"), "SETTINGS": ("TV", "SETTINGS"), "PICMODE": ("PICTURE", "MODE"),
         "SNDMODE": ("SOUND", "MODE"), "SLEEP": ("SLEEP", "TIMER"), "OLED": ("OLED", "LIGHT"), "VOLUMEUP": ("VOLUME", "UP"),
         "VOLUMEDOWN": ("VOLUME", "DOWN"), "MUTE": ("SOUND", "MUTE")}


KEY_LEVEL = 1.0  # the keys module ignores its backlight command, so key images are dimmed instead
PAGE_BG = (34, 34, 36)  # keys that change on the MORE page
DIAL_ROTATE = 0  # --dial-rotate: clockwise degrees, to match how the dial module is mounted
STANDBY_BG = (52, 66, 82)  # the POWER key while the TV is off: cool blue-grey


def _level(img):
    return img if KEY_LEVEL >= 1 else img.point(lambda v: int(v * KEY_LEVEL))


def _font(size, bold=False):
    for f in (("arialbd.ttf", "LiberationSans-Bold.ttf") if bold else ("arial.ttf", "LiberationSans-Regular.ttf")):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)  # Pillow >= 10.1 scales its built-in font


def _tracked(d, y, text, font, fill, track=1):
    """Centred caps with wide letter spacing, as on mid-century panels."""
    widths = [d.textlength(c, font=font) for c in text]
    if sum(widths) + track * (len(text) - 1) > SIZE - 8:
        track = 0  # long words keep their side margins
    x = (SIZE - sum(widths) - track * (len(text) - 1)) / 2
    for c, w in zip(text, widths):
        d.text((x, y), c, font=font, fill=fill, anchor="lm")
        x += w + track


def _glyph(d, name, sub=""):
    """Thin white line icon centred at (36, 50)."""
    w = 3
    chev = {"UP": [(24, 56), (36, 44), (48, 56)], "DOWN": [(24, 44), (36, 56), (48, 44)],
            "LEFT": [(42, 38), (30, 50), (42, 62)], "RIGHT": [(30, 38), (42, 50), (30, 62)]}
    if name in chev:
        d.line(chev[name], fill=WHITE, width=w, joint="curve")
    elif name == "POWER":
        d.arc([24, 38, 48, 62], -55, 235, fill=WHITE, width=w)
        d.line([(36, 35), (36, 49)], fill=WHITE, width=w)
    elif name == "ENTER":
        d.rounded_rectangle([26, 36, 46, 64], 3, fill=CREAM)
    elif name == "HOME":
        d.line([(24, 50), (36, 39), (48, 50)], fill=WHITE, width=w, joint="curve")
        d.line([(28, 48), (28, 62), (44, 62), (44, 48)], fill=WHITE, width=w, joint="curve")
    elif name == "BACK":
        d.arc([28, 40, 48, 60], 270, 90, fill=WHITE, width=w)
        d.line([(38, 60), (30, 60)], fill=WHITE, width=w)
        d.line([(31, 34), (24, 40), (31, 46)], fill=WHITE, width=w, joint="curve")
        d.line([(25, 40), (38, 40)], fill=WHITE, width=w)
    elif name == "MORE":  # a small spectrum ring: the one colour touch on the keys
        for i, c in enumerate(SPECTRUM):
            d.arc([24, 38, 48, 62], i * 60 - 90 + 4, i * 60 - 30 - 4, fill=c, width=4)
    elif name == "CLOSE":
        d.line([(28, 42), (44, 58)], fill=WHITE, width=w)
        d.line([(44, 42), (28, 58)], fill=WHITE, width=w)
    elif name == "INPUT":
        d.rectangle([22, 40, 50, 60], outline=WHITE, width=2)
        d.line([(36, 32), (36, 52)], fill=WHITE, width=w)
        d.line([(30, 46), (36, 52), (42, 46)], fill=WHITE, width=w, joint="curve")
    elif name == "MENU":
        for y in (42, 50, 58):
            d.line([(25, y), (47, y)], fill=WHITE, width=w)
    elif name == "SCREEN":
        d.rectangle([20, 40, 52, 58], outline=WHITE, width=2)
        d.line([(30, 63), (42, 63)], fill=WHITE, width=2)
    elif name == "DIM":
        d.ellipse([30, 44, 42, 56], outline=WHITE, width=2)
        for x1, y1, x2, y2 in ((36, 36, 36, 40), (36, 60, 36, 64), (22, 50, 26, 50), (46, 50, 50, 50)):
            d.line([(x1, y1), (x2, y2)], fill=WHITE, width=2)
    elif name in ("REWIND", "FASTFORWARD"):
        for x in (22, 36):
            pts = [(x + 14, 40), (x, 50), (x + 14, 60)] if name == "REWIND" else [(x, 40), (x + 14, 50), (x, 60)]
            d.polygon(pts, outline=WHITE, width=2)
    elif name == "PLAYPAUSE":
        d.polygon([(22, 40), (22, 60), (36, 50)], outline=WHITE, width=2)
        d.line([(42, 40), (42, 60)], fill=WHITE, width=w)
        d.line([(50, 40), (50, 60)], fill=WHITE, width=w)
    elif name == "CC":
        d.rounded_rectangle([20, 38, 52, 62], 4, outline=WHITE, width=2)
        d.text((36, 50), "CC", font=_font(13, bold=True), fill=WHITE, anchor="mm")
    elif name == "SETTINGS":
        d.ellipse([28, 42, 44, 58], outline=WHITE, width=2)
        for x1, y1, x2, y2 in ((36, 35, 36, 40), (36, 60, 36, 65), (21, 50, 26, 50), (46, 50, 51, 50),
                               (26, 40, 29, 43), (43, 57, 46, 60), (46, 40, 43, 43), (29, 57, 26, 60)):
            d.line([(x1, y1), (x2, y2)], fill=WHITE, width=3)
    elif name == "PICMODE":
        d.rectangle([20, 40, 52, 60], outline=WHITE, width=2)
        d.line([(24, 56), (32, 47), (38, 53), (42, 49), (48, 56)], fill=WHITE, width=2)
    elif name == "SNDMODE":
        for x, h in ((24, 6), (30, 12), (36, 18), (42, 10), (48, 4)):
            d.line([(x, 50 - h // 2 - 2), (x, 50 + h // 2 + 2)], fill=WHITE, width=3)
    elif name == "SLEEP":
        d.ellipse([24, 38, 48, 62], fill=WHITE)
        d.ellipse([31, 34, 55, 58], fill=BG)
    elif name == "OLED":
        d.rectangle([22, 42, 50, 58], outline=WHITE, width=2)
        for x in (28, 34, 40, 46):
            d.ellipse([x - 1, 49, x + 1, 51], fill=WHITE)
    elif name == "SOUNDOUT":
        d.polygon([(20, 45), (26, 45), (33, 39), (33, 61), (26, 55), (20, 55)], outline=WHITE, width=2)
        d.arc([30, 40, 44, 60], -50, 50, fill=WHITE, width=2)
        d.arc([30, 34, 54, 66], -50, 50, fill=WHITE, width=2)
    elif name == "RESET":
        d.arc([25, 39, 47, 61], 40, 340, fill=WHITE, width=w)
        d.polygon([(47, 37), (48, 48), (38, 44)], fill=WHITE)
    elif name in ("VOLUMEUP", "VOLUMEDOWN", "MUTE"):
        d.polygon([(24, 45), (30, 45), (38, 38), (38, 62), (30, 55), (24, 55)], outline=WHITE, width=2)
        if name == "MUTE":
            d.line([(42, 44), (50, 56)], fill=WHITE, width=2)
            d.line([(50, 44), (42, 56)], fill=WHITE, width=2)
        else:
            d.line([(42, 50), (50, 50)], fill=WHITE, width=2)
            if name == "VOLUMEUP":
                d.line([(46, 46), (46, 54)], fill=WHITE, width=2)


def labelled(name, sub=None, bg=BG):
    """Key face: silver side rails, a thin rule, the function in small tracked caps, and a line icon."""
    img = Image.new("RGB", (SIZE, SIZE), bg)
    d = ImageDraw.Draw(img)
    main, small = LABEL.get(name, (name[:7], ""))
    small = small if sub is None else sub
    d.line([(0, 0), (0, SIZE)], fill=SILVER, width=2)
    d.line([(SIZE - 1, 0), (SIZE - 1, SIZE)], fill=SILVER, width=2)
    d.line([(7, 5), (SIZE - 8, 5)], fill=WHITE, width=1)
    _tracked(d, 14, main, _font(11, bold=True), WHITE, 1)
    if small:
        _tracked(d, 25, small[:10], _font(8), SILVER, 1)
    _glyph(d, name)
    return img


def jpeg(name, rotate_180=False, sub=None, bg=BG):
    """Baseline JPEG bytes (the key screens take baseline only)."""
    img = labelled(name, sub, bg)
    if rotate_180:
        img = img.rotate(180)
    buf = io.BytesIO()
    _level(img).save(buf, "JPEG", quality=90, progressive=False)
    return buf.getvalue()


APP_STYLE = "full"  # --app-style: "panel" matches the other keys, "full" is the logo filling the key


def app_jpeg(title, png, rotate_180=False):
    """App key from the TV's own logo; the name alone if there is no logo."""
    try:
        icon = Image.open(io.BytesIO(png)).convert("RGBA")
    except Exception:  # no icon or not an image
        icon = None
    if APP_STYLE == "panel":  # like the other keys: rails, rule, name in tracked caps, logo as the glyph
        img = labelled("", "")
        d = ImageDraw.Draw(img)
        name = title.upper()[:10]
        _tracked(d, 14, name, _font(11 if len(name) <= 8 else 9, bold=True), WHITE, 1)
        if icon:
            icon = icon.resize((38, 38), Image.LANCZOS)
            mask = Image.new("L", icon.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, 37, 37], 7, fill=255)
            img.paste(icon, (17, 28), Image.composite(icon.getchannel("A"), mask, mask))
    else:
        img = Image.new("RGB", (SIZE, SIZE), BG)
        d = ImageDraw.Draw(img)
        if icon:
            icon = icon.resize((SIZE - 4, SIZE - 4), Image.LANCZOS)
            img.paste(icon, (2, 2), icon)
        else:
            d.text((36, 36), title[:9], font=_font(13), fill=WHITE, anchor="mm")
        d.rectangle([0, 0, SIZE - 1, SIZE - 1], outline=SILVER, width=2)
    if rotate_180:
        img = img.rotate(180)
    buf = io.BytesIO()
    _level(img).save(buf, "JPEG", quality=90, progressive=False)
    return buf.getvalue()


def dial_jpeg(volume, muted, colour, play_state=None, app_png=None):
    """240x240 round dial screen: volume as an arc (270 degrees) and a number, mute, play state, app icon."""
    img = Image.new("RGB", (240, 240), (0, 0, 0))
    d = ImageDraw.Draw(img)
    box = [14, 14, 226, 226]
    d.arc(box, 135, 405, fill=(45, 45, 50), width=14)
    if volume is not None:
        d.arc(box, 135, 135 + 270 * max(0, min(100, volume)) / 100, fill=(90, 90, 90) if muted else colour, width=14)
    text = "--" if volume is None else str(volume)
    d.text((120, 122), text, font=_font(72), fill=(120, 120, 120) if muted else WHITE, anchor="mm")
    d.text((120, 178), "MUTE" if muted else "VOLUME", font=_font(18),
           fill=(230, 30, 30) if muted else (160, 160, 160), anchor="mm")
    if play_state in ("playing", "paused"):  # apps expose no position to us, only play state
        if play_state == "paused":
            d.rectangle([104, 200, 113, 222], fill=WHITE)
            d.rectangle([127, 200, 136, 222], fill=WHITE)
        else:
            d.polygon([(108, 200), (108, 222), (134, 211)], fill=WHITE)
    if app_png:
        try:
            icon = Image.open(io.BytesIO(app_png)).convert("RGBA")
            icon.thumbnail((44, 44))
            img.paste(icon, ((240 - icon.width) // 2, 34 + (44 - icon.height) // 2), icon)
        except Exception:
            pass
    if DIAL_ROTATE:
        img = img.rotate(-DIAL_ROTATE)  # PIL turns anticlockwise
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85, progressive=False)
    return buf.getvalue()


def dial_off():
    """Dial screen while the TV is off: black."""
    buf = io.BytesIO()
    Image.new("RGB", (240, 240), (0, 0, 0)).save(buf, "JPEG", quality=85, progressive=False)
    return buf.getvalue()


def blank():
    buf = io.BytesIO()
    Image.new("RGB", (SIZE, SIZE), (0, 0, 0)).save(buf, "JPEG", quality=90)
    return buf.getvalue()
