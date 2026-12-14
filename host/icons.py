"""72x72 remote-control icons for the 15-key screen, drawn with Pillow (no image files)."""
import io

from PIL import Image, ImageDraw, ImageFont

SIZE = 72
BG = (20, 20, 24)
COLOUR = {"POWER": (230, 30, 30), "HOME": (40, 110, 255), "BACK": (255, 140, 0), "ENTER": (0, 190, 60), "MUTE": (230, 30, 30),
          "VOLUMEUP": (255, 0, 255), "VOLUMEDOWN": (255, 0, 255)}
WHITE = (255, 255, 255)
ESPRESSO, BRASS = (43, 29, 22), (181, 148, 86)  # app keys, after mid-century TV cabinets


KEY_LEVEL = 1.0  # the keys module ignores its backlight command, so key images are dimmed instead


def _level(img):
    return img if KEY_LEVEL >= 1 else img.point(lambda v: int(v * KEY_LEVEL))


def _font(size):
    return ImageFont.load_default(size=size)  # Pillow >= 10.1 scales its built-in font


def _speaker(d, colour):
    d.rectangle([10, 28, 20, 44], fill=colour)
    d.polygon([(20, 28), (34, 16), (34, 56), (20, 44)], fill=colour)


def draw(name):
    """Icon for a key action, as an RGB image. Unknown names get their text."""
    img = Image.new("RGB", (SIZE, SIZE), BG)
    d = ImageDraw.Draw(img)
    c = COLOUR.get(name, WHITE)
    arrows = {"UP": [(36, 14), (58, 50), (14, 50)], "DOWN": [(36, 58), (58, 22), (14, 22)],
              "LEFT": [(14, 36), (50, 14), (50, 58)], "RIGHT": [(58, 36), (22, 14), (22, 58)]}
    if name in arrows:
        d.polygon(arrows[name], fill=c)
    elif name == "POWER":
        d.arc([12, 14, 60, 62], -60, 240, fill=c, width=7)
        d.line([(36, 8), (36, 38)], fill=c, width=7)
    elif name == "ENTER":
        d.ellipse([8, 8, 64, 64], fill=c)
        d.text((36, 36), "OK", font=_font(24), fill=WHITE, anchor="mm")
    elif name == "HOME":
        d.polygon([(36, 10), (64, 36), (8, 36)], fill=c)
        d.rectangle([16, 36, 56, 62], fill=c)
        d.rectangle([30, 44, 42, 62], fill=BG)
    elif name == "BACK":
        d.arc([18, 16, 62, 58], 270, 90, fill=c, width=7)
        d.line([(40, 58), (24, 58)], fill=c, width=7)
        d.polygon([(10, 22), (30, 8), (30, 36)], fill=c)  # arrow head at the arc's top end
        d.line([(30, 22), (40, 22)], fill=c, width=7)
    elif name in ("VOLUMEUP", "VOLUMEDOWN", "MUTE"):
        _speaker(d, WHITE)
        if name == "MUTE":
            d.line([(42, 26), (62, 46)], fill=c, width=6)
            d.line([(62, 26), (42, 46)], fill=c, width=6)
        else:
            d.line([(42, 36), (62, 36)], fill=c, width=6)
            if name == "VOLUMEUP":
                d.line([(52, 26), (52, 46)], fill=c, width=6)
    else:
        d.text((36, 36), name[:5], font=_font(16), fill=c, anchor="mm")
    return img


LABEL = {"VOLUMEUP": "VOL +", "VOLUMEDOWN": "VOL -", "ENTER": "OK"}


def labelled(name):
    """Icon shrunk to the top, the key's function as text underneath (Liam: test builds show text)."""
    img = Image.new("RGB", (SIZE, SIZE), BG)
    img.paste(draw(name).resize((54, 54)), (9, 0))
    ImageDraw.Draw(img).text((36, 63), LABEL.get(name, name), font=_font(13), fill=WHITE, anchor="mm")
    return img


def jpeg(name, rotate_180=False):
    """Baseline JPEG bytes (the key screens take baseline only)."""
    img = labelled(name)
    if rotate_180:
        img = img.rotate(180)
    buf = io.BytesIO()
    _level(img).save(buf, "JPEG", quality=90, progressive=False)
    return buf.getvalue()


def app_jpeg(title, png, rotate_180=False):
    """App key: the TV's own logo filling the key inside a thin brass frame; the name only if there is no logo."""
    img = Image.new("RGB", (SIZE, SIZE), ESPRESSO)
    d = ImageDraw.Draw(img)
    try:
        icon = Image.open(io.BytesIO(png)).convert("RGBA").resize((SIZE - 4, SIZE - 4), Image.LANCZOS)
        img.paste(icon, (2, 2), icon)
    except Exception:  # no icon or not an image
        text = title if len(title) <= 9 else title[:8] + "."
        d.text((36, 36), text, font=_font(13), fill=WHITE, anchor="mm")
    d.rectangle([0, 0, SIZE - 1, SIZE - 1], outline=BRASS, width=2)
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
    img = img.rotate(-90)  # the dial's panel is mounted a quarter turn anticlockwise
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85, progressive=False)
    return buf.getvalue()


def blank():
    buf = io.BytesIO()
    Image.new("RGB", (SIZE, SIZE), (0, 0, 0)).save(buf, "JPEG", quality=90)
    return buf.getvalue()
