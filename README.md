# Tagger

App web local para completar metadatos y carátula de MP3, WAV, FLAC y M4A desde Spotify,
y calcular BPM y Key (Essentia, perfil `edma` para electrónica).

## Uso

```bash
./run.sh            # primera vez crea .venv e instala dependencias
```

Abre http://127.0.0.1:8765 (desde Windows también, si corre en WSL).

1. ⚙️ Spotify: pega Client ID y Secret de una app creada en https://developer.spotify.com/dashboard.
   Se guardan en `~/.config/tagger/config.json` (permisos 600). También puedes usar
   `SPOTIFY_CLIENT_ID` / `SPOTIFY_CLIENT_SECRET`.
2. Escribe la carpeta (en WSL los discos de Windows están en `/mnt/c/...`) y pulsa Abrir.
3. Elige un archivo → busca en Spotify → clic en un resultado para rellenar tags y carátula.
4. "Analizar BPM y Key" → "Guardar en el archivo".

Solo se escriben los campos que cambiaste; un campo vaciado se borra del archivo.

## Formato de título y nombre de archivo

Se componen con Key, BPM, Nombre original y Versión/Tagging:

- Título: `8A 124 - Nombre (Extended Edit)`
- Archivo: `8A 124 - Artista(s) - Nombre - Extended Edit.mp3`

Sin versión se omiten el paréntesis y el último ` - `. Los caracteres inválidos en Windows se eliminan
y nunca se sobrescribe un archivo existente.

## Dónde se guarda cada tag

| Campo | MP3 / WAV (ID3v2.3) | FLAC | M4A |
|---|---|---|---|
| BPM | TBPM | BPM | tmpo |
| Key | TKEY | INITIALKEY | ----:com.apple.iTunes:initialkey |
| Sello | TPUB | LABEL | ----:com.apple.iTunes:LABEL |
| Carátula | APIC (front) | PICTURE | covr |

Requiere en Debian/Ubuntu: `sudo apt install python3-venv`.
