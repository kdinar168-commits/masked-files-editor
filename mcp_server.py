#!/usr/bin/env python3
"""
Masked Files MCP Server (Streamable HTTP + REST API)
Connects directly to Muse from Meta as a Custom Connector using Bearer API key auth.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse

BASE_DIR = Path(__file__).resolve().parent
RENDER_SCRIPT = BASE_DIR / "render_masked_files.py"
JOBS_DIR = Path(os.environ.get("JOBS_DIR", str(BASE_DIR / "jobs")))
JOBS_DIR.mkdir(parents=True, exist_ok=True)
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
MAX_STORED_JOBS = int(os.environ.get("MAX_STORED_JOBS", "15"))

app = FastAPI(title="Masked Files Editor MCP", version="1.0.0")

JOBS_LOCK = threading.Lock()
JOBS: dict[str, dict[str, Any]] = {}


def get_api_key() -> str:
    key = os.environ.get("MASKED_FILES_API_KEY", "").strip()
    if not key:
        raise HTTPException(
            status_code=503,
            detail="Server misconfigured: MASKED_FILES_API_KEY is not set.",
        )
    return key


def verify_bearer(authorization: str | None) -> None:
    expected = get_api_key()
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer API key.")
    provided = authorization.split(" ", 1)[1].strip()
    if not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="Invalid API key.")


def make_download_sig(job_id: str) -> str:
    secret = os.environ.get("MASKED_FILES_API_KEY", "dev-secret").encode("utf-8")
    return hmac.new(secret, job_id.encode("utf-8"), hashlib.sha256).hexdigest()[:24]


def resolve_public_base(request: Request | None) -> str:
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    if request is not None:
        proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        host = request.headers.get("x-forwarded-host", request.url.netloc)
        return f"{proto}://{host}".rstrip("/")
    return ""


def normalize_media_url(url: str) -> str:
    """Convert common Google Drive / Dropbox share URLs into direct download links."""
    url = url.strip()
    # Google Drive file/d/<ID>
    m = re.search(r"drive\.google\.com/file/d/([a-zA-Z0-9_-]+)", url)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    m = re.search(r"drive\.google\.com/open\?id=([a-zA-Z0-9_-]+)", url)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    # Dropbox ?dl=0 -> ?dl=1
    if "dropbox.com" in url:
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        qs["dl"] = ["1"]
        new_query = urllib.parse.urlencode(qs, doseq=True)
        return urllib.parse.urlunparse(parsed._replace(query=new_query))
    return url


def validate_safe_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Unsupported URL scheme or host: {url}")
    host = parsed.hostname
    if host.lower() in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        raise ValueError("Refusing to download from localhost.")
    try:
        addrs = socket.getaddrinfo(host, None)
        for info in addrs:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                raise ValueError(f"Refusing to download from non-public IP: {ip}")
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve host {host}: {exc}") from exc
    return url


def download_file(url: str, dest: Path, max_bytes: int = 120 * 1024 * 1024) -> Path:
    direct = validate_safe_url(normalize_media_url(url))
    with httpx.Client(follow_redirects=True, timeout=60.0) as client:
        with client.stream("GET", direct) as resp:
            resp.raise_for_status()
            written = 0
            with dest.open("wb") as f:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    written += len(chunk)
                    if written > max_bytes:
                        raise ValueError(f"Downloaded file exceeds {max_bytes} bytes limit.")
                    f.write(chunk)
    return dest


def infer_ext(url: str, default: str) -> str:
    path = urllib.parse.urlparse(url).path
    ext = Path(path).suffix.lower()
    if ext in (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".jpg", ".jpeg", ".png", ".webp", ".mp3", ".wav"):
        return ext
    return default


def prune_old_jobs() -> None:
    with JOBS_LOCK:
        if len(JOBS) <= MAX_STORED_JOBS:
            return
        ordered = sorted(JOBS.items(), key=lambda kv: kv[1].get("created_at", 0))
        to_remove = ordered[: len(ordered) - MAX_STORED_JOBS]
        for jid, info in to_remove:
            if info.get("status") in ("queued", "rendering"):
                continue
            jdir = JOBS_DIR / jid
            shutil.rmtree(jdir, ignore_errors=True)
            JOBS.pop(jid, None)


def run_render_job(job_id: str, params: dict[str, Any], base_url: str) -> None:
    job_dir = JOBS_DIR / job_id
    clips_dir = job_dir / "clips"
    ev_dir = job_dir / "evidence"
    clips_dir.mkdir(parents=True, exist_ok=True)
    ev_dir.mkdir(parents=True, exist_ok=True)

    def update(**fields: Any) -> None:
        with JOBS_LOCK:
            if job_id in JOBS:
                JOBS[job_id].update(fields)

    try:
        update(status="rendering", progress="Downloading host clips and real evidence photos...")
        clip_urls = params.get("clip_urls") or []
        if not clip_urls:
            raise ValueError("clip_urls must contain at least one talking masked host clip URL.")

        for idx, c_url in enumerate(clip_urls, start=1):
            ext = infer_ext(c_url, ".mp4")
            download_file(c_url, clips_dir / f"{idx:02d}_host{ext}")

        evidence_entries = []
        raw_evidence = params.get("evidence_items") or []
        for idx, item in enumerate(raw_evidence, start=1):
            if isinstance(item, str):
                e_url, source, caption = item, params.get("source_default", "PUBLIC ARCHIVE"), ""
            else:
                e_url = item["url"]
                source = item.get("source") or params.get("source_default", "PUBLIC ARCHIVE")
                caption = item.get("caption") or ""
            ext = infer_ext(e_url, ".jpg")
            fname = f"{idx:02d}_evidence{ext}"
            download_file(e_url, ev_dir / fname)
            entry: dict[str, Any] = {
                "file": f"evidence/{fname}",
                "source": str(source).upper(),
                "caption": str(caption).upper(),
            }
            if isinstance(item, dict):
                if "start" in item and item["start"] is not None:
                    entry["start"] = float(item["start"])
                if "end" in item and item["end"] is not None:
                    entry["end"] = float(item["end"])
            evidence_entries.append(entry)

        music_path = None
        if params.get("music_url"):
            ext = infer_ext(params["music_url"], ".mp3")
            music_path = download_file(params["music_url"], job_dir / f"music{ext}")

        ep_json = job_dir / "episode.json"
        ep_payload = {
            "brand": str(params.get("brand") or "MASKED FILES"),
            "case_number": str(params.get("case_number") or "001"),
            "title": str(params.get("title") or ""),
            "subtitle": str(params.get("subtitle") or "TRUE MYSTERY • UNSOLVED"),
            "cta": str(params.get("cta") or "FOLLOW FOR THE NEXT FILE"),
            "source_default": str(params.get("source_default") or "PUBLIC ARCHIVE"),
            "hook_seconds": float(params.get("hook_seconds", 3.0)),
            "outro_seconds": float(params.get("outro_seconds", 2.2)),
            "evidence": evidence_entries,
        }
        ep_json.write_text(json.dumps(ep_payload, indent=2), encoding="utf-8")

        out_mp4 = job_dir / "masked_files_output.mp4"
        update(progress="Stitching clips, adding captions, evidence Ken Burns, and audio mix...")
        cmd = [
            sys.executable,
            str(RENDER_SCRIPT),
            "--clips-dir",
            str(clips_dir),
            "--evidence-dir",
            str(ev_dir),
            "--episode",
            str(ep_json),
            "--output",
            str(out_mp4),
            "--layout",
            str(params.get("layout") or "pip"),
            "--whisper-model",
            str(params.get("whisper_model") or "base.en"),
        ]
        if params.get("trim_silence", True):
            cmd.append("--trim-silence")
        if music_path:
            cmd.extend(["--music", str(music_path)])

        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr[-1200:] or proc.stdout[-1200:])

        sig = make_download_sig(job_id)
        dl_path = f"/downloads/{job_id}.mp4?t={sig}"
        dl_url = f"{base_url}{dl_path}" if base_url else dl_path
        update(
            status="done",
            progress="Completed.",
            finished_at=time.time(),
            output_path=str(out_mp4),
            download_url=dl_url,
            size_mb=round(out_mp4.stat().st_size / (1024 * 1024), 2),
        )
    except Exception as exc:
        update(
            status="failed",
            progress="Render failed.",
            error=str(exc),
            finished_at=time.time(),
        )
    finally:
        prune_old_jobs()


def queue_render(params: dict[str, Any], base_url: str) -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:12]
    info = {
        "job_id": job_id,
        "status": "queued",
        "progress": "Queued for rendering.",
        "case_number": str(params.get("case_number") or "001"),
        "title": str(params.get("title") or ""),
        "created_at": time.time(),
    }
    with JOBS_LOCK:
        JOBS[job_id] = info
    thread = threading.Thread(target=run_render_job, args=(job_id, params, base_url), daemon=True)
    thread.start()
    return dict(info)


MCP_TOOLS = [
    {
        "name": "create_masked_files_episode",
        "description": (
            "Render a finished 9:16 Masked Files vertical Reel MP4 from separate talking masked-host "
            "clip URLs and real evidence image URLs. Adds black+crimson dossier branding, 60s countdown timer, "
            "Ken Burns evidence motion, source credit badges, word-by-word English captions, and auto-ducked dark ambient SFX. "
            "Returns a job_id immediately; poll get_render_status until status is 'done' to get download_url."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "case_number": {"type": "string", "description": "Case number badge, e.g. '042'"},
                "title": {"type": "string", "description": "Hook headline shown in first 3 seconds"},
                "subtitle": {"type": "string", "description": "Short tag above title, e.g. 'TRUE MYSTERY • UNSOLVED'"},
                "clip_urls": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Ordered list of public HTTP/Google Drive/Dropbox URLs to the separate talking host video clips.",
                },
                "evidence_items": {
                    "type": "array",
                    "description": "Ordered list of real evidence photos with optional source credit, caption, and start/end seconds.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string"},
                            "source": {"type": "string", "description": "e.g. 'FBI ARCHIVE', 'NASA / JPL', 'NEWS ARCHIVE'"},
                            "caption": {"type": "string", "description": "Short label shown under evidence frame"},
                            "start": {"type": "number"},
                            "end": {"type": "number"},
                        },
                        "required": ["url"],
                    },
                },
                "layout": {
                    "type": "string",
                    "enum": ["pip", "cutaway"],
                    "description": "'pip' keeps the talking host visible in a small framed card under evidence; 'cutaway' hides host during evidence.",
                },
                "trim_silence": {"type": "boolean", "description": "Automatically remove dead pauses between sentences."},
                "cta": {"type": "string", "description": "Outro call to action text"},
                "music_url": {"type": "string", "description": "Optional custom background music URL (if omitted, dark mystery ambient is synthesized)."},
            },
            "required": ["title", "clip_urls"],
        },
    },
    {
        "name": "get_render_status",
        "description": "Check the progress of a Masked Files render job and retrieve its download_url when done.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "The job_id returned by create_masked_files_episode"}
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "list_recent_episodes",
        "description": "List recent Masked Files render jobs with their statuses and download URLs.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def handle_rpc_call(method: str, params: dict[str, Any], req_id: Any, base_url: str) -> dict[str, Any]:
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "masked-files-editor", "version": "1.0.0"},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "create_masked_files_episode":
            job = queue_render(args, base_url)
            payload = {
                **job,
                "message": "Render started. Call get_render_status with this job_id every 15-20 seconds until status is 'done'.",
            }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}]},
            }
        if name == "get_render_status":
            jid = str(args.get("job_id") or "")
            with JOBS_LOCK:
                info = dict(JOBS.get(jid, {}))
            if not info:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "isError": True,
                        "content": [{"type": "text", "text": f"Job not found: {jid}"}],
                    },
                }
            info.pop("output_path", None)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(info, indent=2)}]},
            }
        if name == "list_recent_episodes":
            with JOBS_LOCK:
                items = [
                    {k: v for k, v in info.items() if k != "output_path"}
                    for _, info in sorted(JOBS.items(), key=lambda kv: kv[1].get("created_at", 0), reverse=True)
                ]
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(items, indent=2)}]},
            }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Unknown tool: {name}"},
        }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Unknown method: {method}"},
    }


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "masked-files-editor-mcp"}


@app.post("/mcp")
async def mcp_endpoint(request: Request, authorization: str | None = Header(default=None)):
    verify_bearer(authorization)
    body = await request.json()
    base_url = resolve_public_base(request)

    if isinstance(body, list):
        responses = []
        for msg in body:
            if "id" not in msg:
                continue
            responses.append(
                handle_rpc_call(msg.get("method", ""), msg.get("params") or {}, msg["id"], base_url)
            )
        return JSONResponse(responses)

    if "id" not in body:
        # Notification (e.g. notifications/initialized)
        return JSONResponse(status_code=202, content={})

    resp = handle_rpc_call(body.get("method", ""), body.get("params") or {}, body["id"], base_url)
    return JSONResponse(resp)


@app.post("/api/episodes")
async def rest_create_episode(request: Request, authorization: str | None = Header(default=None)):
    verify_bearer(authorization)
    params = await request.json()
    return queue_render(params, resolve_public_base(request))


@app.get("/api/episodes/{job_id}")
def rest_get_episode(job_id: str, authorization: str | None = Header(default=None)):
    verify_bearer(authorization)
    with JOBS_LOCK:
        info = dict(JOBS.get(job_id, {}))
    if not info:
        raise HTTPException(status_code=404, detail="Job not found")
    info.pop("output_path", None)
    return info


@app.get("/downloads/{job_id}.mp4")
def download_rendered_mp4(job_id: str, t: str = Query(default="")):
    if not hmac.compare_digest(t, make_download_sig(job_id)):
        raise HTTPException(status_code=403, detail="Invalid download token.")
    with JOBS_LOCK:
        info = JOBS.get(job_id)
    if not info or info.get("status") != "done":
        raise HTTPException(status_code=404, detail="Rendered video not available.")
    mp4 = Path(info["output_path"])
    if not mp4.exists():
        raise HTTPException(status_code=404, detail="Video file expired or missing.")
    return FileResponse(mp4, media_type="video/mp4", filename=f"masked_files_{info.get('case_number','001')}.mp4")
