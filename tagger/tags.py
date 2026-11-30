"""Read/write a common tag set across MP3, WAV, FLAC and M4A.

Field semantics on write: a key with a non-empty value is set, a key with "" is removed,
a missing key is left untouched.
"""
import io
import os
import tempfile
from pathlib import Path

from mutagen import id3
from mutagen.flac import FLAC, Picture
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm
from mutagen.wave import WAVE

FIELDS = ("title", "artist", "album", "albumartist", "date", "tracknumber", "discnumber",
          "genre", "isrc", "label", "bpm", "key")
EXTENSIONS = {".mp3", ".wav", ".flac", ".m4a"}


class TagError(Exception):
    pass


def _check(path: Path) -> str:
    ext = path.suffix.lower()
    if ext not in EXTENSIONS:
        raise TagError(f"Formato no soportado: {ext}")
    if not path.is_file():
        raise TagError(f"No existe el archivo: {path}")
    return ext


def _image_mime(data: bytes) -> str:
    return "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"


# ---------------------------------------------------------------- ID3 (MP3, WAV)
ID3_FRAMES = {"title": "TIT2", "artist": "TPE1", "album": "TALB", "albumartist": "TPE2",
              "date": "TDRC", "tracknumber": "TRCK", "discnumber": "TPOS", "genre": "TCON",
              "isrc": "TSRC", "label": "TPUB", "bpm": "TBPM", "key": "TKEY"}


def _id3_file(src, ext: str):  # src: path or file object
    f = MP3(src) if ext == ".mp3" else WAVE(src)
    if f.tags is None:
        f.add_tags()
    return f


def _id3_read(tags: id3.ID3) -> tuple[dict, bytes | None]:
    out = {k: str(tags[fr].text[0]) if fr in tags and tags[fr].text else "" for k, fr in ID3_FRAMES.items()}
    pics = tags.getall("APIC")
    front = next((p for p in pics if p.type == 3), pics[0] if pics else None)
    return out, front.data if front else None


def _id3_write(tags: id3.ID3, values: dict, cover: bytes | None) -> None:
    for k, v in values.items():
        fr = ID3_FRAMES[k]
        tags.delall(fr)
        if v:
            tags.add(getattr(id3, fr)(encoding=3, text=[v]))
    if cover is not None:
        tags.delall("APIC")
        tags.add(id3.APIC(encoding=3, mime=_image_mime(cover), type=3, desc="Cover", data=cover))


# ---------------------------------------------------------------- FLAC
FLAC_KEYS = {"title": "TITLE", "artist": "ARTIST", "album": "ALBUM", "albumartist": "ALBUMARTIST",
             "date": "DATE", "tracknumber": "TRACKNUMBER", "discnumber": "DISCNUMBER", "genre": "GENRE",
             "isrc": "ISRC", "label": "LABEL", "bpm": "BPM", "key": "INITIALKEY"}


# ---------------------------------------------------------------- MP4 (M4A)
MP4_TEXT = {"title": "©nam", "artist": "©ART", "album": "©alb", "albumartist": "aART",
            "date": "©day", "genre": "©gen"}
MP4_FREEFORM = {"isrc": "----:com.apple.iTunes:ISRC", "label": "----:com.apple.iTunes:LABEL",
                "key": "----:com.apple.iTunes:initialkey"}
MP4_PAIRS = {"tracknumber": "trkn", "discnumber": "disk"}


def _mp4_read(tags) -> tuple[dict, bytes | None]:
    tags = tags or {}
    out = {k: str(tags[a][0]) if a in tags else "" for k, a in MP4_TEXT.items()}
    out |= {k: bytes(tags[a][0]).decode("utf-8", "replace") if a in tags else "" for k, a in MP4_FREEFORM.items()}
    out |= {k: str(tags[a][0][0]) if a in tags and tags[a][0][0] else "" for k, a in MP4_PAIRS.items()}
    out["bpm"] = str(tags["tmpo"][0]) if "tmpo" in tags else ""
    return out, bytes(tags["covr"][0]) if "covr" in tags else None


def _mp4_write(tags, values: dict, cover: bytes | None) -> None:
    def put(atom, value):
        if value is None:
            tags.pop(atom, None)
        else:
            tags[atom] = value

    for k, v in values.items():
        if k in MP4_TEXT:
            put(MP4_TEXT[k], [v] if v else None)
        elif k in MP4_FREEFORM:
            put(MP4_FREEFORM[k], [MP4FreeForm(v.encode())] if v else None)
        elif k in MP4_PAIRS:
            put(MP4_PAIRS[k], [(int(v), 0)] if v else None)
        elif k == "bpm":
            put("tmpo", [round(float(v))] if v else None)
    if cover is not None:
        fmt = MP4Cover.FORMAT_PNG if _image_mime(cover) == "image/png" else MP4Cover.FORMAT_JPEG
        tags["covr"] = [MP4Cover(cover, imageformat=fmt)]


# ---------------------------------------------------------------- public API
def read(path: Path) -> tuple[dict, bytes | None]:
    ext = _check(path)
    if ext in (".mp3", ".wav"):
        return _id3_read(_id3_file(path, ext).tags)
    if ext == ".flac":
        f = FLAC(path)
        out = {k: (f.get(v) or [""])[0] for k, v in FLAC_KEYS.items()}
        return out, f.pictures[0].data if f.pictures else None
    return _mp4_read(MP4(path).tags)


def write(path: Path, values: dict, cover: bytes | None = None, dest: Path | None = None) -> None:
    """Write tags (and cover) to path; if dest is given, the result is saved under that name instead."""
    ext = _check(path)
    values = {k: str(v).strip() for k, v in values.items() if k in FIELDS and v is not None}
    for k in ("tracknumber", "discnumber"):  # keep only the number part ("3/12" -> "3")
        if values.get(k):
            values[k] = values[k].split("/")[0].strip()
            if not values[k].isdigit():
                raise TagError(f"{k} debe ser un número")
    if values.get("bpm"):
        try:
            values["bpm"] = str(round(float(values["bpm"])))
        except ValueError:
            raise TagError("BPM debe ser un número") from None

    # Edit an in-memory copy, then write it out in one sequential pass and swap it in.
    # Editing in place on /mnt/<drive> (WSL drvfs) can stall for minutes when the new tag
    # outgrows the padding: mutagen then shifts the audio data via mmap, which drvfs handles badly.
    # This also keeps the original intact if anything fails.
    buf = io.BytesIO(path.read_bytes())
    if ext in (".mp3", ".wav"):
        f = _id3_file(buf, ext)
        _id3_write(f.tags, values, cover)
        buf.seek(0)
        f.save(buf, v2_version=3)  # ID3v2.3: best compatibility with Windows, Rekordbox, Serato
    elif ext == ".flac":
        f = FLAC(buf)
        for k, v in values.items():
            f.pop(FLAC_KEYS[k], None)
            if v:
                f[FLAC_KEYS[k]] = v
        if cover is not None:
            f.clear_pictures()
            pic = Picture()
            pic.type, pic.mime, pic.desc, pic.data = 3, _image_mime(cover), "Cover", cover
            f.add_picture(pic)
        buf.seek(0)
        f.save(buf)
    else:
        f = MP4(buf)
        if f.tags is None:
            f.add_tags()
        _mp4_write(f.tags, values, cover)
        buf.seek(0)
        f.save(buf)
    _replace(path, dest or path, buf.getvalue())


def _replace(src: Path, dest: Path, data: bytes) -> None:
    """Write data to a temp file beside dest, atomically move it to dest, then drop src if renamed."""
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".tagger-", suffix=dest.suffix)
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, src.stat().st_mode & 0o777)  # mkstemp creates 0600; keep the original's mode
        os.replace(tmp, dest)
    except OSError as e:
        if tmp:
            Path(tmp).unlink(missing_ok=True)
        raise TagError(f"No se pudo escribir el archivo (¿está abierto en otro programa?): {e}") from None
    # Case-only renames on Windows drives point to the same file: never delete it then.
    if dest != src and src.exists() and not src.samefile(dest):
        src.unlink()
