"""Fictional demo photos drawn with Pillow. Nothing here is a real person, address or parcel."""

from io import BytesIO

from PIL import Image, ImageDraw, ImageFont


def _jpeg(image):
    out = BytesIO()
    image.save(out, "JPEG", quality=88)
    return out.getvalue()


def _canvas(size, background, lines, *, ink=(20, 20, 20), start=(24, 24), step=34, big=26):
    image = Image.new("RGB", size, background)
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(lines):
        font = ImageFont.load_default(size=big if index == 0 else big - 6)
        draw.text((start[0], start[1] + index * step), line, fill=ink, font=font)
    return image, draw


def parcel_label_photo():
    """A customer's photo of the delivery notice: it shows a different address."""
    image, draw = _canvas(
        (900, 600),
        (236, 232, 220),
        [
            "DELIVERY NOTICE - Maison Paris (demo)",
            "Parcel for: Yanis (fictional)",
            "9 rue des Lilas, Saint-Denis",
            "Left with: nobody",
            "My parcel never arrived.",
        ],
    )
    draw.rectangle((20, 20, 880, 580), outline=(120, 110, 90), width=4)
    return _jpeg(image)


def doorstep_proof_photo():
    """The carrier's proof-of-delivery photo: a door with another house number."""
    image, draw = _canvas(
        (900, 600),
        (190, 205, 215),
        [
            "PROOF OF DELIVERY - demo carrier",
            "17 rue des Bleuets, Saint-Denis",
            "Delivered 2026-04-04, reception desk",
        ],
        ink=(10, 30, 60),
    )
    draw.rectangle((330, 250, 570, 580), fill=(92, 64, 40), outline=(30, 20, 10), width=6)
    draw.ellipse((530, 420, 548, 438), fill=(220, 200, 80))
    draw.rectangle((410, 180, 490, 235), fill=(245, 245, 245), outline=(10, 30, 60), width=3)
    draw.text((428, 192), "17", fill=(10, 30, 60), font=ImageFont.load_default(size=30))
    return _jpeg(image)


def signature_image():
    image, draw = _canvas((600, 220), (250, 250, 250), ["Signature"], big=22)
    draw.line(
        [(40, 150), (120, 100), (170, 160), (230, 90), (300, 150), (420, 120)],
        fill=(10, 10, 80),
        width=4,
    )
    draw.text(
        (40, 175), "M. Renard (fictional)", fill=(60, 60, 60), font=ImageFont.load_default(size=18)
    )
    return _jpeg(image)


def torn_tote_photo():
    """A customer's photo of a torn canvas tote."""
    image, draw = _canvas(
        (900, 600),
        (210, 190, 150),
        ["Canvas tote - torn seam (demo photo)"],
        ink=(40, 30, 10),
    )
    draw.rectangle((220, 150, 680, 540), fill=(226, 208, 168), outline=(120, 90, 40), width=6)
    draw.polygon([(430, 150), (470, 150), (455, 260), (500, 340), (440, 330)], fill=(60, 40, 20))
    return _jpeg(image)
