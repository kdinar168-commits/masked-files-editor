#!/usr/bin/env python3
"""Build a short demo Masked Files episode to showcase the auto-editor pipeline."""

import asyncio
import json
import subprocess
from pathlib import Path

import edge_tts

ART_DIR = Path(
    "/home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/94ffaeed-4350-4d88-a895-794a421acbea"
)
BASE = Path("/home/antigravity/masked-files-editor")
DEMO_DIR = BASE / "demo_input"
EV_DIR = DEMO_DIR / "evidence"
EV_DIR.mkdir(parents=True, exist_ok=True)

SCRIPT_TEXT = (
    "At 2:14 AM, his car was found idling at Mile 94. "
    "The headlights were still on. His phone was sitting on the seat. "
    "Search teams checked the forest for three weeks, and found only one clue: "
    "a hand-drawn map pinned inside his glovebox, pointing miles off the highway. "
    "Follow Masked Files for what happened next."
)


async def make_voice(out_mp3: Path) -> None:
    comm = edge_tts.Communicate(
        SCRIPT_TEXT,
        voice="en-US-ChristopherNeural",
        rate="-3%",
        pitch="-4Hz",
    )
    await comm.save(str(out_mp3))


def run(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(res.stderr[-1500:])


def main() -> None:
    host_img = ART_DIR / "masked_host_demo_1797946709891.jpg"
    ev1_src = ART_DIR / "evidence_photo_demo_1797946719819.jpg"
    ev2_src = ART_DIR / "evidence_map_demo_1797946716675.jpg"

    voice_mp3 = DEMO_DIR / "demo_voice.mp3"
    print("[Demo] Generating English documentary AI voice...")
    asyncio.run(make_voice(voice_mp3))

    # Measure audio duration
    dur = float(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(voice_mp3),
            ],
            text=True,
        ).strip()
    )
    print(f"[Demo] Voice duration: {dur:.2f}s")

    # Turn host image into a subtle moving talking-style MP4 clip
    host_mp4 = DEMO_DIR / "host.mp4"
    n_frames = int(round((dur + 0.5) * 30))
    run(
        [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-i",
            str(host_img),
            "-i",
            str(voice_mp3),
            "-filter_complex",
            (
                f"[0:v]scale=1200:2134:force_original_aspect_ratio=increase,crop=1200:2134,"
                f"zoompan=z='1.02+0.03*sin(on/90)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={n_frames}:s=1080x1920:fps=30,format=yuv420p[vout]"
            ),
            "-map",
            "[vout]",
            "-map",
            "1:a",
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
            str(host_mp4),
        ]
    )

    ev1 = EV_DIR / "01_DEMO_ARCHIVE__mile_94_highway.jpg"
    ev2 = EV_DIR / "02_DEMO_FILE__glovebox_map.jpg"
    ev1.write_bytes(ev1_src.read_bytes())
    ev2.write_bytes(ev2_src.read_bytes())

    episode_json = DEMO_DIR / "episode.json"
    episode_json.write_text(
        json.dumps(
            {
                "brand": "MASKED FILES",
                "case_number": "042",
                "title": "THE VANISHING AT MILE 94",
                "subtitle": "DEMO SAMPLE • ILLUSTRATIVE CASE",
                "cta": "FOLLOW FOR THE NEXT FILE",
                "hook_seconds": 3.2,
                "outro_seconds": 2.4,
                "evidence": [
                    {
                        "file": "evidence/01_DEMO_ARCHIVE__mile_94_highway.jpg",
                        "source": "DEMO ARCHIVE",
                        "caption": "MILE 94 • LAST KNOWN HIGHWAY VIEW",
                        "start": 3.5,
                        "end": 9.2,
                    },
                    {
                        "file": "evidence/02_DEMO_FILE__glovebox_map.jpg",
                        "source": "CASE DEMO FILE",
                        "caption": "GLOVEBOX MAP • UNMARKED TRAIL",
                        "start": 10.6,
                        "end": max(12.2, dur - 2.6),
                    },
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    out_mp4 = ART_DIR / "masked_files_demo.mp4"
    print("[Demo] Running Masked Files auto-editor...")
    run(
        [
            "python3",
            str(BASE / "render_masked_files.py"),
            "--host",
            str(host_mp4),
            "--episode",
            str(episode_json),
            "--output",
            str(out_mp4),
            "--layout",
            "pip",
            "--whisper-model",
            "base.en",
        ]
    )
    print(f"[Demo] Rendered: {out_mp4}")

    # Extract inspection frames
    for name, ts in [
        ("frame_hook.jpg", 1.5),
        ("frame_ev1.jpg", 5.8),
        ("frame_ev2.jpg", 12.2),
        ("frame_outro.jpg", max(1.0, dur - 1.2)),
    ]:
        run(
            [
                "ffmpeg",
                "-y",
                "-ss",
                f"{ts:.2f}",
                "-i",
                str(out_mp4),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(DEMO_DIR / name),
            ]
        )
    print("[Demo] Extracted 4 inspection frames.")


if __name__ == "__main__":
    main()
