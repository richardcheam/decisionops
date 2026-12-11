"""Accept untrusted images from customers and carriers, and keep only a clean re-encoded copy.

Decisions (M16-1):
- The file type comes from the first bytes, never from the name or the content type.
- JPEG, PNG and WebP are accepted. HEIC/HEIF (iPhone default) is refused with a message asking the
  customer to share it as JPEG, because no safe HEIC decoder ships in the image.
- The image is decoded, scaled down, and written again as a baseline JPEG. Nothing from the
  original container survives: EXIF, GPS, XMP, ICC and any bytes after the image end are gone.
- A file with bytes after its end marker is refused rather than silently trimmed.
"""

from hashlib import sha256
from io import BytesIO
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError
import sqlalchemy as sa

from decisionops.store import schema as db

MAX_UPLOAD_BYTES = 5_000_000
MAX_STORED_BYTES = 2_000_000
MAX_PIXELS = 25_000_000
MAX_SIDE = 1600
MAX_PER_REPORT = 3
CUSTOMER_KINDS = {"damage", "wrong_item", "label"}
CARRIER_KINDS = {"proof_of_delivery", "signature", "damage"}
SOURCES = {"customer_photo": CUSTOMER_KINDS, "carrier": CARRIER_KINDS}


class ImageRejected(ValueError):
    """The upload cannot be accepted. The message is safe to show to the person who sent it."""


def _kind_of(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[4:8] == b"ftyp" and data[8:12] in {b"heic", b"heix", b"mif1", b"heif", b"hevc"}:
        raise ImageRejected("HEIC photos are not supported. Please share the photo as a JPEG.")
    raise ImageRejected("Only JPEG, PNG or WebP photos are accepted.")


def _has_trailing_data(data, kind):
    if kind == "png":
        end = data.rfind(b"IEND")
        return end == -1 or len(data) > end + 8
    if kind == "jpeg":
        end = data.rfind(b"\xff\xd9")
        return end == -1 or bool(data[end + 2 :].strip(b"\x00\r\n "))
    if kind == "webp":
        return len(data) != int.from_bytes(data[4:8], "little") + 8
    return False


def sanitize(data):
    """Return (jpeg_bytes, width, height) or raise ImageRejected."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ImageRejected("The photo is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ImageRejected("The photo is larger than 5 MB.")
    data = bytes(data)
    kind = _kind_of(data)
    if _has_trailing_data(data, kind):
        raise ImageRejected("The photo file is not a clean image.")
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            probe = Image.open(BytesIO(data))
            width, height = probe.size
            if width * height > MAX_PIXELS:
                raise ImageRejected("The photo has too many pixels.")
            if probe.format not in {"JPEG", "PNG", "WEBP"} or getattr(probe, "n_frames", 1) != 1:
                raise ImageRejected("Only single JPEG, PNG or WebP photos are accepted.")
            probe.load()
            image = ImageOps.exif_transpose(probe)
    except ImageRejected:
        raise
    except (
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise ImageRejected("This file could not be read as a photo.") from None
    if image.mode in {"RGBA", "LA", "P"}:
        background = Image.new("RGB", image.size, "white")
        rgba = image.convert("RGBA")
        background.paste(rgba, mask=rgba.getchannel("A"))
        image = background
    else:
        image = image.convert("RGB")
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    out = BytesIO()
    for quality in (85, 70, 55):
        out.seek(0)
        out.truncate()
        # A fresh image object carries no info dict, so no EXIF, ICC or XMP can be written.
        clean = Image.new("RGB", image.size)
        clean.paste(image)
        clean.save(out, "JPEG", quality=quality, optimize=True)
        if out.tell() <= MAX_STORED_BYTES:
            return out.getvalue(), clean.size[0], clean.size[1]
    raise ImageRejected("The photo is too detailed to store. Please send a smaller one.")


def add_image(
    connection, store_id, report_ref, source, kind, data, *, customer_id=None, case_id=None, now
):
    """Sanitise and store one image for a report. Returns its id. Idempotent per content."""
    if kind not in SOURCES.get(source, ()):
        raise ImageRejected("This photo type is not accepted.")
    if source == "customer_photo" and not customer_id:
        raise ImageRejected("A customer photo needs its owner.")
    content, width, height = sanitize(data)
    digest = sha256(content).hexdigest()
    connection.execute(
        sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": store_id + "|" + report_ref},
    )
    table = db.evidence_images
    same = connection.scalar(
        sa.select(table.c.id).where(
            table.c.store_id == store_id,
            table.c.report_ref == report_ref,
            table.c.sha256 == digest,
        )
    )
    if same:
        return same
    count = connection.scalar(
        sa.select(sa.func.count()).where(
            table.c.store_id == store_id,
            table.c.report_ref == report_ref,
            table.c.source == source,
        )
    )
    if source == "customer_photo" and count >= MAX_PER_REPORT:
        raise ImageRejected("You can attach at most 3 photos to a report.")
    image_id = "IMG-" + digest[:16] + "-" + sha256((report_ref + digest).encode()).hexdigest()[:8]
    connection.execute(
        table.insert().values(
            id=image_id,
            store_id=store_id,
            report_ref=report_ref,
            customer_id=customer_id,
            case_id=case_id,
            source=source,
            kind=kind,
            sha256=digest,
            content=content,
            media_type="image/jpeg",
            width=width,
            height=height,
            created_at=now,
        )
    )
    return image_id


def read_image(connection, store_id, image_id, *, customer_id=None):
    """Return the stored image or None. A customer sees only their own photos."""
    table = db.evidence_images
    query = sa.select(table).where(table.c.id == image_id, table.c.store_id == store_id)
    if customer_id is not None:
        query = query.where(table.c.source == "customer_photo", table.c.customer_id == customer_id)
    row = connection.execute(query).mappings().first()
    return dict(row) if row else None
