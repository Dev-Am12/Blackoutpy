"""Gallery checkers implemented from docs/MODEL.md section 8.3 (test support only)."""

import zlib


def _parse_log6(data):
    """Parse length-prefixed records with no checksum (section 8.3 log6)."""
    records = []
    pos = 0
    total = len(data)
    while total - pos >= 4:
        length = int.from_bytes(data[pos : pos + 4], "big")
        pos += 4
        if length == 0:
            break
        if total - pos < length:
            break
        records.append(data[pos : pos + length])
        pos += length
    return records


def _parse_log7(data):
    """Parse length-prefixed CRC32-checked records (section 8.3 log7)."""
    records = []
    pos = 0
    total = len(data)
    while total - pos >= 4:
        raw_len = data[pos : pos + 4]
        length = int.from_bytes(raw_len, "big")
        pos += 4
        if length == 0:
            break
        if total - pos < length + 4:
            break
        payload = data[pos : pos + length]
        crc_bytes = data[pos + length : pos + length + 4]
        expected_crc = int.from_bytes(crc_bytes, "big")
        actual_crc = zlib.crc32(raw_len + payload) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            break
        records.append(payload)
        pos += length + 4
    return records


def check_image(checker, image, acked, absent_sentinel):
    """Evaluate (atomicity_ok, durability_ok) for one observed image (section 8.3)."""
    kind = checker["kind"]
    if kind == "replace":
        old = bytes.fromhex(checker["old"]["hex"])
        new = bytes.fromhex(checker["new"]["hex"])
        value = image[0]
        if value is absent_sentinel:
            atomicity_ok = False
            durability_ok = "new" not in acked
        else:
            atomicity_ok = value == old or value == new
            durability_ok = ("new" not in acked) or (value == new)
        return (atomicity_ok, durability_ok)

    if kind in ("log6", "log7"):
        r0 = bytes.fromhex(checker["records"][0]["hex"])
        r1 = bytes.fromhex(checker["records"][1]["hex"])
        value = image[0]
        raw = b"" if value is absent_sentinel else value
        parsed = _parse_log6(raw) if kind == "log6" else _parse_log7(raw)
        atomicity_ok = parsed == [r0] or parsed == [r0, r1]
        durability_ok = ("new" not in acked) or (parsed == [r0, r1])
        return (atomicity_ok, durability_ok)

    raise ValueError(f"unknown checker kind: {kind!r}")
