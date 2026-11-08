import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from tools.toolkit_support import schema, prop, result, path_arg
from tools.vision_support import image_payload, describe

SCHEMA = schema("analyze_video", "Analyze a local video using sampled ffmpeg frames and the vision model. Default: first 60 seconds. Visual sampling only, no audio transcription.", {
    "path": prop(), "pergunta": prop(), "frames": prop("integer", minimum=1, maximum=12),
    "start_seconds": prop("number"), "duration_seconds": prop("number"),
}, ["path"])


def _ffmpeg():
    configured = os.environ.get("VERNA_FFMPEG") or shutil.which("ffmpeg")
    if configured:
        return configured
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def run(args):
    path = path_arg(args)
    if not path.is_file():
        raise ValueError("video file not found")
    count = max(1, min(12, int(args.get("frames", 6))))
    start = float(args.get("start_seconds", 0))
    duration = float(args.get("duration_seconds", 60))
    if not 0 <= start or not 0 < duration <= 3600:
        raise ValueError("start must be nonnegative; duration must be 0..3600 seconds")
    ffmpeg = _ffmpeg()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    probe = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, timeout=20, creationflags=flags)
    match = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", probe.stderr.decode("utf-8", "replace"))
    if match:
        total = int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3])
        if start >= total:
            raise ValueError("start is beyond the end of the video")
        duration = min(duration, total - start)
    timestamps = [start + duration * i / count for i in range(count)]
    payloads, sampled = [], []
    with tempfile.TemporaryDirectory(prefix="verna-frames-") as folder:
        for i, stamp in enumerate(timestamps):
            output = Path(folder) / f"frame-{i}.png"
            proc = subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-ss", str(stamp), "-i", str(path), "-frames:v", "1",
                                   "-vf", "scale=1280:720:force_original_aspect_ratio=decrease", "-y", str(output)],
                                  capture_output=True, timeout=30, creationflags=flags)
            if proc.returncode:
                raise RuntimeError(proc.stderr.decode("utf-8", "replace")[:2000])
            if output.exists():
                payloads.append(image_payload(output))
                sampled.append(stamp)
        if not payloads:
            raise ValueError("ffmpeg extracted no frames")
        question = args.get("pergunta") or "Describe the sequence and important visual events."
        answer = describe(payloads, f"Frames in chronological order at seconds {sampled}. Only these sampled frames are visible; no audio. {question}")
    return result({"path": str(path), "timestamps": sampled, "analysis": answer})
