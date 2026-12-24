"""Boundary for the local FFprobe executable."""

import json
import math
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .local_files import local_path


@dataclass(frozen=True)
class VideoMetadata:
    width: int
    height: int
    codec: str
    duration: float | None
    frame_rate: str | None
    rotation: int
    probe_version: str


def ffprobe_executable() -> str:
    filename = "ffprobe.exe" if os.name == "nt" else "ffprobe"
    override = os.environ.get("SPLATVR_FFPROBE")
    if override:
        path = Path(override)
        if not path.is_absolute() or (os.name == "nt" and path.suffix.lower() != ".exe"):
            raise ValueError("Set SPLATVR_FFPROBE to a full local executable path.")
        executable = local_path(path)
        if executable.is_file():
            return str(executable)
    else:
        for directory in os.get_exec_path():
            folder = Path(directory)
            if not folder.is_absolute():
                continue
            try:
                executable = local_path(folder / filename)
                if executable.is_file():
                    return str(executable)
            except (OSError, ValueError):
                continue
    raise FileNotFoundError("FFprobe is required. See the Windows setup instructions.")


def probe_video(path: Path, *, executable: str | None = None) -> VideoMetadata:
    # The source is a checked local file. Restrict both protocol and demuxer,
    # and prevent MOV external data references from resolving.
    args = [
        executable or ffprobe_executable(),
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-f",
        "mov",
        "-enable_drefs",
        "0",
        "-select_streams",
        "V:0",
        "-show_entries",
        "stream=codec_name,width,height,avg_frame_rate,duration:"
        "stream_side_data=rotation:format=duration:program_version=version",
        "-of",
        "json",
        "-i",
        str(path),
    ]
    try:
        result = subprocess.run(  # noqa: S603 - trusted executable and separate local arguments
            args,
            check=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError("FFprobe timed out while reading the video.") from error
    except subprocess.CalledProcessError as error:
        raise ValueError("FFprobe could not read the MP4/MOV container.") from error

    try:
        data = json.loads(result.stdout)
        stream = data["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
        codec = str(stream["codec_name"])
        seconds = stream.get("duration", data.get("format", {}).get("duration"))
        duration = None if seconds in (None, "N/A") else float(seconds)
        rate = stream.get("avg_frame_rate")
        rotation = next(
            (
                int(side["rotation"])
                for side in stream.get("side_data_list", [])
                if "rotation" in side
            ),
            0,
        )
        metadata = VideoMetadata(
            width,
            height,
            codec,
            duration,
            None if rate == "0/0" else rate,
            rotation,
            str(data["program_version"]["version"]),
        )
    except (IndexError, KeyError, TypeError, ValueError) as error:
        raise ValueError(
            "FFprobe found no usable video stream or returned invalid metadata."
        ) from error

    if min(width, height) <= 0 or not codec:
        raise ValueError("FFprobe did not report positive dimensions and a codec.")
    if duration is not None and (not math.isfinite(duration) or duration < 0):
        raise ValueError("FFprobe returned an invalid duration.")
    return metadata
