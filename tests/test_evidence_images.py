"""Untrusted image ingestion: only a clean re-encoded copy is kept, scoped to store and owner."""

from datetime import datetime, timezone
from io import BytesIO
import struct
import zlib

from PIL import Image
import pytest

from decisionops.domain import evidence_images as images
from decisionops.domain.evidence_images import ImageRejected
from tests.test_copilot import copilot_app  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def picture(fmt="JPEG", size=(64, 48), color=(200, 30, 30), **save):
    out = BytesIO()
    Image.new("RGB", size, color).save(out, fmt, **save)
    return out.getvalue()


def gps_jpeg():
    exif = Image.Exif()
    exif[0x010F] = "SecretPhone Inc"
    exif[0x8825] = {1: "N", 2: (48.0, 51.0, 24.0), 3: "E", 4: (2.0, 21.0, 7.0)}
    return picture(exif=exif.tobytes())


def test_gps_exif_is_stripped_and_dimensions_kept():
    original = gps_jpeg()
    assert b"SecretPhone" in original and b"Exif" in original
    clean, width, height = images.sanitize(original)
    assert b"SecretPhone" not in clean and b"Exif" not in clean and b"http://ns.adobe" not in clean
    reread = Image.open(BytesIO(clean))
    assert not reread.getexif() and "exif" not in reread.info and "icc_profile" not in reread.info
    assert (width, height) == reread.size == (64, 48)


@pytest.mark.parametrize("fmt", ["PNG", "WEBP", "JPEG"])
def test_accepted_formats_come_back_as_jpeg(fmt):
    clean, _, _ = images.sanitize(picture(fmt))
    assert clean[:3] == b"\xff\xd8\xff"


def test_png_text_chunks_do_not_survive():
    out = BytesIO()
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text("Comment", "tracking-id-123")
    Image.new("RGB", (8, 8)).save(out, "PNG", pnginfo=info)
    assert b"tracking-id-123" in out.getvalue()
    assert b"tracking-id-123" not in images.sanitize(out.getvalue())[0]


def test_extension_and_content_type_do_not_matter_only_the_bytes():
    with pytest.raises(ImageRejected):
        images.sanitize(b"%PDF-1.7\n" + b"0" * 200)
    with pytest.raises(ImageRejected):
        images.sanitize(b"<html><script>alert(1)</script></html>" * 10)
    with pytest.raises(ImageRejected):
        images.sanitize(b"GIF89a" + b"\x00" * 100)


def test_heic_is_refused_with_a_clear_message():
    heic = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64
    with pytest.raises(ImageRejected, match="JPEG"):
        images.sanitize(heic)


def test_polyglots_with_trailing_payloads_are_refused():
    for data in (
        picture("JPEG") + b"PK\x03\x04 hidden archive",
        picture("PNG") + b"<?php system($_GET[1]); ?>",
    ):
        with pytest.raises(ImageRejected):
            images.sanitize(data)


def test_truncated_or_corrupt_images_are_refused():
    with pytest.raises(ImageRejected):
        images.sanitize(picture("JPEG")[:200])
    with pytest.raises(ImageRejected):
        images.sanitize(b"\xff\xd8\xff" + b"\x00" * 300)


def test_oversized_files_are_refused():
    with pytest.raises(ImageRejected, match="5 MB"):
        images.sanitize(b"\xff\xd8\xff" + b"\x00" * 5_000_001)
    with pytest.raises(ImageRejected):
        images.sanitize(b"")


def test_decompression_bomb_is_refused_before_decoding():
    def chunk(kind, body):
        crc = zlib.crc32(kind + body)
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)

    side = 20_000
    header = struct.pack(">IIBBBBB", side, side, 8, 0, 0, 0, 0)
    raw = zlib.compress(b"\x00" * (side + 1), 9) * 1
    bomb = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")
    assert len(bomb) < 100_000
    with pytest.raises(ImageRejected):
        images.sanitize(bomb)


def test_large_photos_are_scaled_down():
    _, width, height = images.sanitize(picture("JPEG", (4000, 3000)))
    assert max(width, height) == images.MAX_SIDE


def store(connection, report="draft-1", kind="damage", data=None, **extra):
    options = {"customer_id": "camille", "now": NOW, **extra}
    return images.add_image(
        connection,
        "demo-store",
        report,
        "customer_photo",
        kind,
        data or picture(color=(1, 2, 3)),
        **options,
    )


def test_fourth_photo_is_refused_and_a_repeat_is_idempotent(copilot_app):  # noqa: F811
    engine, _ = copilot_app
    with engine.begin() as c:
        ids = [store(c, data=picture(color=(n, 0, 0))) for n in (10, 90, 200)]
        assert len(set(ids)) == 3
        assert store(c, data=picture(color=(10, 0, 0))) == ids[0]
        with pytest.raises(ImageRejected, match="at most 3"):
            store(c, data=picture(color=(5, 120, 5)))
        assert store(c, report="draft-2") is not None


def test_customer_and_store_scoping(copilot_app):  # noqa: F811
    engine, _ = copilot_app
    with engine.begin() as c:
        image_id = store(c)
        assert images.read_image(c, "demo-store", image_id, customer_id="camille")["content"]
        assert images.read_image(c, "demo-store", image_id, customer_id="yanis") is None
        assert images.read_image(c, "other-store", image_id) is None
        assert images.read_image(c, "other-store", image_id, customer_id="camille") is None
        assert images.read_image(c, "demo-store", image_id)["source"] == "customer_photo"


def test_kinds_are_limited_per_source(copilot_app):  # noqa: F811
    engine, _ = copilot_app
    with engine.begin() as c:
        with pytest.raises(ImageRejected):
            images.add_image(
                c,
                "demo-store",
                "r",
                "customer_photo",
                "proof_of_delivery",
                picture(),
                customer_id="camille",
                now=NOW,
            )
        with pytest.raises(ImageRejected):
            images.add_image(c, "demo-store", "r", "staff", "damage", picture(), now=NOW)
        with pytest.raises(ImageRejected):
            images.add_image(c, "demo-store", "r", "customer_photo", "damage", picture(), now=NOW)
        assert images.add_image(
            c, "demo-store", "r", "carrier", "proof_of_delivery", picture(), now=NOW
        )
