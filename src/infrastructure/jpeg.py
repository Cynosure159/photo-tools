"""Edit TIFF entries inside APP1 without re-encoding JPEG or relocating MakerNotes."""

import struct

import piexif

TAGS = {"taken": 36867, "digitized": 36868, "image": 306}
FORMAT = "%Y:%m:%d %H:%M:%S"


def _edit_tiff(blob, changes):
    data = bytearray(blob)
    order = {b"II": "<", b"MM": ">"}[blob[:2]]

    def get(fmt, offset):
        return struct.unpack_from(order + fmt, data, offset)[0]

    def put(fmt, *values):
        return struct.pack(order + fmt, *values)

    def entries(offset):
        return {
            get("H", pos): pos
            for pos in range(offset + 2, offset + 2 + 12 * get("H", offset), 12)
        }

    def extend(index, new_tag, new_entry, link=0):
        items = {tag: data[pos : pos + 12] for tag, pos in index.items()}
        items[new_tag] = new_entry
        if len(data) % 2:
            data.append(0)
        start = len(data)
        data.extend(put("H", len(items)))
        for tag in sorted(items):
            data.extend(items[tag])
        data.extend(put("I", link))
        return start

    root = get("I", 4)
    main = entries(root)
    pointer = main.get(34665)
    exif = entries(get("I", pointer + 8)) if pointer else {}
    for key, value in changes.items():
        tag = TAGS[key]
        encoded = value.strftime(FORMAT).encode("ascii") + b"\0"
        index = main if key == "image" else exif
        pos = index.get(tag)
        if pos and get("H", pos + 2) == 2 and get("I", pos + 4) == 20:
            offset = get("I", pos + 8)
            if offset + 20 > len(data):
                raise ValueError("EXIF 时间位置无效")
            if (
                sum(get("I", i + 8) == offset for i in [*main.values(), *exif.values()])
                == 1
            ):
                data[offset : offset + 20] = encoded
                continue
        if len(data) % 2:
            data.append(0)
        entry = put("HHII", tag, 2, 20, len(data))
        data.extend(encoded)
        if pos:
            data[pos : pos + 12] = entry
        elif key == "taken":
            new_exif = extend(exif, tag, entry)
            exif = entries(new_exif)
            if pointer:
                data[pointer + 8 : pointer + 12] = put("I", new_exif)
            else:
                link = get("I", root + 2 + 12 * len(main))
                new_root = extend(main, 34665, put("HHII", 34665, 4, 1, new_exif), link)
                data[4:8] = put("I", new_root)
        else:
            raise ValueError("缺少对应 EXIF 字段")
    return bytes(data)


def edit_jpeg(data, changes):
    if not data.startswith(b"\xff\xd8"):
        raise ValueError("无效 JPEG")
    pos = insert = 2
    while pos + 4 < len(data) and data[pos] == 255:
        marker = data[pos + 1]
        if marker in (218, 217):
            break
        length = int.from_bytes(data[pos + 2 : pos + 4], "big")
        end = pos + 2 + length
        if length < 2 or end > len(data):
            raise ValueError("无效 JPEG 段")
        if marker == 224:
            insert = end
        if marker == 225 and data[pos + 4 : pos + 10] == b"Exif\0\0":
            payload = b"Exif\0\0" + _edit_tiff(data[pos + 10 : end], changes)
            return (
                data[: pos + 2]
                + struct.pack(">H", len(payload) + 2)
                + payload
                + data[end:]
            )
        pos = end
    payload = piexif.dump({"Exif": {36867: changes["taken"].strftime(FORMAT).encode()}})
    return (
        data[:insert]
        + b"\xff\xe1"
        + struct.pack(">H", len(payload) + 2)
        + payload
        + data[insert:]
    )
