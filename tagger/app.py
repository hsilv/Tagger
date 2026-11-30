"""Tagger web app: Spotify metadata + cover, BPM/key analysis, tag writing."""
import base64
import re
import subprocess
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import analysis, config, picker, tags
from .spotify import Spotify, SpotifyError

STATIC = Path(__file__).parent / "static"

app = FastAPI(title="Tagger")
spotify = Spotify()


def _spotify() -> Spotify:
    cfg = config.load()
    spotify.set_credentials(cfg["client_id"], cfg["client_secret"])
    return spotify


def _audio_path(path: str) -> Path:
    p = Path(path).expanduser()
    if p.suffix.lower() not in tags.EXTENSIONS or not p.is_file():
        raise HTTPException(404, f"Archivo de audio no encontrado: {path}")
    return p


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


# ---------------------------------------------------------------- settings
class Settings(BaseModel):
    client_id: str | None = None
    client_secret: str | None = None
    key_notation: str | None = None


@app.get("/api/settings")
def get_settings():
    cfg = config.load()
    return {"client_id": cfg["client_id"], "has_secret": bool(cfg["client_secret"]),
            "key_notation": cfg["key_notation"]}


@app.post("/api/settings")
def set_settings(s: Settings):
    cfg = config.load()
    if s.key_notation is not None:
        if s.key_notation not in config.KEY_NOTATIONS:
            raise HTTPException(400, "Notación de key inválida")
        cfg["key_notation"] = s.key_notation
    if s.client_id is not None:
        cfg["client_id"] = s.client_id.strip()
    if s.client_secret:  # empty means "keep the stored secret"
        cfg["client_secret"] = s.client_secret.strip()
    config.save(cfg)
    return get_settings()


@app.post("/api/settings/test")
def test_settings():
    try:
        _spotify().search("test", limit=1)
    except SpotifyError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


# ---------------------------------------------------------------- files
class PickBody(BaseModel):
    initial: str = ""


@app.post("/api/pick-folder")
def pick_folder(body: PickBody):
    # Sync endpoint: runs in the threadpool while the native dialog is open.
    try:
        return {"dir": picker.pick_folder(body.initial)}
    except picker.PickerUnavailable as e:
        raise HTTPException(501, str(e))
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "El selector de carpetas se cerró por tiempo de espera")


@app.get("/api/files")
def list_files(dir: str):
    d = Path(dir).expanduser()
    if not d.is_dir():
        raise HTTPException(404, f"Carpeta no encontrada: {dir}")
    out = []
    for p in sorted(d.iterdir(), key=lambda p: p.name.lower()):
        if p.suffix.lower() not in tags.EXTENSIONS or not p.is_file():
            continue
        try:
            values, cover = tags.read(p)
            out.append({"path": str(p), "name": p.name, "tags": values, "has_cover": cover is not None,
                        "mtime": p.stat().st_mtime_ns})
        except Exception as e:  # unreadable/corrupt file: list it with the error instead of failing the folder
            out.append({"path": str(p), "name": p.name, "error": str(e)})
    return out


@app.get("/api/file")
def read_file(path: str):
    p = _audio_path(path)
    values, cover = tags.read(p)
    return {"path": str(p), "name": p.name, "tags": values, "has_cover": cover is not None,
                        "mtime": p.stat().st_mtime_ns}


@app.get("/api/file/cover")
def read_cover(path: str):
    _, cover = tags.read(_audio_path(path))
    if cover is None:
        raise HTTPException(404, "Sin carátula")
    # Callers put the file's mtime in the URL, so a cached cover is never stale.
    return Response(cover, media_type=tags._image_mime(cover), headers={"Cache-Control": "private, max-age=86400"})


AUDIO_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".flac": "audio/flac", ".m4a": "audio/mp4"}


@app.get("/api/file/audio")
def read_audio(path: str):
    p = _audio_path(path)
    # FileResponse handles Range requests, so the player can seek without downloading the whole file.
    return FileResponse(p, media_type=AUDIO_TYPES[p.suffix.lower()], headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- spotify
@app.get("/api/spotify/search")
def spotify_search(q: str):
    try:
        return _spotify().search(q)
    except SpotifyError as e:
        raise HTTPException(400, str(e))


@app.get("/api/spotify/track/{track_id}")
def spotify_track(track_id: str):
    if not re.fullmatch(r"[A-Za-z0-9]{22}", track_id):  # Spotify IDs are 22-char base62
        raise HTTPException(400, "ID de canción de Spotify inválido")
    try:
        return _spotify().track_tags(track_id)
    except SpotifyError as e:
        raise HTTPException(400, str(e))


# ---------------------------------------------------------------- analysis & save
class PathBody(BaseModel):
    path: str


@app.post("/api/analyze")
def analyze(body: PathBody):
    try:
        return analysis.analyze(_audio_path(body.path))
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, f"No se pudo analizar: {e}")


class SaveBody(BaseModel):
    path: str
    tags: dict[str, str]
    cover_base64: str | None = None   # cover image bytes (from Spotify or uploaded), base64
    filename: str | None = None       # new file name (same folder); extension is kept from the original


_INVALID_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _target_path(p: Path, filename: str) -> Path:
    """Sanitized rename target in the same folder; Windows-safe since files often live on /mnt/c."""
    stem = Path(filename).stem if Path(filename).suffix.lower() == p.suffix.lower() else filename
    stem = re.sub(r"\s+", " ", _INVALID_NAME_CHARS.sub("", stem)).strip(" .")
    if not stem:
        raise HTTPException(400, "Nombre de archivo vacío")
    target = p.with_name(stem[:200] + p.suffix)
    if target != p and target.exists() and not target.samefile(p):
        raise HTTPException(409, f"Ya existe un archivo llamado {target.name}")
    return target


@app.post("/api/save")
def save(body: SaveBody):
    p = _audio_path(body.path)
    target = _target_path(p, body.filename) if body.filename else p
    # Saving is purely local file editing: the browser fetches remote covers and sends the bytes.
    cover = None
    if body.cover_base64:
        try:
            cover = base64.b64decode(body.cover_base64, validate=True)
        except ValueError:
            raise HTTPException(400, "Carátula inválida") from None
    if cover is not None and not (cover.startswith(b"\xff\xd8") or cover.startswith(b"\x89PNG")):
        raise HTTPException(400, "La carátula debe ser JPEG o PNG")
    try:
        tags.write(p, body.tags, cover, dest=target)
    except tags.TagError as e:
        raise HTTPException(400, str(e))
    return read_file(str(target))


def main():
    import argparse
    import uvicorn

    ap = argparse.ArgumentParser(description="Tagger web app")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    print(f"Tagger en http://127.0.0.1:{args.port}")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
