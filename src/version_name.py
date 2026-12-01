"""Safely set the final patched APK versionName without changing other manifest data."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import zipfile
from pathlib import Path

ANDROID_NS = "http://schemas.android.com/apk/res/android"
VERSION_NAME_ATTR = "versionName"


def find_aapt() -> str:
    candidate = shutil.which("aapt")
    if candidate:
        return candidate
    for root in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"), "/usr/local/lib/android/sdk"):
        if not root:
            continue
        tools = Path(root) / "build-tools"
        if tools.is_dir():
            for version in sorted(tools.iterdir(), reverse=True):
                path = version / "aapt"
                if path.is_file():
                    return str(path)
    raise RuntimeError("Android aapt was not found; cannot safely read APK metadata")


def build_version_name(app_label: str, app_version: str, patch_version: str, branding: str) -> str:
    """Build a consistent, branded versionName for every patched application.

    The branding prefix identifies the patch ecosystem (Morphe/ReVanced).
    App labels are whitespace-normalized but their original letter casing is
    deliberately preserved; title-casing would corrupt names such as iPlayer,
    eBay, and Google Photos.
    """
    values = {
        "app_label": app_label,
        "app_version": app_version,
        "patch_version": patch_version,
        "branding": branding,
    }
    for field, value in values.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string")
        if "\\n" in value or "\\r" in value:
            raise ValueError(f"{field} must be a single-line string")

    label = " ".join(app_label.split())
    prefix = " ".join(branding.split())
    # Avoid duplicating the framework name when the APK label already contains it.
    if label.casefold().startswith((prefix + " ").casefold()):
        branded_label = label
    else:
        branded_label = f"{prefix} {label}"

    return f"{branded_label} {app_version.strip()} v{patch_version.strip()}"


def read_metadata(apk: Path) -> dict:
    result = subprocess.run(
        [find_aapt(), "dump", "badging", str(apk)],
        capture_output=True, text=True, errors="replace", timeout=60, check=False,
    )
    if result.returncode:
        raise RuntimeError(f"aapt failed for {apk.name}: {(result.stderr or result.stdout).strip()}")
    package = re.search(r"(?m)^package:\s+name='([^']+)'\s+versionCode='([^']*)'\s+versionName='([^']*)'", result.stdout)
    label = re.search(r"(?m)^application-label:'(.*)'$", result.stdout)
    if not package:
        raise RuntimeError(f"Could not read package/version metadata from {apk.name}")
    if not label or not label.group(1).strip():
        raise RuntimeError(f"Could not read the human-readable application label from {apk.name}")
    return {
        "package_id": package.group(1),
        "version_code": package.group(2),
        "version_name": package.group(3),
        "app_label": label.group(1).strip(),
    }


def _read_len8(data: bytes, pos: int) -> tuple[int, int]:
    first = data[pos]
    if first & 0x80:
        return (((first & 0x7F) << 8) | data[pos + 1]), pos + 2
    return first, pos + 1


def _write_len8(value: int) -> bytes:
    if value < 0x80:
        return bytes((value,))
    if value <= 0x7FFF:
        return bytes((0x80 | (value >> 8), value & 0xFF))
    raise ValueError("String is too long for Android UTF-8 string pool")


def _write_len16(value: int) -> bytes:
    if value < 0x8000:
        return struct.pack("<H", value)
    if value <= 0x7FFFFFFF:
        return struct.pack("<HH", 0x8000 | (value >> 16), value & 0xFFFF)
    raise ValueError("String is too long for Android UTF-16 string pool")


def _encode_pool_string(value: str, utf8: bool) -> bytes:
    if utf8:
        encoded = value.encode("utf-8")
        utf16_length = len(value.encode("utf-16-le")) // 2
        return _write_len8(utf16_length) + _write_len8(len(encoded)) + encoded + b"\0"
    encoded = value.encode("utf-16-le")
    return _write_len16(len(encoded) // 2) + encoded + b"\0\0"


def _decode_pool_string(data: bytes, offset: int, utf8: bool) -> str:
    if utf8:
        _, pos = _read_len8(data, offset)
        byte_length, pos = _read_len8(data, pos)
        return data[pos:pos + byte_length].decode("utf-8")
    first = struct.unpack_from("<H", data, offset)[0]
    if first & 0x8000:
        second = struct.unpack_from("<H", data, offset + 2)[0]
        length, pos = ((first & 0x7FFF) << 16) | second, offset + 4
    else:
        length, pos = first, offset + 2
    return data[pos:pos + length * 2].decode("utf-16-le")


def _parse_string_pool(chunk: bytes) -> tuple[list[str], bool, bytes, bytes, int, list[int]]:
    if len(chunk) < 28:
        raise ValueError("Truncated Android string pool")
    kind, header_size, size, string_count, style_count, flags, strings_start, styles_start = struct.unpack_from("<HHIIIIII", chunk)
    if kind != 0x0001 or header_size < 28 or size != len(chunk):
        raise ValueError("Invalid Android string pool chunk")
    arrays_end = header_size + 4 * (string_count + style_count)
    if arrays_end > len(chunk) or strings_start < arrays_end or strings_start > len(chunk):
        raise ValueError("Invalid Android string pool offsets")
    utf8 = bool(flags & 0x100)
    offsets = list(struct.unpack_from(f"<{string_count}I", chunk, header_size)) if string_count else []
    style_offsets_start = header_size + string_count * 4
    style_offsets = list(struct.unpack_from(f"<{style_count}I", chunk, style_offsets_start)) if style_count else []
    strings_end = styles_start if styles_start else size
    if strings_end < strings_start or strings_end > size:
        raise ValueError("Invalid Android string data bounds")
    raw_strings = chunk[strings_start:strings_end]
    strings = [_decode_pool_string(raw_strings, off, utf8) for off in offsets]
    raw_styles = chunk[styles_start:] if styles_start else b""
    return strings, utf8, raw_strings, raw_styles, flags, style_offsets


def _replace_manifest_version_name(data: bytes, new_value: str) -> bytes:
    if len(data) < 8:
        raise ValueError("AndroidManifest.xml is truncated")
    kind, header_size, total_size = struct.unpack_from("<HHI", data)
    if kind != 0x0003 or header_size != 8 or total_size != len(data):
        raise ValueError("APK manifest is not valid Android binary XML")

    rebuilt_chunks = []
    pos = header_size
    pool_info = None
    strings = None
    utf8 = False
    raw_strings = b""
    raw_styles = b""
    flags = 0
    style_offsets_existing = []
    android_ns = None
    attr_name = None
    new_index = None
    replaced = 0
    while pos < len(data):
        if pos + 8 > len(data):
            raise ValueError("Truncated Android XML chunk")
        c_kind, c_header, c_size = struct.unpack_from("<HHI", data, pos)
        if c_header < 8 or c_size < c_header or pos + c_size > len(data):
            raise ValueError("Invalid Android XML chunk bounds")
        chunk = data[pos:pos + c_size]
        if c_kind == 0x0001:
            if strings is not None:
                raise ValueError("Android binary XML contains multiple string pools")
            strings, utf8, raw_strings, raw_styles, flags, style_offsets_existing = _parse_string_pool(chunk)
            _, old_header, old_size, old_count, style_count, _, old_strings_start, old_styles_start = struct.unpack_from("<HHIIIIII", chunk)
            offsets = list(struct.unpack_from(f"<{old_count}I", chunk, old_header)) if old_count else []
            try:
                android_ns = strings.index(ANDROID_NS)
                attr_name = strings.index(VERSION_NAME_ATTR)
            except ValueError as exc:
                raise ValueError("Manifest string pool is missing android namespace or versionName") from exc
            new_index = len(strings)
            style_start = old_header + old_count * 4
            style_offsets_existing = list(struct.unpack_from(f"<{style_count}I", chunk, style_start)) if style_count else []

            # Keep any alignment bytes between the offset tables and string data.
            # String offsets are relative to the beginning of the string-data area,
            # so inserting one offset shifts strings_start by exactly four bytes.
            old_arrays_end = old_header + 4 * (old_count + style_count)
            if old_arrays_end > old_strings_start or old_strings_start > old_size:
                raise ValueError("Invalid string-pool offset table bounds")
            array_padding = chunk[old_arrays_end:old_strings_start]

            encoded_new_string = _encode_pool_string(new_value, utf8)
            new_raw = raw_strings + encoded_new_string
            new_raw += b"\0" * ((-len(new_raw)) % 4)

            new_strings_start = old_strings_start + 4
            new_styles_start = new_strings_start + len(new_raw) if old_styles_start else 0

            arrays = b"".join(struct.pack("<I", x) for x in offsets)
            arrays += struct.pack("<I", len(raw_strings))
            arrays += b"".join(struct.pack("<I", x) for x in style_offsets_existing)

            rebuilt_size = old_header + len(arrays) + len(array_padding) + len(new_raw) + len(raw_styles)
            header = struct.pack(
                "<HHIIIIII", 0x0001, old_header, rebuilt_size,
                old_count + 1, style_count, flags, new_strings_start, new_styles_start
            )
            rebuilt = header + chunk[28:old_header] + arrays + array_padding + new_raw + raw_styles
            if len(rebuilt) != rebuilt_size:
                raise ValueError(
                    f"String pool reconstruction size mismatch: "
                    f"header declares {rebuilt_size} bytes, constructed {len(rebuilt)} bytes"
                )
            rebuilt_chunks.append(rebuilt)
        elif c_kind == 0x0102:
            if strings is None or new_index is None:
                raise ValueError("Android binary XML string pool must precede manifest elements")
            if len(chunk) < 36:
                raise ValueError("Truncated manifest root element")
            ext = struct.unpack_from("<I", chunk, 2)[0]
            attr_start, attr_size, attr_count = struct.unpack_from("<HHH", chunk, 16 + 8)
            if attr_size != 20 or attr_start < 20 or 16 + attr_start + attr_size * attr_count > len(chunk):
                raise ValueError("Invalid manifest attribute table")
            mutable = bytearray(chunk)
            for index in range(attr_count):
                at = 16 + attr_start + index * attr_size
                namespace, name = struct.unpack_from("<II", mutable, at)
                if namespace == android_ns and name == attr_name:
                    if replaced:
                        raise ValueError("Manifest contains duplicate android:versionName attributes")
                    # Res_value: size=8, res0=0, type=TYPE_STRING, data=string index.
                    struct.pack_into("<I", mutable, at + 8, new_index)
                    struct.pack_into("<HBBI", mutable, at + 12, 8, 0, 0x03, new_index)
                    replaced += 1
            rebuilt_chunks.append(bytes(mutable))
        else:
            rebuilt_chunks.append(chunk)
        pos += c_size
    if strings is None:
        raise ValueError("Android binary XML has no string pool")
    if replaced != 1:
        raise ValueError("Could not locate exactly one android:versionName attribute")
    result = bytearray(data[:8] + b"".join(rebuilt_chunks))
    struct.pack_into("<I", result, 4, len(result))
    return bytes(result)


def _entry_hashes(apk: Path) -> dict[str, str]:
    hashes = {}
    with zipfile.ZipFile(apk, "r") as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError(f"{apk.name} contains duplicate ZIP entries")
        if "AndroidManifest.xml" not in names:
            raise ValueError(f"{apk.name} has no AndroidManifest.xml")
        bad = archive.testzip()
        if bad:
            raise ValueError(f"Corrupt APK entry: {bad}")
        for name in names:
            upper = name.upper()
            if name.endswith("/") or name in ("AndroidManifest.xml", "stamp-cert-sha256") or (
                upper.startswith("META-INF/") and upper.endswith((".RSA", ".DSA", ".EC", ".SF", ".MF"))
            ):
                continue
            hashes[name] = hashlib.sha256(archive.read(name)).hexdigest()
    return hashes


def save_snapshot(apk: Path, destination: Path) -> dict:
    metadata = read_metadata(apk)
    snapshot = {"metadata": metadata, "entries": _entry_hashes(apk)}
    destination.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return snapshot


def set_version_name(apk: Path, new_value: str) -> None:
    if not new_value or "\n" in new_value or "\r" in new_value:
        raise ValueError("versionName must be a non-empty single-line string")
    temporary = apk.with_name(apk.name + ".versionname.tmp")
    try:
        with zipfile.ZipFile(apk, "r") as source:
            if source.namelist().count("AndroidManifest.xml") != 1:
                raise ValueError("APK must contain exactly one AndroidManifest.xml")
            manifest = _replace_manifest_version_name(source.read("AndroidManifest.xml"), new_value)
            with zipfile.ZipFile(temporary, "w") as target:
                target.comment = source.comment
                for entry in source.infolist():
                    payload = manifest if entry.filename == "AndroidManifest.xml" else source.read(entry)
                    target.writestr(entry, payload)
        os.replace(temporary, apk)
    finally:
        temporary.unlink(missing_ok=True)
