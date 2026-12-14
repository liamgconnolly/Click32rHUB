"""72x72 remote-control icons for the 15-key screen, drawn with Pillow (no image files)."""
import io

from PIL import Image, ImageDraw, ImageFont

SIZE = 72
BG = (20, 20, 24)
COLOUR = {"POWER": (230, 30, 30), "HOME": (40, 110, 255), "BACK": (255, 140, 0), "ENTER": (0, 190, 60), "MUTE": (230, 30, 30),
          "VOLUMEUP": (255, 0, 255), "VOLUMEDOWN": (255, 0, 255)}
WHITE = (255, 255, 255)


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
    img.save(buf, "JPEG", quality=90, progressive=False)
    return buf.getvalue()


def app_jpeg(title, png, rotate_180=False):
    """App key: the TV's own app icon on top, its name underneath; name only if there is no icon."""
    img = Image.new("RGB", (SIZE, SIZE), BG)
    d = ImageDraw.Draw(img)
    if png:
        try:
            icon = Image.open(io.BytesIO(png)).convert("RGBA")
            icon.thumbnail((50, 50))
            img.paste(icon, ((SIZE - icon.width) // 2, 3 + (50 - icon.height) // 2), icon)
        except Exception:
            png = None
    text = title if len(title) <= 9 else title[:8] + "."
    if png:
        d.text((36, 63), text, font=_font(12), fill=WHITE, anchor="mm")
    else:
        d.text((36, 36), text, font=_font(13), fill=WHITE, anchor="mm")
    if rotate_180:
        img = img.rotate(180)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90, progressive=False)
    return buf.getvalue()


def blank():
    buf = io.BytesIO()
    Image.new("RGB", (SIZE, SIZE), (0, 0, 0)).save(buf, "JPEG", quality=90)
    return buf.getvalue()
