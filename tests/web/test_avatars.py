from __future__ import annotations

import base64

import pytest

from autonews.web.avatars import (
    AVATAR_DECODE_FAILED_MESSAGE,
    AVATAR_DIMENSION_MESSAGE,
    AVATAR_FORMAT_MESSAGE,
    AVATAR_TOO_LARGE_MESSAGE,
    AVATAR_VERSION_LENGTH,
    CONTENT_TYPE_JPEG,
    CONTENT_TYPE_PNG,
    CONTENT_TYPE_WEBP,
    MAX_AVATAR_BASE64_CHARS,
    MAX_AVATAR_BYTES,
    AvatarRejected,
    NormalizedAvatar,
    avatar_version,
    decode_avatar_upload,
)


# ---------------------------------------------------------------------------
# Header builders.  Only the bytes the validator reads need to be faithful;
# these are headers, not encodable images.
# ---------------------------------------------------------------------------


def _png(width: int, height: int, *, trailing: int = 0) -> bytes:
    ihdr_body = (
        width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
        + bytes([8, 6, 0, 0, 0])  # bit depth / colour type / compression / …
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + len(ihdr_body).to_bytes(4, "big")
        + b"IHDR"
        + ihdr_body
        + b"\x00\x00\x00\x00"  # CRC placeholder
        + b"\x00" * trailing
    )


def _jpeg_segment(marker: int, payload: bytes) -> bytes:
    return bytes([0xFF, marker]) + (len(payload) + 2).to_bytes(2, "big") + payload


def _jpeg_sof_payload(width: int, height: int) -> bytes:
    # precision(1) height(2) width(2) component-count(1)
    return (
        bytes([8])
        + height.to_bytes(2, "big")
        + width.to_bytes(2, "big")
        + bytes([3])
    )


_JFIF_APP0 = _jpeg_segment(
    0xE0, b"JFIF\x00" + b"\x01\x01" + b"\x00" + b"\x00\x01" + b"\x00\x01" + b"\x00\x00"
)


def _jpeg(width: int, height: int, *, marker: int = 0xC0, prefix: bytes = b"") -> bytes:
    return (
        b"\xff\xd8"
        + _JFIF_APP0
        + prefix
        + _jpeg_segment(marker, _jpeg_sof_payload(width, height))
        + b"\xff\xd9"
    )


def _riff(chunk: bytes) -> bytes:
    return b"RIFF" + (4 + len(chunk)).to_bytes(4, "little") + b"WEBP" + chunk


def _webp_vp8(width: int, height: int) -> bytes:
    frame = (
        b"\x00\x00\x00"  # frame tag
        + b"\x9d\x01\x2a"  # start code
        + (width & 0x3FFF).to_bytes(2, "little")
        + (height & 0x3FFF).to_bytes(2, "little")
        + b"\x00" * 4
    )
    return _riff(b"VP8 " + len(frame).to_bytes(4, "little") + frame)


def _webp_vp8l(width: int, height: int) -> bytes:
    bits = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14)
    payload = b"\x2f" + bits.to_bytes(4, "little")
    return _riff(b"VP8L" + len(payload).to_bytes(4, "little") + payload)


def _webp_vp8x(width: int, height: int) -> bytes:
    payload = (
        bytes([0x10])
        + b"\x00\x00\x00"
        + (width - 1).to_bytes(3, "little")
        + (height - 1).to_bytes(3, "little")
    )
    return _riff(b"VP8X" + len(payload).to_bytes(4, "little") + payload)


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


_SAMPLES = {
    "png": (_png, CONTENT_TYPE_PNG),
    "jpeg": (_jpeg, CONTENT_TYPE_JPEG),
    "webp-vp8": (_webp_vp8, CONTENT_TYPE_WEBP),
    "webp-vp8l": (_webp_vp8l, CONTENT_TYPE_WEBP),
    "webp-vp8x": (_webp_vp8x, CONTENT_TYPE_WEBP),
}


# ---------------------------------------------------------------------------
# Accepted formats
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(_SAMPLES))
def test_sniffs_content_type_from_magic_bytes_not_the_client(name: str) -> None:
    build, expected_type = _SAMPLES[name]
    data = build(256, 256)

    avatar = decode_avatar_upload(_b64(data))

    assert avatar.content_type == expected_type
    assert avatar.data == data
    assert avatar.byte_size == len(data)
    assert avatar.version == avatar_version(data)


@pytest.mark.parametrize("name", sorted(_SAMPLES))
def test_accepts_dimensions_up_to_the_ceiling(name: str) -> None:
    build, _ = _SAMPLES[name]

    assert isinstance(decode_avatar_upload(_b64(build(2048, 2048))), NormalizedAvatar)
    assert isinstance(decode_avatar_upload(_b64(build(1, 1))), NormalizedAvatar)


# ---------------------------------------------------------------------------
# Rejected containers.  This is the stored-XSS guard: avatars are served from
# the application's own origin and the project ships no CSP.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
        b"<?xml version='1.0'?><svg/>",
        b"<!DOCTYPE html><html><script>alert(1)</script></html>",
        b"GIF89a\x01\x00\x01\x00\x00\x00\x00;",
        b"GIF87a\x01\x00\x01\x00",
        b"%PDF-1.7\n1 0 obj",
        b"BM\x36\x00\x00\x00",  # BMP
        b"\x00\x00\x01\x00",  # ICO
        b"just some text",
        b"RIFF\x24\x00\x00\x00WAVEfmt ",  # RIFF, but not WEBP
        b"\x89PNG",  # truncated signature
    ],
)
def test_rejects_scriptable_and_unsupported_containers(payload: bytes) -> None:
    with pytest.raises(AvatarRejected) as excinfo:
        decode_avatar_upload(_b64(payload))

    assert str(excinfo.value) == AVATAR_FORMAT_MESSAGE


# ---------------------------------------------------------------------------
# Transport-level rejections
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "encoded",
    [
        "not base64 at all!",
        "AAAA AAAA",  # embedded whitespace
        "AAAA\nAAAA",  # newline-wrapped
        "-_-_-_-_",  # urlsafe alphabet
        "QUJD",  # valid base64, but "ABC" is not an image
        "AAAAA",  # length not a multiple of 4
        "data:image/png;base64,AAAA",  # a data URL, not bare base64
    ],
)
def test_rejects_non_strict_base64_and_non_images(encoded: str) -> None:
    with pytest.raises(AvatarRejected) as excinfo:
        decode_avatar_upload(encoded)

    assert str(excinfo.value) in {
        AVATAR_DECODE_FAILED_MESSAGE,
        AVATAR_FORMAT_MESSAGE,
    }


def test_rejects_empty_payload() -> None:
    with pytest.raises(AvatarRejected) as excinfo:
        decode_avatar_upload("")

    assert str(excinfo.value) == AVATAR_DECODE_FAILED_MESSAGE


def test_rejects_oversize_base64_before_decoding() -> None:
    # One character over the cap: refused on the character count alone, so the
    # decode never allocates.  "A" is in the alphabet, so reaching b64decode
    # would produce megabytes rather than an error.
    oversize = "A" * (MAX_AVATAR_BASE64_CHARS + 1)

    with pytest.raises(AvatarRejected) as excinfo:
        decode_avatar_upload(oversize)

    assert str(excinfo.value) == AVATAR_TOO_LARGE_MESSAGE


def test_rejects_oversize_decoded_payload() -> None:
    # A valid PNG header padded just past the byte cap.  Its base64 form still
    # fits under MAX_AVATAR_BASE64_CHARS, so this exercises the post-decode
    # size check rather than the character-count shortcut above.
    header = _png(256, 256)
    data = header + b"\x00" * (MAX_AVATAR_BYTES + 1 - len(header))
    encoded = _b64(data)
    assert len(data) > MAX_AVATAR_BYTES
    assert len(encoded) <= MAX_AVATAR_BASE64_CHARS

    with pytest.raises(AvatarRejected) as excinfo:
        decode_avatar_upload(encoded)

    assert str(excinfo.value) == AVATAR_TOO_LARGE_MESSAGE


def test_accepts_a_payload_exactly_at_the_byte_cap() -> None:
    header = _png(256, 256)
    data = header + b"\x00" * (MAX_AVATAR_BYTES - len(header))

    avatar = decode_avatar_upload(_b64(data))

    assert avatar.byte_size == MAX_AVATAR_BYTES


# ---------------------------------------------------------------------------
# Decompression-bomb guard.  The exposure is client-side: a small file that
# declares 30000x30000 makes every other reader's browser allocate gigabytes.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(_SAMPLES))
@pytest.mark.parametrize("edge", [2049, 4096, 16383])
def test_rejects_dimension_bomb_per_format(name: str, edge: int) -> None:
    build, _ = _SAMPLES[name]

    with pytest.raises(AvatarRejected) as excinfo:
        decode_avatar_upload(_b64(build(edge, edge)))

    assert str(excinfo.value) == AVATAR_DIMENSION_MESSAGE


def test_rejects_a_huge_png_that_only_one_axis_declares() -> None:
    with pytest.raises(AvatarRejected):
        decode_avatar_upload(_b64(_png(64, 30000)))
    with pytest.raises(AvatarRejected):
        decode_avatar_upload(_b64(_png(30000, 64)))


@pytest.mark.parametrize("name", sorted(_SAMPLES))
def test_rejects_zero_sized_declarations(name: str) -> None:
    build, _ = _SAMPLES[name]
    # VP8L/VP8X store dimension-1, so 0 is only expressible for PNG/JPEG/VP8.
    # Those three must still be refused rather than stored as a 0-pixel image.
    if name in {"webp-vp8l", "webp-vp8x"}:
        pytest.skip("format cannot encode a zero dimension")

    with pytest.raises(AvatarRejected) as excinfo:
        decode_avatar_upload(_b64(build(0, 0)))

    assert str(excinfo.value) == AVATAR_DIMENSION_MESSAGE


def test_rejects_a_png_whose_first_chunk_is_not_ihdr() -> None:
    broken = bytearray(_png(64, 64))
    broken[12:16] = b"IDAT"

    with pytest.raises(AvatarRejected) as excinfo:
        decode_avatar_upload(_b64(bytes(broken)))

    assert str(excinfo.value) == AVATAR_DIMENSION_MESSAGE


# ---------------------------------------------------------------------------
# JPEG segment walking
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("marker", [0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC9, 0xCD, 0xCF])
def test_reads_every_sof_variant(marker: int) -> None:
    avatar = decode_avatar_upload(_b64(_jpeg(300, 200, marker=marker)))

    assert avatar.content_type == CONTENT_TYPE_JPEG


@pytest.mark.parametrize("marker", [0xC4, 0xC8, 0xCC])
def test_does_not_mistake_dht_jpg_and_dac_for_a_frame_header(marker: int) -> None:
    # These three sit inside the 0xC0-0xCF range but carry no frame size.  A
    # parser that treated them as SOF would read 4096x4096 here and reject.
    decoy = _jpeg_segment(marker, _jpeg_sof_payload(4096, 4096))

    avatar = decode_avatar_upload(_b64(_jpeg(128, 128, prefix=decoy)))

    assert avatar.content_type == CONTENT_TYPE_JPEG


def test_tolerates_fill_bytes_before_a_marker() -> None:
    avatar = decode_avatar_upload(_b64(_jpeg(128, 128, prefix=b"\xff\xff\xff")))

    assert avatar.content_type == CONTENT_TYPE_JPEG


def test_rejects_a_jpeg_with_no_frame_header_before_the_scan() -> None:
    scan_only = b"\xff\xd8" + _JFIF_APP0 + _jpeg_segment(0xDA, b"\x01\x00") + b"\x00" * 8

    with pytest.raises(AvatarRejected) as excinfo:
        decode_avatar_upload(_b64(scan_only))

    assert str(excinfo.value) == AVATAR_DIMENSION_MESSAGE


def test_rejects_a_jpeg_whose_segment_length_desynchronises_the_walk() -> None:
    # A zero-length segment would otherwise leave the cursor in place forever.
    sof = _jpeg_segment(0xC0, _jpeg_sof_payload(64, 64))
    broken = b"\xff\xd8" + b"\xff\xe1" + b"\x00\x00" + sof

    with pytest.raises(AvatarRejected) as excinfo:
        decode_avatar_upload(_b64(broken))

    assert str(excinfo.value) == AVATAR_DIMENSION_MESSAGE


def test_bounds_the_jpeg_segment_walk() -> None:
    # Thousands of empty APP1 segments and no frame header: the walk must give
    # up on its own iteration ceiling instead of scanning the whole file.
    filler = _jpeg_segment(0xE1, b"") * 4000
    never_ends = b"\xff\xd8" + filler

    with pytest.raises(AvatarRejected) as excinfo:
        decode_avatar_upload(_b64(never_ends))

    assert str(excinfo.value) == AVATAR_DIMENSION_MESSAGE


# ---------------------------------------------------------------------------
# Truncation: the whole class of header-parser crashes in one assertion.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(_SAMPLES))
def test_truncated_headers_never_raise_anything_but_avatar_rejected(name: str) -> None:
    build, _ = _SAMPLES[name]
    data = build(256, 256)

    for length in range(len(data) + 1):
        try:
            result = decode_avatar_upload(_b64(data[:length]))
        except AvatarRejected:
            continue
        assert isinstance(result, NormalizedAvatar), (name, length)


@pytest.mark.parametrize("name", sorted(_SAMPLES))
def test_single_byte_corruption_never_crashes_the_parser(name: str) -> None:
    build, _ = _SAMPLES[name]
    data = build(256, 256)

    for index in range(len(data)):
        for replacement in (0x00, 0xFF, 0x2F):
            mutated = bytearray(data)
            mutated[index] = replacement
            try:
                result = decode_avatar_upload(_b64(bytes(mutated)))
            except AvatarRejected:
                continue
            assert isinstance(result, NormalizedAvatar), (name, index, replacement)


# ---------------------------------------------------------------------------
# Versioning
# ---------------------------------------------------------------------------


def test_version_is_stable_and_content_addressed() -> None:
    first = _png(256, 256)
    second = _png(256, 255)

    assert avatar_version(first) == avatar_version(bytes(first))
    assert avatar_version(first) != avatar_version(second)
    assert len(avatar_version(first)) == AVATAR_VERSION_LENGTH
    assert set(avatar_version(first)) <= set("0123456789abcdef")
