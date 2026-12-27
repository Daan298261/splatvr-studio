"""Brush training checkpoints for backends that call Brush directly (LingBot-Map).

The native OOOSplat engine records intermediate Brush exports itself (engine
patch 0003, ADR 0007). LingBot-Map runs launch the same Brush executable from
Python, which exported only the final step, so a stop late in training threw the
whole training stage away. This module mirrors the engine's rules:

- export every total/5 steps when the total is divisible by 5 and the interval
  is at least 1,000 steps;
- copy each completed intermediate export (scene.ply) to
  checkpoints/step-N.ply and record it in checkpoints/checkpoint.json, bound to
  a fingerprint of the Brush arguments and the dataset;
- resume only from a checkpoint whose fingerprint matches exactly, through
  Brush's init.ply override, --start-iter and a continued mean learning-rate
  schedule.

Optimizer moments are not stored in a PLY, so a resumed training is close to,
not bit-identical with, an uninterrupted one.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import threading
from collections.abc import Sequence
from pathlib import Path

DIRECTORY = "checkpoints"
RESUME_DATASET = "resume-dataset"
MANIFEST = "checkpoint.json"
COMPLETE = "training-complete.json"
PERIODS = 5
MIN_INTERVAL = 1000
FORMAT = 1
CONTENT_HASH_LIMIT = 16 * 1024 * 1024
LR_MEAN = 2e-5
LR_MEAN_END = 2e-7

_SCALARS = {
    "char": 1,
    "uchar": 1,
    "int8": 1,
    "uint8": 1,
    "short": 2,
    "ushort": 2,
    "int16": 2,
    "uint16": 2,
    "int": 4,
    "uint": 4,
    "float": 4,
    "int32": 4,
    "uint32": 4,
    "float32": 4,
    "double": 8,
    "float64": 8,
}


def interval(total: int) -> int | None:
    """Steps between checkpoints, or None when only the final export is kept."""
    if total > 0 and total % PERIODS == 0 and total // PERIODS >= MIN_INTERVAL:
        return total // PERIODS
    return None


def with_checkpoints(command: Sequence[str], total: int) -> list[str]:
    """Return the Brush command exporting every checkpoint interval, if the plan allows."""
    args = list(command)
    step = interval(total)
    if step is None or "--export-every" not in args:
        return args
    index = args.index("--export-every") + 1
    if index < len(args):
        args[index] = str(step)
    return args


def export_succeeded_iteration(line: str, export_name: str = "scene.ply") -> int | None:
    """Parse Brush's export line, e.g. 'Export succeeded in 0.08s: iteration 8000, scene.ply'."""
    _, marker, rest = line.partition("Export succeeded in ")
    if not marker:
        return None
    _, marker, rest = rest.partition(": iteration ")
    if not marker:
        return None
    iteration, comma, destination = rest.partition(", ")
    if not comma or not destination.strip().startswith(export_name):
        return None
    if not iteration or not iteration.isascii() or not iteration.isdigit():
        return None
    return int(iteration)


def complete_ply(path: Path) -> bool:
    """True when path is a binary little-endian PLY of exactly its declared length."""
    try:
        length = path.stat().st_size
        with path.open("rb") as stream:
            header = 0
            body = 0
            count = 0
            first = True
            while True:
                raw = stream.readline(4096)
                if not raw or header > 1024 * 1024:
                    return False
                header += len(raw)
                words = raw.decode("ascii", errors="replace").split()
                if first:
                    if words != ["ply"]:
                        return False
                    first = False
                    continue
                if words[:1] == ["format"]:
                    if words[1:2] != ["binary_little_endian"]:
                        return False
                elif words[:1] == ["element"] and len(words) == 3:
                    count = int(words[2])
                elif words[:2] == ["property", "list"]:
                    return False
                elif words[:1] == ["property"] and len(words) == 3:
                    size = _SCALARS.get(words[1])
                    if size is None:
                        return False
                    body += count * size
                elif words == ["end_header"]:
                    break
    except (OSError, ValueError):
        return False
    return body > 0 and header + body == length


def _hash_tree(digest: hashlib._Hash, root: Path, directory: Path) -> None:
    for entry in sorted(os.scandir(directory), key=lambda item: item.name):
        path = Path(entry.path)
        relative = path.relative_to(root)
        digest.update(relative.as_posix().encode("utf-8"))
        digest.update(b"\0")
        if entry.is_dir(follow_symlinks=False):
            _hash_tree(digest, root, path)
            continue
        length = entry.stat(follow_symlinks=False).st_size
        digest.update(struct.pack("<Q", length))
        media = relative.parts[0] in {"images", "masks"}
        if not media and length <= CONTENT_HASH_LIMIT:
            digest.update(path.read_bytes())


def fingerprint(args: Sequence[str], dataset: Path) -> str:
    """Identity of a training plan: arguments except the dataset, plus the dataset tree."""
    digest = hashlib.sha256()
    digest.update(b"splatvr-lingbot-brush-checkpoint\0")
    digest.update(struct.pack("<I", FORMAT))
    for arg in list(args)[:-1]:
        digest.update(str(arg).encode("utf-8"))
        digest.update(b"\0")
    _hash_tree(digest, dataset, dataset)
    return digest.hexdigest()


def _step_name(iteration: int) -> str:
    return f"step-{iteration}.ply"


def record(output: Path, plan: str, iteration: int, total: int, source: Path) -> None:
    """Copy one completed intermediate export and make it the current checkpoint."""
    directory = output / DIRECTORY
    directory.mkdir(parents=True, exist_ok=True)
    name = _step_name(iteration)
    part = directory / f"{name}.part"
    shutil.copyfile(source, part)
    if not complete_ply(part):
        part.unlink(missing_ok=True)
        raise OSError("incomplete Brush export")
    os.replace(part, directory / name)
    manifest = {
        "format": FORMAT,
        "fingerprint": plan,
        "iteration": iteration,
        "total": total,
        "file": name,
    }
    staged = directory / f"{MANIFEST}.part"
    staged.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    os.replace(staged, directory / MANIFEST)
    for other in directory.iterdir():
        if other.name.startswith("step-") and other.name != name:
            other.unlink(missing_ok=True)


def mark_complete(output: Path, plan: str, total: int) -> None:
    """Record that the final export finished, so a later failure can reuse it."""
    directory = output / DIRECTORY
    directory.mkdir(parents=True, exist_ok=True)
    staged = directory / f"{COMPLETE}.part"
    staged.write_text(
        json.dumps({"format": FORMAT, "fingerprint": plan, "total": total}) + "\n",
        encoding="utf-8",
    )
    os.replace(staged, directory / COMPLETE)


def training_complete(output: Path, plan: str, total: int, export_name: str = "scene.ply") -> bool:
    try:
        data = json.loads((output / DIRECTORY / COMPLETE).read_text("utf-8"))
    except (OSError, ValueError):
        return False
    return (
        isinstance(data, dict)
        and data.get("format") == FORMAT
        and data.get("fingerprint") == plan
        and data.get("total") == total
        and complete_ply(output / export_name)
    )


def latest(output: Path, plan: str, total: int) -> tuple[int, Path] | None:
    """The newest checkpoint that belongs to exactly this plan."""
    directory = output / DIRECTORY
    try:
        manifest = json.loads((directory / MANIFEST).read_text("utf-8"))
        iteration = int(manifest["iteration"])
        name = str(manifest["file"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    path = directory / name
    if (
        manifest.get("format") == FORMAT
        and manifest.get("fingerprint") == plan
        and manifest.get("total") == total
        and 0 < iteration < total
        and name == _step_name(iteration)
        and complete_ply(path)
    ):
        return iteration, path
    return None


def _link_or_copy(source: str, target: str) -> str:
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)
    return target


def resume_dataset(output: Path, dataset: Path, checkpoint: Path) -> Path:
    """Build resume-dataset/: the dataset with the checkpoint as Brush's init.ply."""
    shadow = output / RESUME_DATASET
    if shadow.exists():
        shutil.rmtree(shadow)
    shutil.copytree(dataset, shadow, copy_function=_link_or_copy)
    init = shadow / "init.ply"
    init.unlink(missing_ok=True)
    _link_or_copy(str(checkpoint), str(init))
    return shadow


def _arg_value(args: list[str], key: str) -> float | None:
    if key not in args:
        return None
    index = len(args) - 1 - args[::-1].index(key)
    try:
        return float(args[index + 1])
    except (IndexError, ValueError):
        return None


def _set_arg(args: list[str], key: str, value: str) -> None:
    if key in args:
        index = len(args) - 1 - args[::-1].index(key)
        if index + 1 < len(args):
            args[index + 1] = value
            return
    args[1:1] = [key, value]  # keep the executable first


def resume_args(command: Sequence[str], start: int, total: int, shadow: Path) -> list[str]:
    """Add --start-iter, the shadow dataset and the continued mean learning-rate schedule.

    Brush restarts its step counter at zero and decays the mean learning rate as
    lr * d^(k-1). Starting at lr * d^start and ending at lr * d^(start + total)
    keeps d, so the resumed steps follow the original schedule.
    """
    args = [str(arg) for arg in command]
    lr = _arg_value(args, "--lr-mean")
    end = _arg_value(args, "--lr-mean-end")
    lr = LR_MEAN if lr is None else lr
    end = LR_MEAN_END if end is None else end
    if lr > 0 and end > 0 and total > 0:
        decay = (end / lr) ** (1 / total)
        _set_arg(args, "--lr-mean", repr(lr * decay**start))
        _set_arg(args, "--lr-mean-end", repr(lr * decay ** (start + total)))
    if args:
        args[-1] = str(shadow)
    return [args[0], "--start-iter", str(start), *args[1:]] if args else args


def clear(output: Path) -> None:
    """Remove checkpoint state after the result is published."""
    for name in (DIRECTORY, RESUME_DATASET):
        shutil.rmtree(output / name, ignore_errors=True)


class ExportWatcher:
    """Watch the run log for Brush exports and keep the newest intermediate checkpoint.

    Copies run on this thread, never on the training process. Any failure only
    costs resumability; training and its result are unaffected.
    """

    def __init__(
        self,
        log: Path,
        output: Path,
        plan: str,
        total: int,
        *,
        offset: int = 0,
        export_name: str = "scene.ply",
        poll_s: float = 1.0,
    ) -> None:
        self.log = log
        self.output = output
        self.plan = plan
        self.total = total
        self.offset = offset
        self.export_name = export_name
        self.poll_s = poll_s
        self.recorded: list[int] = []
        self._pending = b""
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=120)
        self.poll()

    def poll(self) -> None:
        try:
            with self.log.open("rb") as stream:
                stream.seek(self.offset)
                chunk = stream.read()
        except OSError:
            return
        self.offset += len(chunk)
        data = self._pending + chunk
        lines = data.split(b"\n")
        self._pending = lines.pop()
        for raw in lines:
            self._handle(raw.decode("utf-8", errors="replace"))

    def _handle(self, line: str) -> None:
        iteration = export_succeeded_iteration(line, self.export_name)
        if iteration is None:
            return
        try:
            if iteration >= self.total:
                mark_complete(self.output, self.plan, self.total)
            elif interval(self.total) is not None and iteration not in self.recorded:
                record(
                    self.output,
                    self.plan,
                    iteration,
                    self.total,
                    self.output / self.export_name,
                )
                self.recorded.append(iteration)
        except OSError:
            return

    def _run(self) -> None:
        while not self._stop.wait(self.poll_s):
            self.poll()
