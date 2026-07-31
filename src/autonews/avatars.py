"""Avatar byte validation with zero image dependencies.

The server never decodes an avatar: it stores and serves the uploaded bytes
verbatim.  Validation is therefore header-only — sniff the container from its
magic bytes, allowlist three raster formats, and read the declared dimensions
straight out of the format headers.  Pillow would be the conventional tool,
but this project keeps its dependency surface deliberately small (see the
hand-rolled parsers in ``enrich.py`` and ``url_safety.py``) and header parsing
is all that a store-and-serve design actually needs.

Two rules are load-bearing and must not be relaxed:

* The content type is derived from the bytes, never from anything the client
  claims.  Avatars are served from the application's own origin and the
  project ships no Content-Security-Policy, so the format allowlist plus
  ``X-Content-Type-Options: nosniff`` on the serve route are the only things
  standing between an uploaded ``<svg onload=...>`` and stored XSS.
* Every dimension reader fails closed.  An unreadable header is a rejection,
  not a pass, so a novel edge case can never slip past the pixel ceiling.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from dataclasses import dataclass

# 一张 256x256 的 WebP 头像通常只有 15-40 KB；上限是兜底，不是目标值。
MAX_AVATAR_BYTES = 256 * 1024
# base64 每 3 字节膨胀成 4 字符：解码前就能按字符数拒掉超大载荷。
MAX_AVATAR_BASE64_CHARS = 4 * ((MAX_AVATAR_BYTES + 2) // 3)
MAX_AVATAR_DIMENSION = 2048
# sha256 前 128 位；用作内容寻址的版本号与 ETag。
AVATAR_VERSION_LENGTH = 32

CONTENT_TYPE_PNG = "image/png"
CONTENT_TYPE_JPEG = "image/jpeg"
CONTENT_TYPE_WEBP = "image/webp"
ALLOWED_CONTENT_TYPES = frozenset(
    {CONTENT_TYPE_PNG, CONTENT_TYPE_JPEG, CONTENT_TYPE_WEBP}
)

AVATAR_TOO_LARGE_MESSAGE = "头像文件过大，请换一张更小的图片"
AVATAR_DECODE_FAILED_MESSAGE = "头像数据无法解析，请重新选择图片"
AVATAR_FORMAT_MESSAGE = "头像仅支持 PNG / JPEG / WebP 格式的图片"
AVATAR_DIMENSION_MESSAGE = "头像尺寸过大，请换一张更小的图片"

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SIGNATURE = b"\xff\xd8\xff"

# SOFn 携带尺寸，但 0xC4/0xC8/0xCC 分别是 DHT/JPG/DAC，落在同一区间里却不是 SOF。
_JPEG_SOF_MARKERS = frozenset(set(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC})
# 段游走的硬上限：构造出来的文件不能让解析器原地转圈。
_JPEG_MAX_SEGMENTS = 256


class AvatarRejected(ValueError):
    """One refused upload.  The message is user-facing Chinese copy."""


@dataclass(frozen=True, slots=True)
class NormalizedAvatar:
    """A validated avatar ready to store.  ``content_type`` is sniffed."""

    data: bytes
    content_type: str
    byte_size: int
    version: str


def avatar_version(data: bytes) -> str:
    """Return the content-addressed version token for these bytes."""

    return hashlib.sha256(data).hexdigest()[:AVATAR_VERSION_LENGTH]


def decode_avatar_upload(data_base64: str) -> NormalizedAvatar:
    """Decode and validate one base64 avatar upload.

    Checks run cheapest-first so an oversize payload is refused on its
    character count, before any decode allocates.

    Raises:
        AvatarRejected: with a message safe to show the uploader.
    """

    if len(data_base64) > MAX_AVATAR_BASE64_CHARS:
        raise AvatarRejected(AVATAR_TOO_LARGE_MESSAGE)
    try:
        # 标准字母表（+/），不是 webapi 游标用的 urlsafe 版本：canvas 的
        # toDataURL/FileReader 输出走标准 base64。validate=True 让空白字符、
        # urlsafe 字母表和错误 padding 都直接失败，而不是被静默丢弃。
        data = base64.b64decode(data_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AvatarRejected(AVATAR_DECODE_FAILED_MESSAGE) from exc
    if not data:
        raise AvatarRejected(AVATAR_DECODE_FAILED_MESSAGE)
    if len(data) > MAX_AVATAR_BYTES:
        raise AvatarRejected(AVATAR_TOO_LARGE_MESSAGE)

    content_type = _sniff_content_type(data)
    if content_type is None:
        raise AvatarRejected(AVATAR_FORMAT_MESSAGE)

    dimensions = _dimensions(data, content_type)
    if dimensions is None:
        # Fail closed: an unparseable header is a rejection, so the pixel
        # ceiling below cannot be bypassed by a malformed file.
        raise AvatarRejected(AVATAR_DIMENSION_MESSAGE)
    width, height = dimensions
    if not 1 <= width <= MAX_AVATAR_DIMENSION:
        raise AvatarRejected(AVATAR_DIMENSION_MESSAGE)
    if not 1 <= height <= MAX_AVATAR_DIMENSION:
        raise AvatarRejected(AVATAR_DIMENSION_MESSAGE)

    return NormalizedAvatar(
        data=data,
        content_type=content_type,
        byte_size=len(data),
        version=avatar_version(data),
    )


def _sniff_content_type(data: bytes) -> str | None:
    """Identify the container from its magic bytes, or None when unknown.

    Everything not on the allowlist falls through to None: SVG (scriptable),
    HTML, GIF (animated frames inflate a per-user store that is meant to stay
    bounded), PDF, and anything else a picker might hand over.
    """

    if data.startswith(_PNG_SIGNATURE):
        return CONTENT_TYPE_PNG
    if data.startswith(_JPEG_SIGNATURE):
        return CONTENT_TYPE_JPEG
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return CONTENT_TYPE_WEBP
    return None


def _dimensions(data: bytes, content_type: str) -> tuple[int, int] | None:
    if content_type == CONTENT_TYPE_PNG:
        return _png_dimensions(data)
    if content_type == CONTENT_TYPE_JPEG:
        return _jpeg_dimensions(data)
    if content_type == CONTENT_TYPE_WEBP:
        return _webp_dimensions(data)
    return None


def _png_dimensions(data: bytes) -> tuple[int, int] | None:
    """Read width/height from the mandatory leading IHDR chunk."""

    if len(data) < 24 or data[12:16] != b"IHDR":
        return None
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def _jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    """Walk JPEG segments to the first SOFn and read its frame size."""

    size = len(data)
    position = 2
    for _ in range(_JPEG_MAX_SEGMENTS):
        if position >= size or data[position] != 0xFF:
            # 没对齐到标记前缀说明流已经错位，不再猜测。
            return None
        # 标记前可以有任意多个 0xFF 填充字节。
        while position < size and data[position] == 0xFF:
            position += 1
        if position >= size:
            return None
        marker = data[position]
        position += 1  # 现在指向长度字段（无载荷标记则指向下一段）
        if marker == 0x01 or 0xD0 <= marker <= 0xD9:
            continue  # TEM / RSTn / SOI / EOI 都不携带长度
        if marker == 0xDA:
            # SOS 之后是熵编码数据，SOF 必须出现在它之前。
            return None
        if position + 2 > size:
            return None
        length = int.from_bytes(data[position : position + 2], "big")
        if length < 2:
            return None
        if marker in _JPEG_SOF_MARKERS:
            # 载荷布局：precision(1) height(2) width(2) ...
            if position + 7 > size:
                return None
            height = int.from_bytes(data[position + 3 : position + 5], "big")
            width = int.from_bytes(data[position + 5 : position + 7], "big")
            return width, height
        position += length
    return None


def _webp_dimensions(data: bytes) -> tuple[int, int] | None:
    """Read the canvas size from the first RIFF chunk of a WebP file."""

    if len(data) < 16:
        return None
    fourcc = data[12:16]
    if fourcc == b"VP8 ":
        # 有损关键帧：3 字节 frame tag + 3 字节起始码，随后是 14 位宽高。
        if len(data) < 30 or data[23:26] != b"\x9d\x01\x2a":
            return None
        width = int.from_bytes(data[26:28], "little") & 0x3FFF
        height = int.from_bytes(data[28:30], "little") & 0x3FFF
        return width, height
    if fourcc == b"VP8L":
        # 无损：签名字节 0x2F 后是 4 字节位域，宽高各占 14 位且都少 1。
        if len(data) < 25 or data[20] != 0x2F:
            return None
        bits = int.from_bytes(data[21:25], "little")
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return width, height
    if fourcc == b"VP8X":
        # 扩展：1 字节 flags + 3 字节保留，随后两个 24 位画布尺寸，各少 1。
        if len(data) < 30:
            return None
        width = int.from_bytes(data[24:27], "little") + 1
        height = int.from_bytes(data[27:30], "little") + 1
        return width, height
    return None
