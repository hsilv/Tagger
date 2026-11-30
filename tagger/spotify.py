"""Minimal Spotify Web API client (Client Credentials flow)."""
import time

import httpx

TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"


class SpotifyError(Exception):
    pass


class Spotify:
    def __init__(self) -> None:
        self._creds: tuple[str, str] | None = None
        self._token: str | None = None
        self._expires = 0.0
        self._http = httpx.Client(timeout=15)

    def set_credentials(self, client_id: str, client_secret: str) -> None:
        if (client_id, client_secret) != self._creds:
            self._creds = (client_id, client_secret)
            self._token = None

    def _get_token(self) -> str:
        if not self._creds or not all(self._creds):
            raise SpotifyError("Faltan las credenciales de Spotify (Client ID / Client Secret).")
        if self._token and time.time() < self._expires - 60:
            return self._token
        r = self._http.post(TOKEN_URL, data={"grant_type": "client_credentials"}, auth=self._creds)
        if r.status_code != 200:
            raise SpotifyError(f"Spotify rechazó las credenciales ({r.status_code}): {r.text[:200]}")
        data = r.json()
        self._token = data["access_token"]
        self._expires = time.time() + data.get("expires_in", 3600)
        return self._token

    def _get(self, path: str, **params) -> dict:
        r = self._http.get(f"{API}{path}", params=params,
                           headers={"Authorization": f"Bearer {self._get_token()}"})
        if r.status_code == 401:  # token revoked/expired early: retry once
            self._token = None
            r = self._http.get(f"{API}{path}", params=params,
                               headers={"Authorization": f"Bearer {self._get_token()}"})
        if r.status_code != 200:
            raise SpotifyError(f"Error de Spotify ({r.status_code}) en {path}: {r.text[:200]}")
        return r.json()

    def search(self, query: str, limit: int = 10) -> list[dict]:
        items = self._get("/search", q=query, type="track", limit=limit)["tracks"]["items"]
        return [_summary(t) for t in items if t]

    def track_tags(self, track_id: str) -> dict:
        """Full tag set for a track, including album label and artist genres when available."""
        t = self._get(f"/tracks/{track_id}")
        album = t["album"]
        tags = {
            "title": t["name"],
            "artist": ", ".join(a["name"] for a in t["artists"]),
            "album": album["name"],
            "albumartist": ", ".join(a["name"] for a in album.get("artists", [])),
            "date": album.get("release_date", ""),
            "tracknumber": str(t.get("track_number") or ""),
            "discnumber": str(t.get("disc_number") or ""),
            "isrc": (t.get("external_ids") or {}).get("isrc", ""),
            "label": "",
            "genre": "",
        }
        # Label and genres live on other endpoints; they are optional extras, so failures are tolerated.
        try:
            tags["label"] = self._get(f"/albums/{album['id']}").get("label") or ""
        except SpotifyError:
            pass
        try:
            genres = self._get(f"/artists/{t['artists'][0]['id']}").get("genres") or []
            tags["genre"] = ", ".join(g.title() for g in genres[:3])
        except (SpotifyError, IndexError):
            pass
        return {"tags": tags, "cover_url": _best_image(album)}


def _best_image(album: dict) -> str:
    images = album.get("images") or []
    return max(images, key=lambda i: i.get("width") or 0)["url"] if images else ""


def _summary(t: dict) -> dict:
    images = t["album"].get("images") or []
    return {
        "id": t["id"],
        "title": t["name"],
        "artist": ", ".join(a["name"] for a in t["artists"]),
        "album": t["album"]["name"],
        "date": t["album"].get("release_date", ""),
        "duration_ms": t.get("duration_ms"),
        "thumb": min(images, key=lambda i: i.get("width") or 0)["url"] if images else "",
    }
