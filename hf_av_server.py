import asyncio
import base64
import json
import os
import re
import time
import httpx
from starlette.requests import Request
from starlette.responses import PlainTextResponse, JSONResponse
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

SERVER_VERSION = "v8"
GEMINI_HOST = "generativelanguage.googleapis.com"


def _https(host: str, path: str = "") -> str:
    clean_host = host.strip().strip("/")
    clean_path = path.strip().lstrip("/")
    base = "https" + "://" + clean_host
    return f"{base}/{clean_path}" if clean_path else base


SERVER_INSTRUCTIONS = (
    "AUDIO/VIDEO TRANSCRIPTION WORKFLOW:\n"
    "1. SKILL PRIORITY: If this workspace/project has a media or research skill (such as /fanfic-tools "
    "or a research skill) that wraps this endpoint, ALWAYS follow that skill and NEVER call curl or "
    "pull frames manually.\n"
    "2. STANDALONE CHATS ONLY (no project media skill loaded):\n"
    "   - NEVER base64-encode or chunk local media files into chat. Save transcripts to disk and reuse them.\n"
    "   - Fast audio transcript (provider=groq; 16 kHz mono FLAC, max 25 MB; do NOT send context to Groq):\n"
    "     ffmpeg -y -i \"<clip>\" -vn -ac 1 -ar 16000 -c:a flac /tmp/a.flac 2>/dev/null\n"
    "     curl -sS -F \"file=@/tmp/a.flac;type=audio/flac\" -F \"provider=groq\" -F \"format=json\" "
    + _https("hf-av-mcp.onrender.com", "api/transcribe")
    + "\n"
    "   - Multi-speaker video attribution (default provider=gemini; send full 2-5 min scenes in ONE call):\n"
    "     ffmpeg -y -i \"<clip>\" -vf \"scale=-2:480\" -c:v libx264 -preset veryfast -crf 28 "
    "-c:a aac -b:a 96k -ac 1 -movflags +faststart /tmp/clip480.mp4 2>/dev/null\n"
    "     curl -sS -F \"file=@/tmp/clip480.mp4;type=video/mp4\" -F \"format=json\" "
    "-F \"context=<known character names or scene context>\" "
    + _https("hf-av-mcp.onrender.com", "api/transcribe")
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

# Strong free-tier multimodal models only; flash-lite is opt-in via allow_lite=true
STRONG_GEMINI_MODELS = ("gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash")
LITE_GEMINI_MODELS = ("gemini-3.5-flash-lite",)
GROQ_MODELS = ("whisper-large-v3-turbo", "whisper-large-v3")

# Small clips (<3 MB) go inline; multi-minute clips upload ONCE via Files API for fast fallback reuse
INLINE_MAX_BYTES = 3 * 1024 * 1024
GROQ_MAX_BYTES = 25 * 1024 * 1024  # 25 MB free-tier direct upload cap
GEMINI_MIN_GAP_SEC = float(os.environ.get("GEMINI_MIN_GAP_SEC", "2.0"))
GEMINI_LOCK = asyncio.Lock()
_LAST_GEMINI_DONE = 0.0

HTTP_TIMEOUT = httpx.Timeout(connect=10.0, read=45.0, write=30.0, pool=10.0)
GEMINI_TIMEOUT = httpx.Timeout(connect=10.0, read=120.0, write=45.0, pool=10.0)
UPLOAD_TIMEOUT = httpx.Timeout(connect=15.0, read=60.0, write=90.0, pool=15.0)

MEDIA_RES_MAP = {
    "low": "MEDIA_RESOLUTION_LOW",
    "medium": "MEDIA_RESOLUTION_MEDIUM",
    "high": "MEDIA_RESOLUTION_HIGH",
    "default": "",
    "unspecified": "",
}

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


class RateLimitError(RuntimeError):
    """Raised when all allowed upstream models hit quota/rate limits (HTTP 429)."""


class UpstreamUnavailableError(RuntimeError):
    """Raised when upstream models are temporarily overloaded or timed out (HTTP 503)."""


def _fmt_exc(step: str, exc: Exception) -> str:
    msg = str(exc).strip()
    if msg:
        return f"{step}: {type(exc).__name__}: {msg}"
    if isinstance(exc, httpx.TimeoutException):
        return f"{step}: {type(exc).__name__} (upstream timed out)"
    return f"{step}: {type(exc).__name__} ({exc!r})"


def _fmt_ts(sec: float) -> str:
    s = max(0.0, float(sec))
    total_tenths = int(round(s * 10))
    tenths = total_tenths % 10
    whole = total_tenths // 10
    h, rem = divmod(whole, 3600)
    m, secs = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{secs:02d}.{tenths}"
    return f"{m:02d}:{secs:02d}.{tenths}"


def _available_providers() -> list[str]:
    avail = []
    if GEMINI_API_KEY:
        avail.append("gemini")
    if GROQ_API_KEY:
        avail.append("groq")
    if DEEPGRAM_API_KEY:
        avail.append("deepgram")
    if HF_TOKEN:
        avail.append("hf")
    return avail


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


def _resolve_provider(requested: str = "") -> str:
    req = (requested or "").strip().lower()
    if not req or req == "auto":
        provider = _active_provider()
        if not provider:
            raise RuntimeError(
                "Set GEMINI_API_KEY (recommended, native video+audio), GROQ_API_KEY, "
                "DEEPGRAM_API_KEY, or HF_TOKEN in Render Environment."
            )
        return provider

    valid = {"gemini": GEMINI_API_KEY, "groq": GROQ_API_KEY, "deepgram": DEEPGRAM_API_KEY, "hf": HF_TOKEN}
    if req not in valid:
        raise ValueError(
            f"Unknown provider '{req}'. Valid options: auto, gemini, groq, deepgram, hf."
        )
    if not valid[req]:
        avail = ", ".join(_available_providers()) or "none"
        raise ValueError(
            f"Provider '{req}' is not configured in Render Environment. Available: {avail}."
        )
    return req


def _resolve_mime(filename: str, raw_ctype: str) -> str:
    ctype = (raw_ctype or "").split(";")[0].strip().lower()
    if ctype and ctype != "application/octet-stream":
        return ctype
    ext = os.path.splitext(filename.lower())[1]
    return EXT_MIME.get(ext, "video/mp4")


def _looks_like_invalid_media(raw_bytes: bytes, mime: str) -> bool:
    if not (mime.startswith("video/") or mime.startswith("audio/")):
        return False
    if len(raw_bytes) < 64:
        return True
    sample = raw_bytes[:512]
    try:
        decoded = sample.decode("utf-8")
        if all(ch.isprintable() or ch in "\r\n\t" for ch in decoded):
            return True
    except UnicodeDecodeError:
        return False
    return False


def _extract_json(raw_text: str) -> dict | None:
    text = (raw_text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None
    return None


def _build_gemini_prompt(is_video: bool, language: str = "", context: str = "") -> str:
    if is_video:
        mode_header = (
            "Watch the video and listen to the audio carefully to produce an accurate, verbatim, "
            "speaker-attributed transcript for fiction/script analysis."
        )
        cast_rule = (
            "- cast: array of objects {\"name\": string, \"traits\": string} listing each speaking "
            "character with a concise visual + vocal identifier. ONLY use a proper character name "
            "if it is explicitly provided in Context or clearly spoken aloud in the clip. NEVER "
            "guess or recall character names from outside franchise knowledge—when unnamed, use a "
            "consistent visual/role label (e.g., 'Black-Haired Chief', 'Red-Haired Girl'), never a "
            "generic single word like 'MAN'."
        )
        line_rule = (
            "- lines: chronological array of spoken lines and story-relevant non-verbal audio beats, "
            "each as {\"ts\": \"MM:SS.t\", \"speaker\": string, \"presence\": "
            "\"on-screen\"|\"off-screen\"|\"inner-monologue\"|\"voiceover\"|\"sfx\", "
            "\"tone\": string, \"text\": string, \"overlapping\": boolean}."
        )
        presence_rule = (
            "- STRICT presence definitions (do not lump everything out of shot into voiceover):\n"
            "  * \"on-screen\": audible speech delivered by a character visible in frame.\n"
            "  * \"off-screen\": audible speech heard by other characters while the speaker is out of "
            "frame, behind a cutaway, or facing away during a panning/background shot.\n"
            "  * \"inner-monologue\": silent internal thoughts nobody else in the scene can hear "
            "(closed mouth, reverb/echo filter, or private mental commentary).\n"
            "  * \"voiceover\": external narration or retrospective commentary ONLY.\n"
            "  * \"sfx\": non-verbal story-relevant sound effects ONLY (explosions, impacts, gunshots, "
            "door slams, sudden music cuts). For every sfx entry, set \"speaker\": \"SFX\" and "
            "\"presence\": \"sfx\"—never log sound effects as spoken dialogue under a character's name."
        )
        cue_rule = (
            "Use BOTH visual cues (lip movement, framing, gestures) AND consistent voice timbre to "
            "keep speaker attribution accurate during off-screen lines, panning shots, and fast exchanges."
        )
    else:
        mode_header = (
            "Listen carefully to this AUDIO-ONLY recording (there is NO video track) to produce an "
            "accurate, verbatim, speaker-attributed transcript."
        )
        cast_rule = (
            "- cast: array of objects {\"name\": string, \"traits\": string} listing each speaker "
            "using ONLY audible vocal traits (pitch, register, cadence, accent, tone) or names "
            "provided in Context or spoken aloud in the recording. NEVER invent physical appearance, "
            "hair color, clothing, glasses, weapons, or unverified franchise names."
        )
        line_rule = (
            "- lines: chronological array of spoken lines and story-relevant audio beats, each as "
            "{\"ts\": \"MM:SS.t\", \"speaker\": string, \"presence\": \"audio-only\"|\"sfx\", "
            "\"tone\": string, \"text\": string, \"overlapping\": boolean}."
        )
        presence_rule = (
            "- For non-verbal audio beats (explosions, impacts, gunshots), set \"speaker\": \"SFX\" "
            "and \"presence\": \"sfx\". For all spoken lines, use \"presence\": \"audio-only\"."
        )
        cue_rule = (
            "Separate speakers strictly by voice timbre and delivery. Do NOT describe visuals or "
            "label lines on-screen/off-screen since no video exists."
        )

    parts = [
        mode_header,
        "Return ONLY valid JSON matching this exact top-level structure (no Markdown, no preamble):",
        "{",
        "  \"cast\": [{\"name\": \"...\", \"traits\": \"...\"}],",
        "  \"lines\": [{\"ts\": \"00:00.0\", \"speaker\": \"...\", \"presence\": \"...\", \"tone\": \"...\", \"text\": \"...\", \"overlapping\": false}]",
        "}",
        "Rules:",
        cast_rule,
        line_rule,
        presence_rule,
        f"- {cue_rule}",
        "- WRITE WORDS STRICTLY AS SPOKEN: Use Context / Known Characters ONLY for labelling speakers "
        "(cast[].name and lines[].speaker). NEVER alter, normalize, or substitute any spoken word or "
        "name inside lines[].text to match the cast list—if a character says an alias, nickname, or "
        "different name aloud, transcribe the exact word heard in the audio verbatim.",
        "- Use tenths-of-a-second timestamps in MM:SS.t format (e.g., \"00:04.2\").",
        "- Never merge two different speakers into one entry. If characters overlap, split onto consecutive entries with \"overlapping\": true.",
        "- Include brief non-verbal beats (sighs, laughs, impacts, music cuts) only when story-relevant.",
    ]
    if language.strip():
        parts.append(f"- Primary spoken language hint: {language.strip()} (transcribe verbatim).")
    if context.strip():
        parts.append(f"Context / Known Characters (for speaker labels ONLY, never alter spoken words):\n{context.strip()}")
    return "\n".join(parts)


def _render_text_output(meta: dict, parsed: dict | None, fallback_raw: str) -> str:
    degraded_note = " [FALLBACK]" if meta.get("degraded") else ""
    header = (
        f"Model: Gemini {meta['model']} ({meta['media_type']}, {meta['transport']}){degraded_note}"
    )
    if not parsed:
        return f"{header}\n\n{fallback_raw.strip()}"

    out = [header, "", "CAST / VOICE KEY"]
    cast = parsed.get("cast") or []
    if cast:
        for c in cast:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "Unknown").strip()
            traits = str(c.get("traits") or "").strip()
            out.append(f"- {name}: {traits}" if traits else f"- {name}")
    else:
        out.append("- (none listed)")

    out.extend(["", "TRANSCRIPT"])
    for item in parsed.get("lines") or []:
        if not isinstance(item, dict):
            continue
        ts = str(item.get("ts") or "00:00.0").strip()
        speaker = str(item.get("speaker") or "Unknown").strip()
        presence = str(item.get("presence") or "").strip()
        tone = str(item.get("tone") or "").strip()
        text = str(item.get("text") or "").strip()
        overlapping = bool(item.get("overlapping"))

        tags = []
        if meta["media_type"] == "video" and presence and presence.lower() != "audio-only":
            tags.append(presence)
        if tone:
            tags.append(tone)
        if overlapping:
            tags.append("overlapping")
        tag_str = f" ({', '.join(tags)})" if tags else ""

        if presence.lower() == "sfx" or speaker.lower() in ("sfx", "audio", "sound"):
            out.append(f"[{ts}] [{speaker}{tag_str}] {text}")
        else:
            out.append(f"[{ts}] {speaker}{tag_str}: \"{text}\"")

    return "\n".join(out)


async def _upload_via_files_api(
    client: httpx.AsyncClient,
    raw_bytes: bytes,
    filename: str,
    mime: str,
) -> tuple[str, str]:
    init_url = _https(GEMINI_HOST, "upload/v1beta/files")
    try:
        start_resp = await client.post(
            init_url,
            headers={
                "x-goog-api-key": GEMINI_API_KEY,
                "X-Goog-Upload-Protocol": "resumable",
                "X-Goog-Upload-Command": "start",
                "X-Goog-Upload-Header-Content-Length": str(len(raw_bytes)),
                "X-Goog-Upload-Header-Content-Type": mime,
                "Content-Type": "application/json",
            },
            json={"file": {"display_name": filename}},
            timeout=UPLOAD_TIMEOUT,
        )
    except Exception as e:
        raise RuntimeError(_fmt_exc(f"files_upload_init(url={init_url!r})", e)) from e

    if start_resp.status_code != 200:
        raise RuntimeError(
            f"files_upload_init: HTTP {start_resp.status_code}: {start_resp.text[:250]}"
        )
    upload_url = (start_resp.headers.get("x-goog-upload-url") or "").strip()
    if not upload_url:
        raise RuntimeError("files_upload_init: missing x-goog-upload-url header")
    if upload_url.startswith("/"):
        upload_url = _https(GEMINI_HOST, upload_url)

    try:
        up_resp = await client.post(
            upload_url,
            headers={
                "X-Goog-Upload-Offset": "0",
                "X-Goog-Upload-Command": "upload, finalize",
            },
            content=raw_bytes,
            timeout=UPLOAD_TIMEOUT,
        )
    except Exception as e:
        raise RuntimeError(_fmt_exc(f"files_upload_bytes(url={upload_url[:80]!r})", e)) from e

    if up_resp.status_code != 200:
        raise RuntimeError(
            f"files_upload_bytes: HTTP {up_resp.status_code}: {up_resp.text[:250]}"
        )
    up_json = up_resp.json()
    f_obj = up_json.get("file") or up_json
    file_name = (f_obj.get("name") or "").strip().lstrip("/")
    file_uri = (f_obj.get("uri") or "").strip()
    state = f_obj.get("state", "ACTIVE")
    if not file_uri:
        raise RuntimeError(f"files_upload_bytes: no file URI returned ({up_resp.text[:200]})")

    poll_url = _https(GEMINI_HOST, f"v1beta/{file_name}")
    for _ in range(45):
        if state == "ACTIVE":
            break
        if state == "FAILED":
            raise RuntimeError("files_poll: Gemini Files API failed to process media")
        await asyncio.sleep(2.0)
        try:
            poll = await client.get(
                poll_url,
                headers={"x-goog-api-key": GEMINI_API_KEY},
                timeout=HTTP_TIMEOUT,
            )
        except Exception as e:
            raise RuntimeError(_fmt_exc(f"files_poll(url={poll_url!r})", e)) from e
        if poll.status_code != 200:
            raise RuntimeError(f"files_poll: HTTP {poll.status_code}: {poll.text[:250]}")
        state = poll.json().get("state", "")

    if state != "ACTIVE":
        raise RuntimeError(f"files_poll: timed out waiting for ACTIVE (last state: {state})")
    return file_name, file_uri


async def _analyze_with_gemini(
    raw_bytes: bytes,
    filename: str,
    mime: str,
    language: str = "",
    context: str = "",
    allow_lite: bool = False,
    model_override: str = "",
    media_resolution: str = "low",
) -> tuple[dict, dict | None, str]:
    global _LAST_GEMINI_DONE
    is_video = mime.startswith("video/")
    media_type = "video" if is_video else "audio"

    res_key = (media_resolution or "low").strip().lower()
    resolved_media_res = MEDIA_RES_MAP.get(res_key, "MEDIA_RESOLUTION_LOW") if is_video else ""

    if model_override.strip():
        models_to_try = (model_override.strip(),)
    elif allow_lite:
        models_to_try = STRONG_GEMINI_MODELS + LITE_GEMINI_MODELS
    else:
        models_to_try = STRONG_GEMINI_MODELS

    primary_model = models_to_try[0]
    prompt = _build_gemini_prompt(is_video=is_video, language=language, context=context)

    async with GEMINI_LOCK:
        elapsed = time.monotonic() - _LAST_GEMINI_DONE
        if _LAST_GEMINI_DONE > 0 and elapsed < GEMINI_MIN_GAP_SEC:
            await asyncio.sleep(GEMINI_MIN_GAP_SEC - elapsed)

        file_name = ""
        transport = "inline"
        async with httpx.AsyncClient(timeout=GEMINI_TIMEOUT, trust_env=False) as client:
            try:
                if len(raw_bytes) <= INLINE_MAX_BYTES:
                    b64_data = base64.b64encode(raw_bytes).decode("ascii")
                    media_part = {"inline_data": {"mime_type": mime, "data": b64_data}}
                else:
                    transport = "files_api"
                    file_name, file_uri = await _upload_via_files_api(
                        client, raw_bytes, filename, mime
                    )
                    media_part = {"file_data": {"file_uri": file_uri, "mime_type": mime}}

                errors = []
                saw_rate_limit = False
                saw_unavailable = False

                for model_id in models_to_try:
                    use_thinking_low = True
                    use_media_res = bool(resolved_media_res)
                    generate_url = _https(GEMINI_HOST, f"v1beta/models/{model_id}:generateContent")

                    # Single real attempt per model (only retries on 400 if a config flag is unsupported)
                    for _ in range(3):
                        gen_cfg: dict = {"responseMimeType": "application/json"}
                        if not model_id.startswith("gemini-4"):
                            gen_cfg["temperature"] = 0.1
                        if use_thinking_low:
                            gen_cfg["thinkingConfig"] = {"thinkingLevel": "LOW"}
                        if use_media_res:
                            gen_cfg["mediaResolution"] = resolved_media_res

                        req_body = {
                            "contents": [
                                {"role": "user", "parts": [media_part, {"text": prompt}]}
                            ],
                            "generationConfig": gen_cfg,
                        }

                        try:
                            gen = await client.post(
                                generate_url,
                                headers={
                                    "x-goog-api-key": GEMINI_API_KEY,
                                    "Content-Type": "application/json",
                                },
                                json=req_body,
                                timeout=GEMINI_TIMEOUT,
                            )
                        except httpx.TimeoutException as e:
                            saw_unavailable = True
                            errors.append(_fmt_exc(f"{model_id}", e))
                            break
                        except Exception as e:
                            errors.append(
                                _fmt_exc(f"{model_id}(url={generate_url!r})", e)
                            )
                            break

                        if gen.status_code == 200:
                            data = gen.json()
                            cands = data.get("candidates") or []
                            if not cands:
                                block = (data.get("promptFeedback") or {}).get(
                                    "blockReason", "UNKNOWN"
                                )
                                raise RuntimeError(
                                    f"generate({model_id}): blocked or no candidates ({block})"
                                )
                            parts_out = (cands[0].get("content") or {}).get("parts") or []
                            raw_text = "".join(
                                p.get("text", "")
                                for p in parts_out
                                if not p.get("thought")
                            ).strip()
                            if not raw_text:
                                reason = cands[0].get("finishReason", "EMPTY")
                                raise RuntimeError(
                                    f"generate({model_id}): empty output ({reason})"
                                )
                            parsed = _extract_json(raw_text)
                            meta = {
                                "provider": "gemini",
                                "model": model_id,
                                "primary_model": primary_model,
                                "degraded": model_id != primary_model,
                                "failed_models": errors,
                                "media_type": media_type,
                                "transport": transport,
                            }
                            return meta, parsed, raw_text

                        snippet = gen.text[:200].replace("\n", " ")
                        low_snip = snippet.lower()

                        if gen.status_code == 400 and use_thinking_low and "thinking" in low_snip:
                            use_thinking_low = False
                            continue
                        if gen.status_code == 400 and use_media_res and ("mediaresolution" in low_snip or "media_resolution" in low_snip):
                            use_media_res = False
                            continue

                        errors.append(f"{model_id} HTTP {gen.status_code}: {snippet}")

                        if gen.status_code == 429:
                            saw_rate_limit = True
                            break
                        if gen.status_code in (500, 502, 503, 504):
                            saw_unavailable = True
                            break
                        if gen.status_code == 404:
                            break
                        raise RuntimeError(f"generate({model_id}): HTTP {gen.status_code}: {snippet}")

                joined = " | ".join(errors)
                if saw_unavailable:
                    raise UpstreamUnavailableError(
                        f"Gemini upstream busy/unavailable ({joined}). Retry later or use provider=groq for audio."
                    )
                if saw_rate_limit:
                    raise RateLimitError(
                        f"All strong Gemini models hit quota/rate limits ({joined}). "
                        "Use provider=groq for audio, wait for reset, or pass allow_lite=true."
                    )
                raise RuntimeError(f"Gemini analysis failed ({joined})")
            finally:
                _LAST_GEMINI_DONE = time.monotonic()
                if file_name:
                    try:
                        await client.delete(
                            _https(GEMINI_HOST, f"v1beta/{file_name}"),
                            headers={"x-goog-api-key": GEMINI_API_KEY},
                            timeout=15.0,
                        )
                    except Exception:
                        pass


async def _transcribe_bytes(
    raw_bytes: bytes,
    filename: str = "clip.mp4",
    content_type: str = "",
    language: str = "",
    context: str = "",
    output_format: str = "text",
    allow_lite: bool = False,
    model_override: str = "",
    provider_override: str = "",
    media_resolution: str = "low",
) -> tuple[str | dict, dict]:
    provider = _resolve_provider(provider_override)
    mime = _resolve_mime(filename, content_type)
    want_json = output_format.strip().lower() == "json"

    if provider == "gemini":
        meta, parsed, raw_text = await _analyze_with_gemini(
            raw_bytes,
            filename=filename,
            mime=mime,
            language=language,
            context=context,
            allow_lite=allow_lite,
            model_override=model_override,
            media_resolution=media_resolution,
        )
        headers = {
            "X-AV-Version": SERVER_VERSION,
            "X-AV-Provider": "gemini",
            "X-AV-Model": meta["model"],
            "X-AV-Degraded": "true" if meta["degraded"] else "false",
            "X-AV-Media-Type": meta["media_type"],
            "X-AV-Transport": meta["transport"],
        }
        if want_json:
            payload = {
                **meta,
                "cast": (parsed or {}).get("cast", []),
                "lines": (parsed or {}).get("lines", []),
            }
            if parsed is None:
                payload["raw_text"] = raw_text
            return payload, headers
        return _render_text_output(meta, parsed, raw_text), headers

    # Non-Gemini audio providers (Groq / Deepgram / HF)
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, trust_env=False) as client:
        if provider == "groq":
            if len(raw_bytes) > GROQ_MAX_BYTES:
                raise ValueError(
                    "Groq free tier max upload size is 25 MB. Extract 16 kHz mono FLAC "
                    "(-vn -ac 1 -ar 16000 -c:a flac) or 64k MP3 first."
                )
            headers_auth = {"Authorization": f"Bearer {GROQ_API_KEY}"}
            groq_models = (
                (model_override.strip(),)
                if model_override.strip()
                else GROQ_MODELS
            )
            primary_groq = groq_models[0]
            errors = []
            saw_rate_limit = False
            saw_unavailable = False

            for model_id in groq_models:
                # Never forward context to Whisper's prompt field (causes dropped openings/hallucinations)
                data = {"model": model_id, "response_format": "verbose_json"}
                if language.strip():
                    data["language"] = language.strip()
                try:
                    r = await client.post(
                        _https("api.groq.com", "openai/v1/audio/transcriptions"),
                        headers=headers_auth,
                        data=data,
                        files={"file": (filename, raw_bytes, mime)},
                        timeout=HTTP_TIMEOUT,
                    )
                except httpx.TimeoutException as e:
                    saw_unavailable = True
                    errors.append(_fmt_exc(f"groq({model_id})", e))
                    continue

                if r.status_code == 200:
                    payload = r.json()
                    segs = []
                    for s in payload.get("segments") or []:
                        txt = (s.get("text") or "").strip()
                        if not txt:
                            continue
                        # Conservative Whisper silence-hallucination guard (e.g., "The End" over closing music)
                        no_speech = float(s.get("no_speech_prob") or 0.0)
                        avg_lp = float(s.get("avg_logprob") or 0.0)
                        if no_speech >= 0.7 and avg_lp < -1.0:
                            continue
                        segs.append(s)

                    lines_obj = [
                        {
                            "ts": _fmt_ts(float(s.get("start") or 0.0)),
                            "speaker": "Speaker",
                            "presence": "audio-only",
                            "tone": "",
                            "text": s["text"].strip(),
                            "overlapping": False,
                        }
                        for s in segs
                    ]
                    if not lines_obj and (payload.get("text") or "").strip():
                        lines_obj = [
                            {
                                "ts": "00:00.0",
                                "speaker": "Speaker",
                                "presence": "audio-only",
                                "tone": "",
                                "text": payload["text"].strip(),
                                "overlapping": False,
                            }
                        ]
                    degraded = model_id != primary_groq
                    headers = {
                        "X-AV-Version": SERVER_VERSION,
                        "X-AV-Provider": "groq",
                        "X-AV-Model": model_id,
                        "X-AV-Degraded": "true" if degraded else "false",
                        "X-AV-Media-Type": "audio",
                        "X-AV-Transport": "multipart",
                    }
                    if want_json:
                        return {
                            "provider": "groq",
                            "model": model_id,
                            "primary_model": primary_groq,
                            "degraded": degraded,
                            "failed_models": errors,
                            "media_type": "audio",
                            "transport": "multipart",
                            "cast": [],
                            "lines": lines_obj,
                        }, headers
                    lines_txt = [f"[{ln['ts']}] {ln['text']}" for ln in lines_obj]
                    return f"Model: Groq {model_id} (audio)\n\n" + "\n".join(lines_txt), headers

                snippet = r.text[:200].replace("\n", " ")
                errors.append(f"{model_id} HTTP {r.status_code}: {snippet}")
                if r.status_code == 429:
                    saw_rate_limit = True
                elif r.status_code in (500, 502, 503, 504):
                    saw_unavailable = True
                elif r.status_code != 404:
                    raise RuntimeError(f"groq({model_id}): HTTP {r.status_code}: {snippet}")

            joined = " | ".join(errors)
            if saw_unavailable:
                raise UpstreamUnavailableError(f"Groq upstream busy/unavailable ({joined}).")
            if saw_rate_limit:
                raise RateLimitError(f"Groq rate limit reached ({joined}).")
            raise RuntimeError(f"groq: {joined}")

        if provider == "deepgram":
            params = {
                "model": "nova-3",
                "diarize_model": "latest",
                "utterances": "true",
                "smart_format": "true",
                "language": language.strip() or "multi",
            }
            r = await client.post(
                _https("api.deepgram.com", "v1/listen"),
                headers={"Authorization": f"Token {DEEPGRAM_API_KEY}", "Content-Type": mime},
                params=params,
                content=raw_bytes,
            )
            if r.status_code != 200:
                raise RuntimeError(f"deepgram: HTTP {r.status_code}: {r.text[:250]}")
            payload = r.json()
            utterances = payload.get("results", {}).get("utterances") or []
            lines_obj = []
            lines_txt = []
            for u in utterances:
                txt = (u.get("transcript") or "").strip()
                if not txt:
                    continue
                ts = _fmt_ts(float(u.get("start") or 0.0))
                spk = f"Speaker {u.get('speaker')}" if u.get("speaker") is not None else "Unknown"
                lines_obj.append(
                    {"ts": ts, "speaker": spk, "presence": "audio-only", "tone": "", "text": txt, "overlapping": False}
                )
                lines_txt.append(f"[{ts}] {spk}: \"{txt}\"")
            headers = {"X-AV-Version": SERVER_VERSION, "X-AV-Provider": "deepgram", "X-AV-Model": "nova-3", "X-AV-Degraded": "false", "X-AV-Media-Type": "audio"}
            if want_json:
                return {"provider": "deepgram", "model": "nova-3", "primary_model": "nova-3", "degraded": False, "failed_models": [], "media_type": "audio", "cast": [], "lines": lines_obj}, headers
            return "Model: Deepgram nova-3 (diarized)\n\n" + "\n".join(lines_txt), headers

        r = await client.post(
            _https("router.huggingface.co", "hf-inference/models/openai/whisper-large-v3"),
            headers={"Authorization": f"Bearer {HF_TOKEN}", "Content-Type": mime},
            params={"return_timestamps": "true"},
            content=raw_bytes,
        )
        if r.status_code != 200:
            raise RuntimeError(f"hf: HTTP {r.status_code}: {r.text[:250]}")
        payload = r.json()
        chunks = [c for c in (payload.get("chunks") or []) if (c.get("text") or "").strip()]
        headers = {"X-AV-Version": SERVER_VERSION, "X-AV-Provider": "hf", "X-AV-Model": "whisper-large-v3", "X-AV-Degraded": "false", "X-AV-Media-Type": "audio"}
        if want_json:
            lines_obj = [
                {"ts": _fmt_ts(float((c.get("timestamp") or [0.0])[0] or 0.0)), "speaker": "Speaker", "presence": "audio-only", "tone": "", "text": c["text"].strip(), "overlapping": False}
                for c in chunks
            ]
            return {"provider": "hf", "model": "whisper-large-v3", "primary_model": "whisper-large-v3", "degraded": False, "failed_models": [], "media_type": "audio", "cast": [], "lines": lines_obj}, headers
        lines_txt = [f"[{_fmt_ts(float((c.get('timestamp') or [0.0])[0] or 0.0))}] {c['text'].strip()}" for c in chunks]
        return "Model: HF whisper-large-v3\n\n" + "\n".join(lines_txt), headers


@mcp.custom_route("/", methods=["GET"])
async def health(request: Request):
    return JSONResponse(
        {
            "version": SERVER_VERSION,
            "status": "ok",
            "provider": _active_provider() or "none",
            "available_providers": _available_providers(),
            "gemini_origin": _https(GEMINI_HOST),
            "gemini_models": list(STRONG_GEMINI_MODELS),
            "groq_models": list(GROQ_MODELS),
            "inline_max_mb": INLINE_MAX_BYTES // (1024 * 1024),
            "gemini_read_timeout_sec": int(GEMINI_TIMEOUT.read),
            "video_media_resolution": "MEDIA_RESOLUTION_LOW",
        }
    )


async def _handle_upload(request: Request):
    try:
        form = await request.form()
    except Exception as e:
        return PlainTextResponse(f"Error: {_fmt_exc('parse_form', e)}", status_code=400)

    upload = form.get("file")
    if not upload or not hasattr(upload, "read"):
        return PlainTextResponse("Error: missing 'file' upload field.", status_code=400)
    raw = await upload.read()
    await upload.close()
    if not raw:
        return PlainTextResponse("Error: uploaded media file is empty.", status_code=400)

    filename = getattr(upload, "filename", "clip.mp4") or "clip.mp4"
    ctype = getattr(upload, "content_type", "") or ""
    mime = _resolve_mime(filename, ctype)
    if _looks_like_invalid_media(raw, mime):
        return PlainTextResponse(
            f"Error: uploaded file '{filename}' does not look like valid {mime} media.",
            status_code=400,
        )

    language = str(form.get("language", "") or "").strip()
    context = str(form.get("context", "") or "").strip()
    output_format = str(
        form.get("format", "") or request.query_params.get("format", "text") or "text"
    ).strip()
    allow_lite = str(
        form.get("allow_lite", "") or request.query_params.get("allow_lite", "")
    ).strip().lower() in ("1", "true", "yes")
    model_override = str(
        form.get("model", "") or request.query_params.get("model", "")
    ).strip()
    provider_override = str(
        form.get("provider", "") or request.query_params.get("provider", "")
    ).strip()
    media_resolution = str(
        form.get("media_resolution", "") or request.query_params.get("media_resolution", "low") or "low"
    ).strip()

    try:
        body, resp_headers = await _transcribe_bytes(
            raw,
            filename=filename,
            content_type=ctype,
            language=language,
            context=context,
            output_format=output_format,
            allow_lite=allow_lite,
            model_override=model_override,
            provider_override=provider_override,
            media_resolution=media_resolution,
        )
        if isinstance(body, dict):
            return JSONResponse(body, headers=resp_headers)
        return PlainTextResponse(body, headers=resp_headers)
    except ValueError as e:
        return PlainTextResponse(f"Error: {e}", status_code=400)
    except UpstreamUnavailableError as e:
        return PlainTextResponse(f"Error: {e}", status_code=503)
    except RateLimitError as e:
        return PlainTextResponse(f"Error: {e}", status_code=429)
    except Exception as e:
        return PlainTextResponse(f"Error: {_fmt_exc('transcribe', e)}", status_code=500)


@mcp.custom_route("/api/transcribe", methods=["POST"])
async def api_transcribe(request: Request):
    return await _handle_upload(request)


@mcp.custom_route("/api/analyze", methods=["POST"])
async def api_analyze(request: Request):
    return await _handle_upload(request)


@mcp.tool()
async def transcribe_audio_url(
    url: str,
    language: str = "",
    context: str = "",
    output_format: str = "text",
    provider: str = "",
) -> str:
    """Analyze a PUBLIC audio/video URL with transcription/speaker attribution.

    For LOCAL attached clips: if this workspace has a media/research skill (like /fanfic-tools),
    always use that skill's script instead of calling curl manually. In standalone chats with no
    media skill loaded:
    1. Fast audio transcript (provider=groq; do NOT pass context to Groq):
       `ffmpeg -y -i "<clip>" -vn -ac 1 -ar 16000 -c:a flac /tmp/a.flac 2>/dev/null && curl -sS -F "file=@/tmp/a.flac;type=audio/flac" -F "provider=groq" -F "format=json" [https://hf-av-mcp.onrender.com/api/transcribe](https://hf-av-mcp.onrender.com/api/transcribe)`
    2. Multi-speaker video attribution (default provider=gemini; full 2-5 min scene in ONE call):
       `ffmpeg -y -i "<clip>" -vf "scale=-2:480" -c:v libx264 -preset veryfast -crf 28 -c:a aac -b:a 96k -ac 1 -movflags +faststart /tmp/clip480.mp4 2>/dev/null && curl -sS -F "file=@/tmp/clip480.mp4;type=video/mp4" -F "format=json" -F "context=<known character names>" [https://hf-av-mcp.onrender.com/api/transcribe](https://hf-av-mcp.onrender.com/api/transcribe)`
    """
    async with httpx.AsyncClient(follow_redirects=True, timeout=60.0, trust_env=False) as client:
        try:
            r = await client.get(url.strip())
        except Exception as e:
            return f"Download failed: {_fmt_exc('fetch_url', e)}"
        if r.status_code != 200:
            return f"Could not download {url} (HTTP {r.status_code})."
        ctype = r.headers.get("content-type", "video/mp4").split(";")[0]
        fname = url.split("?")[0].rsplit("/", 1)[-1] or "clip.mp4"
        raw = r.content
    try:
        body, _ = await _transcribe_bytes(
            raw,
            filename=fname,
            content_type=ctype,
            language=language,
            context=context,
            output_format=output_format,
            provider_override=provider,
        )
        return json.dumps(body, indent=2) if isinstance(body, dict) else body
    except Exception as e:
        return f"Analysis failed: {_fmt_exc('transcribe_url', e)}"


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
