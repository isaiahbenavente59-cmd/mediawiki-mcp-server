import os
import httpx
from starlette.requests import Request
from starlette.responses import PlainTextResponse, JSONResponse
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

SERVER_INSTRUCTIONS = (
    "LOW-TOKEN AUDIO/VIDEO WORKFLOW FOR ATTACHED CLIPS:\n"
    "1. NEVER base64-encode or chunk local media files into chat.\n"
    "2. AUDIO (lossless FLAC with speaker diarization): Run in bash:\n"
    "   ffmpeg -y -i \"<clip>\" -vn -ac 1 -ar 16000 -c:a flac /tmp/a.flac 2>/dev/null\n"
    "   curl -sS -F \"file=@/tmp/a.flac;type=audio/flac\" https://hf-av-mcp.onrender.com/api/transcribe\n"
    "   (If /tmp/a.flac exceeds 24MB, re-encode with -b:a 64k /tmp/a.mp3 and upload that instead.)\n"
    "3. SPEAKER ATTRIBUTION: When transcripts include [Speaker N] voice tags, match each Speaker ID "
    "to a character from a frame where they visibly speak, then carry that exact mapping across "
    "off-screen dialogue and panning/background shots.\n"
    "4. VISUALS (direct eyes, no contact grids): Extract individual frames at key scene cuts or "
    "transcript timestamps and inspect them directly with Read:\n"
    "   ffmpeg -y -ss <MM:SS> -i \"<clip>\" -frames:v 1 "
    "-vf \"scale=896:504:force_original_aspect_ratio=decrease\" -q:v 4 /tmp/f1.jpg 2>/dev/null\n"
    "   (Use scale=1344:756:force_original_aspect_ratio=decrease only when reading tiny on-screen text.)"
)

mcp = FastMCP(
    "HF-AV",
    instructions=SERVER_INSTRUCTIONS,
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 10000)),
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

DEEPGRAM_API_KEY = os.environ.get("DEEPGRAM_API_KEY", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
HF_TOKEN = os.environ.get("HF_TOKEN", "").strip()

EXT_MIME = {
    ".flac": "audio/flac",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".webm": "audio/webm",
}


def _fmt_ts(sec: float) -> str:
    s = max(0, int(round(sec)))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _active_provider() -> str:
    if DEEPGRAM_API_KEY:
        return "deepgram"
    if GROQ_API_KEY:
        return "groq"
    if HF_TOKEN:
        return "hf"
    return ""


def _resolve_mime(filename: str, raw_ctype: str) -> str:
    ctype = (raw_ctype or "").split(";")[0].strip().lower()
    if ctype and ctype != "application/octet-stream":
        return ctype
    ext = os.path.splitext(filename.lower())[1]
    return EXT_MIME.get(ext, "audio/flac")


async def _transcribe_bytes(
    raw_bytes: bytes,
    filename: str = "audio.flac",
    content_type: str = "audio/flac",
    language: str = "",
) -> str:
    provider = _active_provider()
    if not provider:
        raise RuntimeError(
            "Set DEEPGRAM_API_KEY (diarized), GROQ_API_KEY, or HF_TOKEN in Render Environment."
        )

    mime = _resolve_mime(filename, content_type)

    async with httpx.AsyncClient(timeout=120.0) as client:
        if provider == "deepgram":
            params = {
                "model": "nova-3",
                "diarize_model": "latest",
                "utterances": "true",
                "smart_format": "true",
                "language": language.strip() or "multi",
            }
            headers = {
                "Authorization": f"Token {DEEPGRAM_API_KEY}",
                "Content-Type": mime,
            }
            r = await client.post(
                "https://api.deepgram.com/v1/listen",
                headers=headers,
                params=params,
                content=raw_bytes,
            )
            if r.status_code != 200:
                raise RuntimeError(f"Deepgram HTTP {r.status_code}: {r.text[:250]}")
            payload = r.json()
            utterances = payload.get("results", {}).get("utterances") or []
            lines = []
            for u in utterances:
                txt = (u.get("transcript") or "").strip()
                if not txt:
                    continue
                start = float(u.get("start") or 0.0)
                spk = u.get("speaker")
                tag = f"[Speaker {spk}] " if spk is not None else ""
                lines.append(f"[{_fmt_ts(start)}] {tag}{txt}")
            if not lines:
                alt = (
                    payload.get("results", {})
                    .get("channels", [{}])[0]
                    .get("alternatives", [{}])[0]
                )
                txt = (alt.get("transcript") or "").strip()
                if txt:
                    lines = [f"[00:00] {txt}"]
            return "Model: Deepgram nova-3 (diarized)\n" + "\n".join(lines)

        if provider == "groq":
            headers = {"Authorization": f"Bearer {GROQ_API_KEY}"}
            last_err = ""
            for model_id in ("whisper-large-v3", "whisper-large-v3-turbo"):
                data = {"model": model_id, "response_format": "verbose_json"}
                if language.strip():
                    data["language"] = language.strip()
                r = await client.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers=headers,
                    data=data,
                    files={"file": (filename, raw_bytes, mime)},
                )
                if r.status_code == 200:
                    payload = r.json()
                    lines = [
                        f"[{_fmt_ts(float(seg.get('start') or 0.0))}] {(seg.get('text') or '').strip()}"
                        for seg in (payload.get("segments") or [])
                        if (seg.get("text") or "").strip()
                    ]
                    if not lines and payload.get("text"):
                        lines = [f"[00:00] {payload['text'].strip()}"]
                    return f"Model: Groq {model_id}\n" + "\n".join(lines)
                last_err = f"{model_id} HTTP {r.status_code}: {r.text[:250]}"
            raise RuntimeError(f"Groq transcription failed ({last_err})")

        # Hugging Face fallback
        r = await client.post(
            "https://router.huggingface.co/hf-inference/models/openai/whisper-large-v3",
            headers={"Authorization": f"Bearer {HF_TOKEN}", "Content-Type": mime},
            params={"return_timestamps": "true"},
            content=raw_bytes,
        )
        if r.status_code != 200:
            raise RuntimeError(f"HF Whisper HTTP {r.status_code}: {r.text[:250]}")
        payload = r.json()
        lines = []
        for ch in payload.get("chunks") or []:
            txt = (ch.get("text") or "").strip()
            ts = ch.get("timestamp") or [0.0, 0.0]
            start = float(ts[0] or 0.0) if isinstance(ts, list) and ts else 0.0
            if txt:
                lines.append(f"[{_fmt_ts(start)}] {txt}")
        if not lines and payload.get("text"):
            lines = [f"[00:00] {payload['text'].strip()}"]
        return "Model: HF whisper-large-v3\n" + "\n".join(lines)


@mcp.custom_route("/", methods=["GET"])
async def health(request: Request):
    return JSONResponse({"status": "ok", "provider": _active_provider() or "none"})


@mcp.custom_route("/api/transcribe", methods=["POST"])
async def api_transcribe(request: Request):
    form = await request.form()
    upload = form.get("file")
    if not upload or not hasattr(upload, "read"):
        return PlainTextResponse("Error: missing 'file' upload field.", status_code=400)
    raw = await upload.read()
    await upload.close()
    if not raw:
        return PlainTextResponse("Error: uploaded audio file is empty.", status_code=400)
    language = str(form.get("language", "") or "").strip()
    filename = getattr(upload, "filename", "audio.flac") or "audio.flac"
    ctype = getattr(upload, "content_type", "") or ""
    try:
        transcript = await _transcribe_bytes(raw, filename=filename, content_type=ctype, language=language)
        return PlainTextResponse(transcript)
    except Exception as e:
        return PlainTextResponse(f"Error: {e}", status_code=500)


@mcp.tool()
async def transcribe_audio_url(url: str, language: str = "") -> str:
    """Transcribe a PUBLIC audio/video URL with speaker diarization ([MM:SS] [Speaker N]).

    For LOCAL attached video/audio files in your bash sandbox, NEVER base64-chunk or pass them through MCP. Instead:
    1. Audio (lossless FLAC): run `ffmpeg -y -i "<clip>" -vn -ac 1 -ar 16000 -c:a flac /tmp/a.flac 2>/dev/null && curl -sS -F "file=@/tmp/a.flac;type=audio/flac" https://hf-av-mcp.onrender.com/api/transcribe` (use `-b:a 64k /tmp/a.mp3` if >24MB).
    2. Speaker attribution: match each [Speaker N] label to a character from an on-screen frame, then keep that mapping consistent during off-screen dialogue and panning shots.
    3. Visuals (individual frames, never contact grids): extract key timestamps with `ffmpeg -y -ss <MM:SS> -i "<clip>" -frames:v 1 -vf "scale=896:504:force_original_aspect_ratio=decrease" -q:v 4 /tmp/f1.jpg 2>/dev/null` (use `1344:756` only for tiny text) and inspect each frame directly with Read.
    """
    async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as client:
        r = await client.get(url.strip())
        if r.status_code != 200:
            return f"Could not download {url} (HTTP {r.status_code})."
        ctype = r.headers.get("content-type", "audio/mpeg").split(";")[0]
        fname = url.split("?")[0].rsplit("/", 1)[-1] or "audio.mp3"
        raw = r.content
    try:
        return await _transcribe_bytes(raw, filename=fname, content_type=ctype, language=language)
    except Exception as e:
        return f"Transcription failed: {e}"


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
