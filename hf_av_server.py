import asyncio
import os
import httpx
from starlette.requests import Request
from starlette.responses import PlainTextResponse, JSONResponse
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

SERVER_INSTRUCTIONS = (
    "LOW-TOKEN MULTIMODAL AUDIO/VIDEO WORKFLOW FOR ATTACHED CLIPS:\n"
    "1. NEVER base64-encode or chunk local media files into chat.\n"
    "2. ACCURATE SPEAKER-ATTRIBUTED ANALYSIS (sends compact 480p video+audio so the server "
    "sees lip sync, cuts, and voices together): Run in bash:\n"
    "   ffmpeg -y -i \"<clip>\" -vf \"scale=-2:480\" -c:v libx264 -preset veryfast -crf 28 "
    "-c:a aac -b:a 96k -ac 1 -movflags +faststart /tmp/clip480.mp4 2>/dev/null\n"
    "   curl -sS -F \"file=@/tmp/clip480.mp4;type=video/mp4\" "
    "-F \"context=<optional known character names or scene context>\" "
    "https://hf-av-mcp.onrender.com/api/transcribe\n"
    "   (For audio-only files, extract FLAC with `-vn -ac 1 -ar 16000 -c:a flac /tmp/a.flac` and upload that.)\n"
    "3. VISUALS FOR CLAUDE (direct eyes, no contact grids): Extract individual full-clarity frames "
    "from the ORIGINAL clip at key timestamps returned in step 2 and inspect them directly with Read:\n"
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

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
DEEPGRAM_API_KEY = os.environ.get("DEEPGRAM_API_KEY", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
HF_TOKEN = os.environ.get("HF_TOKEN", "").strip()

GEMINI_MODELS = ("gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite")

EXT_MIME = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".m4v": "video/mp4",
    ".avi": "video/x-msvideo",
    ".flac": "audio/flac",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
}


def _fmt_ts(sec: float) -> str:
    s = max(0, int(round(sec)))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _active_provider() -> str:
    if GEMINI_API_KEY:
        return "gemini"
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
    return EXT_MIME.get(ext, "video/mp4")


def _build_gemini_prompt(language: str = "", context: str = "") -> str:
    parts = [
        "Watch the video and listen to the audio carefully to produce an accurate, verbatim, "
        "speaker-attributed transcript for fiction/script analysis.",
        "Rules:",
        "1. First output a brief 'CAST / VOICE KEY' listing each speaking character with a short "
        "visual + vocal identifier (use known names if recognizable or provided in Context).",
        "2. Then output every spoken line chronologically in this exact format:\n"
        "   [MM:SS] Speaker Name (on-screen/off-screen, vocal tone/delivery): \"Exact verbatim dialogue\"",
        "3. Use BOTH visual cues (lip movement, framing, character gestures) AND consistent voice "
        "timbre to keep speaker attribution accurate during off-screen lines, voiceovers, "
        "panning/background shots, and rapid back-and-forth exchanges.",
        "4. Never merge two different speakers into one line. If two characters overlap, split "
        "them onto consecutive timestamped lines and note '(overlapping)'.",
        "5. Note brief non-verbal audio beats inline only when story-relevant (e.g., sighs, laughs, "
        "gunshots, impacts, sudden music cuts).",
    ]
    if language.strip():
        parts.append(f"6. Primary spoken language hint: {language.strip()} (transcribe verbatim).")
    if context.strip():
        parts.append(f"Context / Known Characters:\n{context.strip()}")
    return "\n".join(parts)


async def _analyze_with_gemini(
    raw_bytes: bytes,
    filename: str,
    mime: str,
    language: str = "",
    context: str = "",
) -> str:
    base_url = "https://generativelanguage.googleapis.com"
    file_name = ""

    async with httpx.AsyncClient(timeout=180.0) as client:
        try:
            # 1. Start resumable upload to Gemini Files API
            start_resp = await client.post(
                f"{base_url}/upload/v1beta/files",
                headers={
                    "x-goog-api-key": GEMINI_API_KEY,
                    "X-Goog-Upload-Protocol": "resumable",
                    "X-Goog-Upload-Command": "start",
                    "X-Goog-Upload-Header-Content-Length": str(len(raw_bytes)),
                    "X-Goog-Upload-Header-Content-Type": mime,
                    "Content-Type": "application/json",
                },
                json={"file": {"display_name": filename}},
            )
            if start_resp.status_code != 200:
                raise RuntimeError(
                    f"Gemini upload init HTTP {start_resp.status_code}: {start_resp.text[:250]}"
                )
            upload_url = start_resp.headers.get("x-goog-upload-url")
            if not upload_url:
                raise RuntimeError("Gemini upload init missing x-goog-upload-url header.")

            # 2. Upload media bytes and finalize
            up_resp = await client.post(
                upload_url,
                headers={
                    "Content-Length": str(len(raw_bytes)),
                    "X-Goog-Upload-Offset": "0",
                    "X-Goog-Upload-Command": "upload, finalize",
                },
                content=raw_bytes,
            )
            if up_resp.status_code != 200:
                raise RuntimeError(
                    f"Gemini upload HTTP {up_resp.status_code}: {up_resp.text[:250]}"
                )
            up_json = up_resp.json()
            f_obj = up_json.get("file") or up_json
            file_name = f_obj.get("name", "")
            file_uri = f_obj.get("uri", "")
            state = f_obj.get("state", "ACTIVE")
            if not file_uri:
                raise RuntimeError(f"Gemini upload returned no file URI: {up_resp.text[:250]}")

            # 3. Poll until video finishes processing
            for _ in range(45):
                if state == "ACTIVE":
                    break
                if state == "FAILED":
                    raise RuntimeError("Gemini Files API failed to process this media file.")
                await asyncio.sleep(2.0)
                poll = await client.get(
                    f"{base_url}/v1beta/{file_name}",
                    headers={"x-goog-api-key": GEMINI_API_KEY},
                )
                if poll.status_code != 200:
                    raise RuntimeError(
                        f"Gemini file status HTTP {poll.status_code}: {poll.text[:250]}"
                    )
                state = poll.json().get("state", "")
            if state != "ACTIVE":
                raise RuntimeError(f"Gemini file processing timed out (last state: {state}).")

            # 4. Run multimodal analysis (video/audio part first, prompt second)
            prompt = _build_gemini_prompt(language=language, context=context)
            req_body = {
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"file_data": {"file_uri": file_uri, "mime_type": mime}},
                            {"text": prompt},
                        ],
                    }
                ],
                "generationConfig": {"temperature": 0.1},
            }

            last_err = ""
            for model_id in GEMINI_MODELS:
                gen = await client.post(
                    f"{base_url}/v1beta/models/{model_id}:generateContent",
                    headers={
                        "x-goog-api-key": GEMINI_API_KEY,
                        "Content-Type": "application/json",
                    },
                    json=req_body,
                )
                if gen.status_code == 200:
                    data = gen.json()
                    cands = data.get("candidates") or []
                    if cands:
                        parts_out = (cands[0].get("content") or {}).get("parts") or []
                        text = "".join(p.get("text", "") for p in parts_out).strip()
                        if text:
                            return f"Model: Gemini {model_id} (multimodal video+audio)\n\n{text}"
                        reason = cands[0].get("finishReason", "EMPTY")
                        raise RuntimeError(f"Gemini {model_id} returned empty output ({reason}).")
                    block = (data.get("promptFeedback") or {}).get("blockReason", "UNKNOWN")
                    raise RuntimeError(f"Gemini {model_id} blocked or returned no candidates ({block}).")
                last_err = f"{model_id} HTTP {gen.status_code}: {gen.text[:250]}"
                if gen.status_code not in (404, 429, 500, 503):
                    break
            raise RuntimeError(f"Gemini analysis failed ({last_err})")
        finally:
            if file_name:
                try:
                    await client.delete(
                        f"{base_url}/v1beta/{file_name}",
                        headers={"x-goog-api-key": GEMINI_API_KEY},
                    )
                except Exception:
                    pass


async def _transcribe_bytes(
    raw_bytes: bytes,
    filename: str = "clip.mp4",
    content_type: str = "",
    language: str = "",
    context: str = "",
) -> str:
    provider = _active_provider()
    if not provider:
        raise RuntimeError(
            "Set GEMINI_API_KEY (recommended, native video+audio), DEEPGRAM_API_KEY, "
            "GROQ_API_KEY, or HF_TOKEN in Render Environment."
        )

    mime = _resolve_mime(filename, content_type)

    if provider == "gemini":
        return await _analyze_with_gemini(
            raw_bytes, filename=filename, mime=mime, language=language, context=context
        )

    async with httpx.AsyncClient(timeout=120.0) as client:
        if provider == "deepgram":
            params = {
                "model": "nova-3",
                "diarize_model": "latest",
                "utterances": "true",
                "smart_format": "true",
                "language": language.strip() or "multi",
            }
            r = await client.post(
                "https://api.deepgram.com/v1/listen",
                headers={"Authorization": f"Token {DEEPGRAM_API_KEY}", "Content-Type": mime},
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
                    return f"Model: Groq {model_id}\n" + "\n".join(lines)
                last_err = f"{model_id} HTTP {r.status_code}: {r.text[:250]}"
            raise RuntimeError(f"Groq transcription failed ({last_err})")

        r = await client.post(
            "https://router.huggingface.co/hf-inference/models/openai/whisper-large-v3",
            headers={"Authorization": f"Bearer {HF_TOKEN}", "Content-Type": mime},
            params={"return_timestamps": "true"},
            content=raw_bytes,
        )
        if r.status_code != 200:
            raise RuntimeError(f"HF Whisper HTTP {r.status_code}: {r.text[:250]}")
        payload = r.json()
        lines = [
            f"[{_fmt_ts(float((ch.get('timestamp') or [0.0])[0] or 0.0))}] {(ch.get('text') or '').strip()}"
            for ch in (payload.get("chunks") or [])
            if (ch.get("text") or "").strip()
        ]
        return "Model: HF whisper-large-v3\n" + "\n".join(lines)


@mcp.custom_route("/", methods=["GET"])
async def health(request: Request):
    return JSONResponse({"status": "ok", "provider": _active_provider() or "none"})


async def _handle_upload(request: Request):
    form = await request.form()
    upload = form.get("file")
    if not upload or not hasattr(upload, "read"):
        return PlainTextResponse("Error: missing 'file' upload field.", status_code=400)
    raw = await upload.read()
    await upload.close()
    if not raw:
        return PlainTextResponse("Error: uploaded media file is empty.", status_code=400)
    language = str(form.get("language", "") or "").strip()
    context = str(form.get("context", "") or "").strip()
    filename = getattr(upload, "filename", "clip.mp4") or "clip.mp4"
    ctype = getattr(upload, "content_type", "") or ""
    try:
        result = await _transcribe_bytes(
            raw, filename=filename, content_type=ctype, language=language, context=context
        )
        return PlainTextResponse(result)
    except Exception as e:
        return PlainTextResponse(f"Error: {e}", status_code=500)


@mcp.custom_route("/api/transcribe", methods=["POST"])
async def api_transcribe(request: Request):
    return await _handle_upload(request)


@mcp.custom_route("/api/analyze", methods=["POST"])
async def api_analyze(request: Request):
    return await _handle_upload(request)


@mcp.tool()
async def transcribe_audio_url(url: str, language: str = "", context: str = "") -> str:
    """Analyze a PUBLIC audio/video URL with multimodal speaker-attributed transcription.

    For LOCAL attached video/audio files in your bash sandbox, NEVER base64-chunk or pass them through MCP. Instead:
    1. Video+Audio analysis (compact 480p mp4 so the server sees lip sync, cuts, and voices together): run
       `ffmpeg -y -i "<clip>" -vf "scale=-2:480" -c:v libx264 -preset veryfast -crf 28 -c:a aac -b:a 96k -ac 1 -movflags +faststart /tmp/clip480.mp4 2>/dev/null && curl -sS -F "file=@/tmp/clip480.mp4;type=video/mp4" -F "context=<known character names>" https://hf-av-mcp.onrender.com/api/transcribe`
       (For audio-only files, extract FLAC with `-vn -ac 1 -ar 16000 -c:a flac /tmp/a.flac` instead.)
    2. Visuals for Claude (individual frames, never contact grids): extract key timestamps from the ORIGINAL clip with
       `ffmpeg -y -ss <MM:SS> -i "<clip>" -frames:v 1 -vf "scale=896:504:force_original_aspect_ratio=decrease" -q:v 4 /tmp/f1.jpg 2>/dev/null`
       (use `1344:756` only for tiny text) and inspect each frame directly with Read.
    """
    async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as client:
        r = await client.get(url.strip())
        if r.status_code != 200:
            return f"Could not download {url} (HTTP {r.status_code})."
        ctype = r.headers.get("content-type", "video/mp4").split(";")[0]
        fname = url.split("?")[0].rsplit("/", 1)[-1] or "clip.mp4"
        raw = r.content
    try:
        return await _transcribe_bytes(
            raw, filename=fname, content_type=ctype, language=language, context=context
        )
    except Exception as e:
        return f"Analysis failed: {e}"


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
