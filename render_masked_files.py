#!/usr/bin/env python3
"""
Masked Files Auto-Editor
Automated 9:16 documentary/horror Reels editor built for Masked Files.
Takes a talking masked host video (or multiple short clips) + real evidence images
and produces a finished 1080x1920 MP4 ready for Facebook/Instagram Reels, TikTok, and Shorts.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

WIDTH = 1080
HEIGHT = 1920
FPS = 30
SAMPLE_RATE = 44100

FONT_BOLD_CANDIDATES = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
]
FONT_MONO_CANDIDATES = [
    "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeMonoBold.ttf",
]

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}


def find_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont:
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def run_cmd(cmd: list[str], desc: str = "") -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        detail = proc.stderr[-1500:] if proc.stderr else proc.stdout[-1500:]
        raise RuntimeError(f"Command failed ({desc}):\n{' '.join(cmd)}\n\n{detail}")
    return proc


def probe_duration(path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    res = run_cmd(cmd, f"probe duration of {path.name}")
    return max(0.1, float(res.stdout.strip()))


def has_audio_stream(path: Path) -> bool:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=codec_type",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return bool(proc.stdout.strip())


def parse_evidence_metadata(path: Path, default_source: str) -> tuple[str, str]:
    """
    Parse filename conventions like:
      01_FBI_ARCHIVE__highway_marker.jpg -> ("FBI ARCHIVE", "HIGHWAY MARKER")
      evidence_map.jpg -> (default_source, "EVIDENCE MAP")
    """
    stem = path.stem
    stem = re.sub(r"^\d+[\s._-]*", "", stem)
    if "__" in stem:
        src_part, cap_part = stem.split("__", 1)
        source = re.sub(r"[_-]+", " ", src_part).strip().upper() or default_source
        caption = re.sub(r"[_-]+", " ", cap_part).strip().upper()
    else:
        source = default_source
        caption = re.sub(r"[_-]+", " ", stem).strip().upper()
    return source, caption


def load_episode_manifest(
    episode_json: Path | None,
    evidence_dir: Path | None,
    total_duration: float,
) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "brand": "MASKED FILES",
        "case_number": "001",
        "title": "",
        "subtitle": "",
        "cta": "FOLLOW FOR THE NEXT FILE",
        "source_default": "PUBLIC ARCHIVE",
        "hook_seconds": 3.0,
        "outro_seconds": 2.2,
        "evidence": [],
    }

    if episode_json and episode_json.exists():
        loaded = json.loads(episode_json.read_text(encoding="utf-8"))
        for k in ("brand", "case_number", "title", "subtitle", "cta", "source_default"):
            if k in loaded and loaded[k]:
                meta[k] = str(loaded[k])
        for k in ("hook_seconds", "outro_seconds"):
            if k in loaded:
                meta[k] = float(loaded[k])
        if "evidence" in loaded and isinstance(loaded["evidence"], list):
            base_dir = episode_json.parent
            for item in loaded["evidence"]:
                fp = Path(item["file"])
                if not fp.is_absolute():
                    fp = base_dir / fp
                if fp.exists():
                    meta["evidence"].append(
                        {
                            "path": fp,
                            "source": str(item.get("source", meta["source_default"])).upper(),
                            "caption": str(item.get("caption", "")).upper(),
                            "start": float(item["start"]) if "start" in item else None,
                            "end": float(item["end"]) if "end" in item else None,
                        }
                    )

    if not meta["evidence"] and evidence_dir and evidence_dir.exists():
        files = sorted(
            p for p in evidence_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS
        )
        for p in files:
            source, caption = parse_evidence_metadata(p, meta["source_default"])
            meta["evidence"].append(
                {
                    "path": p,
                    "source": source,
                    "caption": caption,
                    "start": None,
                    "end": None,
                }
            )

    # Auto-schedule evidence timings when start/end aren't explicitly given
    ev_list = meta["evidence"]
    if ev_list and any(ev["start"] is None or ev["end"] is None for ev in ev_list):
        hook = min(meta["hook_seconds"], total_duration * 0.28)
        outro = min(meta["outro_seconds"], total_duration * 0.20)
        available = max(1.0, total_duration - hook - outro)
        n = len(ev_list)
        # Brief host breather between evidence cards when video is long enough
        gap = 1.6 if available / max(1, n) > 6.5 and n > 1 else 0.0
        slot = max(1.8, (available - gap * (n - 1)) / n)
        cursor = hook
        for ev in ev_list:
            start = cursor
            end = min(total_duration - outro, start + slot)
            ev["start"] = round(start, 2)
            ev["end"] = round(max(start + 1.0, end), 2)
            cursor = end + gap

    return meta


def normalize_host_video(
    host_path: Path | None,
    clips_dir: Path | None,
    out_path: Path,
    trim_silence: bool,
) -> Path:
    """Produce a single normalized 1080x1920 30fps CFR H.264 host clip with AAC audio."""
    sources: list[Path] = []
    if host_path and host_path.exists():
        sources = [host_path]
    elif clips_dir and clips_dir.exists():
        sources = sorted(
            p for p in clips_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS
        )
    if not sources:
        raise FileNotFoundError("No host video found. Pass --host or --clips-dir.")

    temp_parts: list[Path] = []
    work_dir = out_path.parent
    for idx, src in enumerate(sources):
        part = work_dir / f"_host_part_{idx:02d}.mp4"
        af_parts = []
        if trim_silence:
            af_parts.append(
                "silenceremove=start_periods=1:start_silence=0.15:start_threshold=-38dB:"
                "stop_periods=-1:stop_silence=0.38:stop_threshold=-38dB"
            )
        af_parts.append("aresample=44100")

        vf = (
            f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH}:{HEIGHT},fps={FPS},format=yuv420p"
        )
        if has_audio_stream(src):
            cmd = [
                "ffmpeg",
                "-y",
                "-i",
                str(src),
                "-vf",
                vf,
                "-af",
                ",".join(af_parts),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ac",
                "2",
                str(part),
            ]
        else:
            dur = probe_duration(src)
            cmd = [
                "ffmpeg",
                "-y",
                "-i",
                str(src),
                "-f",
                "lavfi",
                "-t",
                f"{dur:.3f}",
                "-i",
                f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
                "-vf",
                vf,
                "-shortest",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                str(part),
            ]
        run_cmd(cmd, f"normalize host clip {src.name}")
        temp_parts.append(part)

    if len(temp_parts) == 1:
        shutil.move(str(temp_parts[0]), str(out_path))
    else:
        concat_txt = work_dir / "_concat.txt"
        concat_txt.write_text(
            "\n".join(f"file '{p.resolve()}'" for p in temp_parts), encoding="utf-8"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_txt),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(out_path),
        ]
        run_cmd(cmd, "concatenate host clips")
    return out_path


def generate_ambient_and_sfx(
    duration: float,
    reveal_times: list[float],
    out_wav: Path,
) -> Path:
    """Synthesize a copyright-free dark mystery ambient drone + hook boom + evidence SFX."""
    total_samples = int(math.ceil(duration * SAMPLE_RATE)) + SAMPLE_RATE
    t = np.arange(total_samples, dtype=np.float32) / SAMPLE_RATE

    # Deep minor suspense drone (D1/D2/A2/F2 detuned low pads)
    lfo1 = 0.55 + 0.45 * np.sin(2.0 * np.pi * 0.14 * t)
    lfo2 = 0.60 + 0.40 * np.sin(2.0 * np.pi * 0.09 * t + 1.2)
    drone = (
        0.38 * np.sin(2.0 * np.pi * 55.0 * t)
        + 0.24 * np.sin(2.0 * np.pi * 55.4 * t)
        + 0.18 * np.sin(2.0 * np.pi * 82.41 * t) * lfo1
        + 0.11 * np.sin(2.0 * np.pi * 110.0 * t) * lfo2
        + 0.07 * np.sin(2.0 * np.pi * 130.81 * t) * lfo1
    )

    # Subtle filtered room/wind noise texture
    rng = np.random.default_rng(42)
    noise = rng.normal(0.0, 0.05, total_samples).astype(np.float32)
    # Simple moving average low-pass for eerie wind rumble
    kernel = np.ones(45, dtype=np.float32) / 45.0
    wind = np.convolve(noise, kernel, mode="same") * 0.7

    # Slow heartbeat-like sub pulse every ~1.25s
    beat_phase = np.mod(t, 1.35)
    pulse = np.exp(-beat_phase * 14.0) * np.sin(2.0 * np.pi * 46.0 * beat_phase) * 0.20

    mix = (drone * 0.42 + wind * 0.35 + pulse * 0.28)

    # Fade in & fade out envelope
    fade_in = int(0.8 * SAMPLE_RATE)
    fade_out = int(1.6 * SAMPLE_RATE)
    env = np.ones(total_samples, dtype=np.float32)
    env[:fade_in] = np.linspace(0.0, 1.0, fade_in)
    env[-fade_out:] = np.linspace(1.0, 0.0, fade_out)
    mix *= env

    def add_boom(at_sec: float, amp: float = 0.55, length: float = 1.4) -> None:
        start = max(0, int(at_sec * SAMPLE_RATE))
        n = int(length * SAMPLE_RATE)
        end = min(total_samples, start + n)
        if end <= start:
            return
        lt = np.arange(end - start, dtype=np.float32) / SAMPLE_RATE
        freq = 92.0 * np.exp(-lt * 2.6) + 28.0
        phase = 2.0 * np.pi * np.cumsum(freq) / SAMPLE_RATE
        boom = np.sin(phase) * np.exp(-lt * 2.8) * amp
        # Crisp subtle metallic click at start for documentary evidence reveal
        click_len = min(int(0.045 * SAMPLE_RATE), end - start)
        click = rng.normal(0.0, 0.18, click_len).astype(np.float32) * np.exp(
            -np.arange(click_len, dtype=np.float32) / (0.012 * SAMPLE_RATE)
        )
        mix[start:end] += boom
        mix[start : start + click_len] += click * 0.6

    # Hook impact at 0.05s
    add_boom(0.05, amp=0.62, length=1.6)
    # Evidence reveal cues
    for rt in reveal_times:
        add_boom(max(0.0, rt - 0.04), amp=0.46, length=0.95)

    # Soft clip and write 16-bit stereo WAV
    mix = np.tanh(mix * 1.15) * 0.85
    pcm = (mix * 32767.0).astype(np.int16)
    stereo = np.column_stack([pcm, pcm]).ravel()

    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(stereo.tobytes())
    return out_wav


def create_vignette_overlay(out_path: Path) -> Path:
    """Create a dark cinema top/bottom scrim + subtle crimson-tinted edge vignette."""
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Top scrim for header readability
    for y in range(280):
        alpha = int(205 * ((1.0 - y / 280.0) ** 1.6))
        draw.line([(0, y), (WIDTH, y)], fill=(6, 6, 10, alpha))

    # Bottom scrim for captions & Reels safe contrast
    for y in range(HEIGHT - 640, HEIGHT):
        p = (y - (HEIGHT - 640)) / 640.0
        alpha = int(225 * (p ** 1.45))
        draw.line([(0, y), (WIDTH, y)], fill=(6, 6, 10, alpha))

    # Radial dark-edge vignette with faint crimson hint
    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    nx = (xx - WIDTH * 0.5) / (WIDTH * 0.55)
    ny = (yy - HEIGHT * 0.45) / (HEIGHT * 0.58)
    r = np.sqrt(nx * nx + ny * ny)
    edge = np.clip((r - 0.65) / 0.72, 0.0, 1.0) ** 1.8
    vig = np.zeros((HEIGHT, WIDTH, 4), dtype=np.uint8)
    vig[..., 0] = 28
    vig[..., 1] = 4
    vig[..., 2] = 6
    vig[..., 3] = (edge * 135).astype(np.uint8)
    vig_img = Image.fromarray(vig, mode="RGBA")
    img = Image.alpha_composite(img, vig_img)
    img.save(out_path)
    return out_path


def create_header_overlay(brand: str, case_number: str, out_path: Path) -> Path:
    """Create the sleek top Masked Files dossier header bar (timer digits drawn live)."""
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_brand = find_font(FONT_BOLD_CANDIDATES, 32)
    font_case = find_font(FONT_MONO_CANDIDATES, 24)

    # Left pill: ● MASKED FILES | CASE #042
    pill_x0, pill_y0, pill_x1, pill_y1 = 56, 92, 650, 162
    draw.rounded_rectangle(
        [pill_x0, pill_y0, pill_x1, pill_y1],
        radius=35,
        fill=(10, 10, 16, 205),
        outline=(229, 9, 20, 175),
        width=2,
    )
    # Glowing red dot
    dot_cx, dot_cy = pill_x0 + 36, (pill_y0 + pill_y1) // 2
    glow = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    gdraw.ellipse([dot_cx - 18, dot_cy - 18, dot_cx + 18, dot_cy + 18], fill=(255, 30, 40, 170))
    glow = glow.filter(ImageFilter.GaussianBlur(8))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img)
    draw.ellipse([dot_cx - 9, dot_cy - 9, dot_cx + 9, dot_cy + 9], fill=(255, 42, 42, 255))

    draw.text((pill_x0 + 64, pill_y0 + 18), brand.upper(), font=font_brand, fill=(248, 248, 250, 255))
    bx = pill_x0 + 64 + int(draw.textlength(brand.upper(), font=font_brand)) + 22
    draw.line([(bx, pill_y0 + 18), (bx, pill_y1 - 18)], fill=(120, 120, 130, 180), width=2)
    case_txt = f"FILE #{case_number}"
    draw.text((bx + 20, pill_y0 + 22), case_txt, font=font_case, fill=(255, 78, 78, 255))

    # Right pill container for the live countdown timer (digits added via FFmpeg drawtext)
    t_x0, t_y0, t_x1, t_y1 = 838, 92, 1024, 162
    draw.rounded_rectangle(
        [t_x0, t_y0, t_x1, t_y1],
        radius=35,
        fill=(14, 10, 12, 215),
        outline=(255, 46, 46, 195),
        width=2,
    )
    img.save(out_path)
    return out_path


def create_title_card_overlay(title: str, subtitle: str, out_path: Path) -> Path:
    """Create the bold hook title banner displayed during the first 3 seconds."""
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    if not title:
        img.save(out_path)
        return out_path

    draw = ImageDraw.Draw(img)
    font_sub = find_font(FONT_MONO_CANDIDATES, 26)
    font_title = find_font(FONT_BOLD_CANDIDATES, 66)

    # Wrap title cleanly into max 2 lines
    words = title.upper().split()
    lines: list[str] = []
    cur = ""
    for w in words:
        test = (cur + " " + w).strip()
        if draw.textlength(test, font=font_title) <= 920:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    lines = lines[:2]

    y_base = 1135
    if subtitle:
        sub_w = draw.textlength(subtitle.upper(), font=font_sub)
        sx0 = (WIDTH - sub_w) / 2 - 26
        sx1 = (WIDTH + sub_w) / 2 + 26
        draw.rounded_rectangle(
            [sx0, y_base - 58, sx1, y_base - 14],
            radius=8,
            fill=(220, 20, 32, 235),
        )
        draw.text(
            ((WIDTH - sub_w) / 2, y_base - 50),
            subtitle.upper(),
            font=font_sub,
            fill=(255, 255, 255, 255),
        )

    for i, line in enumerate(lines):
        lw = draw.textlength(line, font=font_title)
        lx = (WIDTH - lw) / 2
        ly = y_base + i * 76
        # Heavy drop shadow
        draw.text((lx + 4, ly + 5), line, font=font_title, fill=(0, 0, 0, 220))
        color = (255, 255, 255, 255) if i == 0 else (255, 56, 56, 255)
        draw.text((lx, ly), line, font=font_title, fill=color)

    img.save(out_path)
    return out_path


def create_outro_overlay(brand: str, cta: str, out_path: Path) -> Path:
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font_cta = find_font(FONT_BOLD_CANDIDATES, 36)
    font_small = find_font(FONT_MONO_CANDIDATES, 22)

    box_w, box_h = 740, 128
    x0 = (WIDTH - box_w) // 2
    y0 = 1120
    draw.rounded_rectangle(
        [x0, y0, x0 + box_w, y0 + box_h],
        radius=18,
        fill=(10, 10, 15, 225),
        outline=(255, 42, 42, 215),
        width=3,
    )
    tw = draw.textlength(cta.upper(), font=font_cta)
    draw.text(((WIDTH - tw) / 2, y0 + 26), cta.upper(), font=font_cta, fill=(255, 255, 255, 255))
    sub = f"NEXT DECLASSIFIED DROP  •  {brand.upper()}"
    sw = draw.textlength(sub, font=font_small)
    draw.text(((WIDTH - sw) / 2, y0 + 78), sub, font=font_small, fill=(255, 86, 86, 255))
    img.save(out_path)
    return out_path


def create_evidence_frame_overlay(source: str, caption: str, out_path: Path) -> Path:
    """Create the glowing crimson dossier frame, corner ticks, source badge, and label."""
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    glow = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)

    fx0, fy0, fx1, fy1 = 60, 260, 1020, 940
    # Outer soft crimson glow
    gdraw.rounded_rectangle(
        [fx0 - 4, fy0 - 4, fx1 + 4, fy1 + 4],
        radius=18,
        outline=(255, 32, 40, 180),
        width=6,
    )
    glow = glow.filter(ImageFilter.GaussianBlur(10))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img)

    # Crisp border
    draw.rounded_rectangle(
        [fx0, fy0, fx1, fy1],
        radius=14,
        outline=(255, 58, 58, 235),
        width=3,
    )

    # Corner forensic ticks
    tk = 26
    for cx, cy, sx, sy in [
        (fx0, fy0, 1, 1),
        (fx1, fy0, -1, 1),
        (fx0, fy1, 1, -1),
        (fx1, fy1, -1, -1),
    ]:
        draw.line([(cx, cy), (cx + sx * tk, cy)], fill=(255, 255, 255, 240), width=5)
        draw.line([(cx, cy), (cx, cy + sy * tk)], fill=(255, 255, 255, 240), width=5)

    # Source badge inside top-left of evidence frame
    font_src = find_font(FONT_MONO_CANDIDATES, 22)
    src_text = f"SOURCE: {source.upper()}"
    sw = draw.textlength(src_text, font=font_src)
    bx0, by0 = fx0 + 20, fy0 + 20
    bx1, by1 = bx0 + int(sw) + 34, by0 + 44
    draw.rounded_rectangle(
        [bx0, by0, bx1, by1],
        radius=8,
        fill=(8, 8, 12, 225),
        outline=(255, 52, 52, 210),
        width=2,
    )
    draw.text((bx0 + 17, by0 + 10), src_text, font=font_src, fill=(255, 255, 255, 255))

    # Red stamp chip at top-right: "EVIDENCE"
    tag = "ARCHIVE"
    tw = draw.textlength(tag, font=font_src)
    rx1 = fx1 - 20
    rx0 = rx1 - int(tw) - 30
    draw.rounded_rectangle([rx0, by0, rx1, by1], radius=8, fill=(220, 20, 32, 235))
    draw.text((rx0 + 15, by0 + 10), tag, font=font_src, fill=(255, 255, 255, 255))

    # Optional caption bar right under the evidence frame
    if caption:
        font_cap = find_font(FONT_BOLD_CANDIDATES, 26)
        cw = draw.textlength(caption.upper(), font=font_cap)
        draw.text(
            ((WIDTH - cw) / 2 + 2, fy1 + 20 + 2),
            caption.upper(),
            font=font_cap,
            fill=(0, 0, 0, 220),
        )
        draw.text(
            ((WIDTH - cw) / 2, fy1 + 20),
            caption.upper(),
            font=font_cap,
            fill=(235, 235, 240, 255),
        )

    img.save(out_path)
    return out_path


def create_pip_mask_and_frame(
    pip_w: int,
    pip_h: int,
    pip_x: int,
    pip_y: int,
    mask_path: Path,
    frame_path: Path,
) -> None:
    """Create rounded mask for host PiP and matching crimson-glow frame overlay."""
    mask = Image.new("L", (pip_w, pip_h), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle([0, 0, pip_w - 1, pip_h - 1], radius=22, fill=255)
    mask.save(mask_path)

    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    glow = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    gdraw.rounded_rectangle(
        [pip_x - 3, pip_y - 3, pip_x + pip_w + 3, pip_y + pip_h + 3],
        radius=25,
        outline=(255, 32, 42, 185),
        width=6,
    )
    glow = glow.filter(ImageFilter.GaussianBlur(8))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        [pip_x, pip_y, pip_x + pip_w, pip_y + pip_h],
        radius=22,
        outline=(255, 62, 62, 235),
        width=3,
    )

    # Small "HOST" badge at bottom-center of PiP
    font_pip = find_font(FONT_MONO_CANDIDATES, 18)
    label = "● MASKED HOST"
    lw = draw.textlength(label, font=font_pip)
    bx0 = pip_x + (pip_w - lw) / 2 - 14
    bx1 = pip_x + (pip_w + lw) / 2 + 14
    by0 = pip_y + pip_h - 36
    by1 = pip_y + pip_h - 8
    draw.rounded_rectangle([bx0, by0, bx1, by1], radius=14, fill=(10, 10, 14, 225))
    draw.text((bx0 + 14, by0 + 5), label, font=font_pip, fill=(255, 92, 92, 255))
    img.save(frame_path)


def render_evidence_segment_video(
    image_path: Path,
    source: str,
    caption: str,
    duration: float,
    out_mp4: Path,
    work_dir: Path,
    zoom_in: bool = True,
) -> Path:
    """Render a 1080x1920 Ken Burns documentary evidence segment."""
    frame_w, frame_h = 960, 680
    fx0, fy0 = 60, 260

    # Prepare dark blurred backdrop from the evidence image
    raw = Image.open(image_path).convert("RGB")
    bg = raw.copy()
    bg_ratio = max(WIDTH / bg.width, HEIGHT / bg.height)
    bg = bg.resize((int(bg.width * bg_ratio) + 2, int(bg.height * bg_ratio) + 2), Image.LANCZOS)
    bx = (bg.width - WIDTH) // 2
    by = (bg.height - HEIGHT) // 2
    bg = bg.crop((bx, by, bx + WIDTH, by + HEIGHT))
    bg = bg.filter(ImageFilter.GaussianBlur(34))
    bg_arr = (np.asarray(bg, dtype=np.float32) * 0.24).astype(np.uint8)
    bg_path = work_dir / f"_bg_{out_mp4.stem}.png"
    Image.fromarray(bg_arr).save(bg_path)

    # Upscale foreground slightly for smooth zoompan without jitter
    fg_w, fg_h = frame_w * 2, frame_h * 2
    fg_ratio = max(fg_w / raw.width, fg_h / raw.height)
    fg = raw.resize((int(raw.width * fg_ratio) + 4, int(raw.height * fg_ratio) + 4), Image.LANCZOS)
    cx = (fg.width - fg_w) // 2
    cy = (fg.height - fg_h) // 2
    fg = fg.crop((cx, cy, cx + fg_w, cy + fg_h))
    fg_path = work_dir / f"_fg_{out_mp4.stem}.png"
    fg.save(fg_path)

    # Dossier border + source label overlay
    ov_path = work_dir / f"_ov_{out_mp4.stem}.png"
    create_evidence_frame_overlay(source, caption, ov_path)

    n_frames = max(1, int(round(duration * FPS)))
    if zoom_in:
        z_expr = f"1.0+0.09*(on/{max(1, n_frames)})"
    else:
        z_expr = f"1.09-0.09*(on/{max(1, n_frames)})"

    fc = (
        f"[0:v]scale={WIDTH}:{HEIGHT},format=yuv420p[bg];"
        f"[1:v]zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={n_frames}:s={frame_w}x{frame_h}:fps={FPS},format=rgba[fg];"
        f"[bg][fg]overlay={fx0}:{fy0}:shortest=1[mid];"
        f"[mid][2:v]overlay=0:0:shortest=1,format=yuv420p[vout]"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-loop",
        "1",
        "-t",
        f"{duration:.3f}",
        "-i",
        str(bg_path),
        "-loop",
        "1",
        "-i",
        str(fg_path),
        "-loop",
        "1",
        "-t",
        f"{duration:.3f}",
        "-i",
        str(ov_path),
        "-filter_complex",
        fc,
        "-map",
        "[vout]",
        "-t",
        f"{duration:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        str(out_mp4),
    ]
    run_cmd(cmd, f"render evidence segment {image_path.name}")
    return out_mp4


def transcribe_words(
    video_path: Path,
    model_size: str = "base.en",
    subtitles_json: Path | None = None,
) -> list[dict[str, Any]]:
    """Return word-level timestamps [{'word': '...', 'start': 0.1, 'end': 0.4}, ...]."""
    if subtitles_json and subtitles_json.exists():
        data = json.loads(subtitles_json.read_text(encoding="utf-8"))
        return [
            {"word": str(d["word"]).strip(), "start": float(d["start"]), "end": float(d["end"])}
            for d in data
            if str(d["word"]).strip()
        ]

    from faster_whisper import WhisperModel

    print(f"[Captions] Running faster-whisper ({model_size})...")
    # Decode audio via ffmpeg directly to avoid PyAV version mismatches
    pcm_proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(video_path),
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-",
        ],
        capture_output=True,
    )
    if pcm_proc.returncode != 0:
        raise RuntimeError(f"ffmpeg audio decode failed: {pcm_proc.stderr.decode(errors='ignore')[-500:]}")
    audio_np = np.frombuffer(pcm_proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0

    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(
        audio_np,
        language="en",
        word_timestamps=True,
        vad_filter=True,
    )
    words: list[dict[str, Any]] = []
    for seg in segments:
        if not seg.words:
            continue
        for w in seg.words:
            txt = w.word.strip()
            if txt:
                words.append({"word": txt, "start": float(w.start), "end": float(w.end)})
    return words


def format_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        cs -= 100
        s += 1
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_ass_subtitles(words: list[dict[str, Any]], out_ass: Path) -> Path:
    """Build bold word-highlighted Reels captions inside the vertical safe zone."""
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Liberation Sans,64,&H00FFFFFF,&H00FFFFFF,&H0008080C,&HA0000000,-1,0,0,0,100,100,1.5,0,1,6,3,2,70,70,340,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    # Group into crisp 3-4 word chunks (~max 22 chars per chunk)
    chunks: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    char_len = 0
    for w in words:
        wlen = len(w["word"])
        gap = (w["start"] - cur[-1]["end"]) if cur else 0.0
        if cur and (len(cur) >= 4 or char_len + wlen > 22 or gap > 0.55):
            chunks.append(cur)
            cur = []
            char_len = 0
        cur.append(w)
        char_len += wlen + 1
    if cur:
        chunks.append(cur)

    events: list[str] = []
    for chunk in chunks:
        for i, active in enumerate(chunk):
            st = active["start"]
            en = active["end"]
            if i + 1 < len(chunk):
                en = max(en, chunk[i + 1]["start"])
            if en <= st + 0.04:
                en = st + 0.08
            styled_parts = []
            for j, w in enumerate(chunk):
                clean = w["word"].replace("{", "").replace("}", "").upper()
                if j == i:
                    # Glowing crimson active word with slight punch-in scale
                    styled_parts.append(
                        f"{{\\c&H003838FF&\\fscx108\\fscy108}}{clean}{{\\c&H00FFFFFF&\\fscx100\\fscy100}}"
                    )
                else:
                    styled_parts.append(clean)
            line = " ".join(styled_parts)
            events.append(
                f"Dialogue: 0,{format_ass_time(st)},{format_ass_time(en)},Default,,0,0,0,,{line}"
            )

    out_ass.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out_ass


def assemble_video(
    host_mp4: Path,
    meta: dict[str, Any],
    ass_path: Path,
    output_mp4: Path,
    layout: str = "pip",
    music_path: Path | None = None,
    work_dir: Path | None = None,
) -> Path:
    """Composite host video, evidence cutaways/PiP, branding, timer, captions, and audio."""
    duration = probe_duration(host_mp4)
    if work_dir is None:
        work_dir = Path(tempfile.mkdtemp(prefix="masked_files_"))

    ev_list = meta["evidence"]
    ev_videos: list[tuple[float, float, Path]] = []
    for idx, ev in enumerate(ev_list):
        st, en = float(ev["start"]), float(ev["end"])
        if en <= st + 0.4:
            continue
        seg_mp4 = work_dir / f"_ev_{idx:02d}.mp4"
        render_evidence_segment_video(
            ev["path"],
            ev["source"],
            ev["caption"],
            en - st,
            seg_mp4,
            work_dir,
            zoom_in=(idx % 2 == 0),
        )
        ev_videos.append((st, en, seg_mp4))

    vignette_png = create_vignette_overlay(work_dir / "_vignette.png")
    header_png = create_header_overlay(meta["brand"], meta["case_number"], work_dir / "_header.png")
    title_png = create_title_card_overlay(
        meta["title"], meta["subtitle"], work_dir / "_title.png"
    )
    outro_png = create_outro_overlay(meta["brand"], meta["cta"], work_dir / "_outro.png")

    pip_w, pip_h = 310, 360
    pip_x, pip_y = (WIDTH - pip_w) // 2, 1045
    pip_mask_png = work_dir / "_pip_mask.png"
    pip_frame_png = work_dir / "_pip_frame.png"
    create_pip_mask_and_frame(pip_w, pip_h, pip_x, pip_y, pip_mask_png, pip_frame_png)

    # Audio track (user music or synthesized dark horror ambient + evidence SFX)
    reveal_times = [st for st, _, _ in ev_videos]
    if music_path and music_path.exists():
        audio_bed = music_path
    else:
        audio_bed = generate_ambient_and_sfx(duration, reveal_times, work_dir / "_ambient.wav")

    # Build FFmpeg inputs
    inputs: list[str] = [
        "-i",
        str(host_mp4),  # 0: host video + narration
        "-stream_loop",
        "-1",
        "-i",
        str(audio_bed),  # 1: ambient/music bed
        "-loop",
        "1",
        "-i",
        str(vignette_png),  # 2
        "-loop",
        "1",
        "-i",
        str(header_png),  # 3
        "-loop",
        "1",
        "-i",
        str(title_png),  # 4
        "-loop",
        "1",
        "-i",
        str(outro_png),  # 5
        "-loop",
        "1",
        "-i",
        str(pip_mask_png),  # 6
        "-loop",
        "1",
        "-i",
        str(pip_frame_png),  # 7
    ]
    ev_input_indices: list[int] = []
    for idx, (st, en, seg_mp4) in enumerate(ev_videos):
        ev_input_indices.append(8 + idx)
        inputs.extend(["-itsoffset", f"{st:.3f}", "-i", str(seg_mp4)])

    fc: list[str] = []
    # Base stream: host talking full-screen with subtle film grain + cinema contrast
    fc.append(
        "[0:v]eq=contrast=1.06:saturation=0.92:brightness=-0.02,"
        "noise=alls=4:allf=t+u,format=yuv420p[base0]"
    )
    prev = "base0"

    # Prepare rounded masked-host PiP stream if needed
    if ev_videos and layout == "pip":
        fc.append(
            f"[0:v]crop=w=iw*0.72:h=ih*0.50:x=(iw-iw*0.72)/2:y=ih*0.11,"
            f"scale={pip_w}:{pip_h}:force_original_aspect_ratio=increase,"
            f"crop={pip_w}:{pip_h},eq=contrast=1.08:saturation=0.95,format=rgba[host_pip_raw]"
        )
        fc.append("[6:v]format=gray[pmask]")
        fc.append("[host_pip_raw][pmask]alphamerge[host_pip]")
        # Split PiP stream across number of evidence overlays
        if len(ev_videos) > 1:
            pip_labels = "".join(f"[pip_{i}]" for i in range(len(ev_videos)))
            fc.append(f"[host_pip]split={len(ev_videos)}{pip_labels}")
        else:
            fc.append("[host_pip]null[pip_0]")

    for i, ((st, en, _), in_idx) in enumerate(zip(ev_videos, ev_input_indices)):
        nxt = f"ev_layer_{i}"
        fc.append(
            f"[{prev}][{in_idx}:v]overlay=0:0:enable='between(t,{st:.3f},{en:.3f})'[{nxt}]"
        )
        prev = nxt
        if layout == "pip":
            p_nxt = f"pip_layer_{i}"
            f_nxt = f"pfr_layer_{i}"
            fc.append(
                f"[{prev}][pip_{i}]overlay={pip_x}:{pip_y}:enable='between(t,{st:.3f},{en:.3f})'[{p_nxt}]"
            )
            fc.append(
                f"[{p_nxt}][7:v]overlay=0:0:enable='between(t,{st:.3f},{en:.3f})'[{f_nxt}]"
            )
            prev = f_nxt

    # Add dark cinema vignette + top header
    fc.append(f"[{prev}][2:v]overlay=0:0:shortest=1[v_vig]")
    fc.append("[v_vig][3:v]overlay=0:0:shortest=1[v_hdr]")

    # Hook title card (0.0 -> hook_seconds)
    hook_end = min(float(meta["hook_seconds"]), duration * 0.35)
    fc.append(
        f"[v_hdr][4:v]overlay=0:0:enable='between(t,0.08,{hook_end:.3f})'[v_tit]"
    )

    # Outro CTA card (last outro_seconds)
    outro_start = max(hook_end + 0.5, duration - float(meta["outro_seconds"]))
    fc.append(
        f"[v_tit][5:v]overlay=0:0:enable='between(t,{outro_start:.3f},{duration:.3f})'[v_outro]"
    )

    # Animated glowing red progress bar under the header bar
    fc.append(
        f"color=c=#e50914:s={WIDTH}x6:r={FPS}:d={duration:.3f},format=rgba[pbar_red]"
    )
    fc.append(
        f"[v_outro][pbar_red]overlay=x='-w+(t/{duration:.3f})*w':y=180:shortest=1[v_pbar]"
    )

    # Live countdown timer inside right pill (60s-style countdown to 00:00)
    font_mono = next((p for p in FONT_MONO_CANDIDATES if os.path.exists(p)), "")
    timer_text = (
        f"%{{eif\\:floor(max(0\\,{duration:.2f}-t)/60)\\:d\\:2}}\\:"
        f"%{{eif\\:mod(floor(max(0\\,{duration:.2f}-t))\\,60)\\:d\\:2}}"
    )
    font_arg = f":fontfile='{font_mono}'" if font_mono else ""
    fc.append(
        f"[v_pbar]drawtext=text='{timer_text}'{font_arg}:fontsize=31:fontcolor=white:"
        f"x=884:y=114[v_timer]"
    )

    # Burn word-highlighted English ASS captions
    esc_ass = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
    fc.append(f"[v_timer]subtitles='{esc_ass}',format=yuv420p[vout]")

    # Audio processing: clean voice + auto-ducked dark ambient bed + loudness normalization
    fc.append(
        "[0:a]highpass=f=75,acompressor=threshold=-20dB:ratio=3:attack=8:release=120,"
        "volume=1.18,asplit=2[voice_main][voice_sc]"
    )
    fc.append(
        f"[1:a]atrim=0:{duration:.3f},asetpts=PTS-STARTPTS,volume=0.38[bed_raw]"
    )
    fc.append(
        "[bed_raw][voice_sc]sidechaincompress=threshold=0.04:ratio=7:attack=35:release=320[bed_duck]"
    )
    fc.append(
        "[voice_main][bed_duck]amix=inputs=2:duration=first:dropout_transition=2,"
        "loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
    )

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        *inputs,
        "-filter_complex",
        ";".join(fc),
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-t",
        f"{duration:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(output_mp4),
    ]
    run_cmd(cmd, "final Masked Files assembly")
    return output_mp4


def main() -> None:
    parser = argparse.ArgumentParser(description="Masked Files Automated Reels Editor")
    parser.add_argument("--host", type=Path, help="Single talking masked host MP4")
    parser.add_argument("--clips-dir", type=Path, help="Folder of multiple short host clips")
    parser.add_argument("--evidence-dir", type=Path, help="Folder of real evidence images")
    parser.add_argument("--episode", type=Path, help="Optional episode.json metadata file")
    parser.add_argument("--music", type=Path, help="Optional custom background music file")
    parser.add_argument("--subtitles-json", type=Path, help="Optional precomputed word timestamps JSON")
    parser.add_argument("--output", type=Path, default=Path("masked_files_output.mp4"))
    parser.add_argument("--layout", choices=["pip", "cutaway"], default="pip")
    parser.add_argument("--whisper-model", default="base.en")
    parser.add_argument("--trim-silence", action="store_true")
    parser.add_argument("--keep-temp", action="store_true")
    args = parser.parse_args()

    work_dir = Path(tempfile.mkdtemp(prefix="masked_files_"))
    try:
        print("[1/5] Preparing masked host footage...")
        norm_host = normalize_host_video(
            args.host, args.clips_dir, work_dir / "host_norm.mp4", args.trim_silence
        )
        duration = probe_duration(norm_host)
        print(f"      Normalized host duration: {duration:.2f}s")

        print("[2/5] Loading episode plan & evidence images...")
        meta = load_episode_manifest(args.episode, args.evidence_dir, duration)
        print(f"      Found {len(meta['evidence'])} evidence image(s).")

        print("[3/5] Generating word-level English captions...")
        words = transcribe_words(norm_host, args.whisper_model, args.subtitles_json)
        print(f"      Transcribed {len(words)} words.")
        ass_path = build_ass_subtitles(words, work_dir / "captions.ass")

        print("[4/5] Rendering Masked Files documentary edit...")
        assemble_video(
            norm_host,
            meta,
            ass_path,
            args.output,
            layout=args.layout,
            music_path=args.music,
            work_dir=work_dir,
        )
        print(f"[5/5] DONE -> {args.output.resolve()}")
    finally:
        if not args.keep_temp:
            shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
