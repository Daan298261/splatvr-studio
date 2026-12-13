"""Assemble the offline Windows installer from already provisioned local files."""

import argparse
import json
import shutil
import sys
import sysconfig
import zipfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from splatvr_studio.local_files import local_path
from splatvr_studio.reconstruction import file_sha256

UPSTREAM_COMMIT = "d6ae37b46d507f67889a8da66070ae7f69556769"
# splatstudio.exe is the d6ae37b debug CLI rebuilt with these reviewed patches, applied in
# order (ADR 0004 resume, ADR 0005 optimised parallel ERP conversion, ADR 0007 checkpoints,
# ADR 0009 Wave 1 processing speed, ADR 0010 Wave 2 panorama training & ERP LUT/JPEG speed,
# ADR 0011 Wave 3 global_mapper, Caspar/BA tuning, fixed-point ERP LUT, packet ffprobe & hardlinks,
# ADR 0012 Wave 4 multi-input folder cross-clip pair cap, vocab-tree retrieval & collection budget,
# ADR 0013 Wave 5 optional auto-masking with Brush --alpha-mode masked,
# ADR 0014 Wave 6 detail/sharpness Ultra stack,
# ADR 0015 Wave 6B Catmull-Rom bicubic ERP LUT).
UPSTREAM_PATCHES = {
    "upstream-patches/ooosplat/0001-cli-resume.patch": (
        "6f53c0b5d7eee22a10ef6151019ae9f1926e70eef6342f39b844bce172198c0f"
    ),
    "upstream-patches/ooosplat/0002-erp-parallel-conversion.patch": (
        "3079ac64ab4cea7314f793fd53d4197951f387e1a07b45e2fa9858bffca7711c"
    ),
    "upstream-patches/ooosplat/0003-brush-training-checkpoints.patch": (
        "d08366c3f461960be27ebd7d036136042743e20eadc2203748f4089761ce29cd"
    ),
    "upstream-patches/ooosplat/0004-wave1-processing-speed.patch": (
        "9989031ead5de9f06f1198d6cd49ed161d2f6848b0357d2f8afff344cc255ae0"
    ),
    "upstream-patches/ooosplat/0005-wave2-panorama-erp-speed.patch": (
        "3d98e58b5425f6d3b4087b1ac4818b7338e50de77fdab077e85cc9057d49187b"
    ),
    "upstream-patches/ooosplat/0006-wave3-conversion-speed.patch": (
        "d8d3f550fbfd866dc0f677dc80254c463c9903b2d3ef5a77010d5b74111956e8"
    ),
    "upstream-patches/ooosplat/0007-wave4-multi-input.patch": (
        "7c1376ab208eaa6b7344b795b13550cf232707e0a025e7a9cab1ea2845c8d70c"
    ),
    "upstream-patches/ooosplat/0008-wave5-auto-masking.patch": (
        "f2fb2399c3aef4ee9c75aadfcdc1b6e1106c3b52c93c99f7f55980fce04a65f2"
    ),
    "upstream-patches/ooosplat/0009-wave6-detail-sharpness.patch": (
        "2f5ad0f9959ac733a7a0b4bfe18e3821980b45fe145cc034137543b82ab3bc30"
    ),
    "upstream-patches/ooosplat/0010-wave6b-bicubic-erp-lut.patch": (
        "86418d82a667f7271ab6a98401fb4667658eaf8efaf9ea3131b3639cf0248dbc"
    ),
}
PINNED = {
    "engines/manifest.json": "6e12d2004af9c075a1f76789a32aea94e2c62c9a2dd54dc08c4eb2e5f81355cd",
    "src-tauri/target/debug/splatstudio.exe": (
        "5cc54a9f1502ac97ebdfa39c6c03ab5191294c690275da5191f3037da134094d"
    ),
    ".cache/html-viewer/runtime.js": (
        "dafdf25da97299dc6135c3000c15f64b3f64b250d5f40ebeb989d2af28460b05"
    ),
    "html-viewer/body.html": "e96ef8e249bb904364355a71583be9acd86788f7f91ffd498cb1287f0fb658a6",
    "html-viewer/style.css": "cc6640e96d981e502d3e8047e96d5fa9c2519087637fa9fcf7395bbfab089d74",
    "LICENSE": "3ddf9be5c28fe27dad143a5dc76eea25222ad1dd68934a047064e56ed2fa40c5",
    "NOTICE": "314693261c5506ab46f65d0f760129a683f5b3f3205f6a3b5760c552fb6dddeb",
}
PYTHON_RUNTIME = (
    "python.exe",
    "pythonw.exe",
    "python3.dll",
    "python311.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "LICENSE.txt",
)
# UX-03 drag-and-drop (ADR 0006): tkdnd's Windows x64 build from the hash-pinned
# tkinterdnd2 wheel (provision with: pip download tkinterdnd2==0.7.0 --no-deps -d .verify/vendor).
DND_WHEEL = (
    ".verify/vendor/tkinterdnd2-0.7.0-py3-none-any.whl",
    "f93d4f5ad439648ba1673f15db3e271cdd08f075c87f43553ffcdde4e634a717",
)
TKDND_LICENSE = (
    "licenses/tkdnd-license.terms",
    "86501f2f0b7dc0ade34deef0cfba930286ec28a12c63949c7417ef53f01aae88",
)
# Wave 5 filmer-cone masking (ADR 0013): NumPy and Pillow in the bundled CPython so
# splatvr_studio.masking works without the optional LingBot venv. Provision with:
#   pip download numpy==2.4.6 pillow==12.3.0 --only-binary=:all: --platform win_amd64
#   --python-version 311 --no-deps -d .verify/vendor
MASKING_WHEELS = (
    (
        ".verify/vendor/numpy-2.4.6-cp311-cp311-win_amd64.whl",
        "1e254a00cdf42b1e4d5b3d68d33af63268d41340d8885df2ab6470f2e1500147",
        "2.4.6",
    ),
    (
        ".verify/vendor/pillow-12.3.0-cp311-cp311-win_amd64.whl",
        "8e95e1385e4998ae9694eeaa4730ba5457ff61185b3a55e2e7bea0880aef452a",
        "12.3.0",
    ),
)
APP_SCRIPTS = (
    "desktop.py",
    "reconstruct.py",
    "collect-poc-exports.py",
    "build-poc-preview.py",
    # Optional LingBot-Map backend (ADR 0008); its environment and weights install on request.
    "lingbot_install.py",
    "lingbot_infer.py",
    "auto_mask.py",
    # Wave 6B optional AI (ADR 0015 / 0016): enhance + ALIKED importer + provisioner.
    "enhance_frames.py",
    "_enhance_worker.py",
    "aliked_colmap.py",
    "wave6b_ai_install.py",
)
# Offline enhance checkpoints (gitignored under .verify/vendor). Provision with:
#   python scripts/wave6b_ai_install.py --skip-packages
ENHANCE_MODELS = (
    (
        ".verify/vendor/enhance-models/NAFNet-REDS-width64.pth",
        "175fe8b3cdf3abedfbc87769779c3d9f491e05bb2e73ea9d627883f90a4b2df3",
        271_756_689,
    ),
    (
        ".verify/vendor/enhance-models/RealESRGAN_x2plus.pth",
        "49fafd45f8fd7aa8d31ab2a22d14d91b536c34494a5cfe31eb5d89c2fa266abb",
        67_061_725,
    ),
)
EXCLUDE_DIRS = {"site-packages", "__pycache__", "test", "tests", "ensurepip", "idlelib"}


def copy_file(source: Path, target: Path, digest: str | None = None) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(local_path(source), target)
    if digest and file_sha256(target) != digest.lower():
        raise ValueError(f"Pinned runtime checksum mismatch: {source.name}")


def copy_tree(source: Path, target: Path) -> None:
    for path in local_path(source).rglob("*"):
        relative = path.relative_to(source)
        if EXCLUDE_DIRS.intersection(relative.parts) or path.suffix in {".pyc", ".pyo"}:
            continue
        if local_path(path).is_file():
            copy_file(path, target / relative)


def extract_wheel(wheel: Path, site_packages: Path) -> None:
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.endswith("/"):
                continue
            normalized = name.replace("\\", "/")
            if ".." in PurePosixPath(normalized).parts:
                raise ValueError(f"Unsafe wheel path: {name}")
            if ".data/" in normalized:
                _prefix, rest = normalized.split(".data/", 1)
                section, _, subpath = rest.partition("/")
                if section not in {"purelib", "platlib"}:
                    continue
                target = site_packages / subpath
            else:
                target = site_packages / normalized
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(name))


def copy_wheel_dist_license(wheel: Path, licenses_dir: Path, basename: str) -> None:
    chosen: str | None = None
    chosen_depth = 10_000
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            normalized = name.replace("\\", "/")
            if ".dist-info/licenses/" not in normalized.lower():
                continue
            leaf = PurePosixPath(normalized).name
            if not leaf.upper().startswith("LICENSE"):
                continue
            depth = len(PurePosixPath(normalized).parts)
            if depth < chosen_depth:
                chosen, chosen_depth = name, depth
        if chosen:
            licenses_dir.mkdir(parents=True, exist_ok=True)
            (licenses_dir / basename).write_bytes(archive.read(chosen))


def copy_masking_wheels(repo: Path, runtime: Path, app: Path) -> dict[str, dict[str, str]]:
    site = runtime / "Lib/site-packages"
    licences = app / "vendor/licenses"
    vendor_meta: dict[str, dict[str, str]] = {}
    for relative, digest, version in MASKING_WHEELS:
        wheel = local_path(repo / relative)
        if not wheel.is_file() or file_sha256(wheel) != digest:
            raise ValueError("Provision the pinned masking wheels (see MASKING_WHEELS).")
        extract_wheel(wheel, site)
        dist_name = PurePosixPath(relative).name.split("-", 1)[0]
        copy_wheel_dist_license(
            wheel,
            licences,
            f"{dist_name}-{version}-LICENSE.txt",
        )
        vendor_meta[dist_name] = {"version": version, "wheelSha256": digest}
    return vendor_meta


def copy_enhance_models(repo: Path, payload: Path) -> dict[str, dict[str, str]]:
    """Embed pinned offline enhance weights when the build cache is provisioned."""
    meta: dict[str, dict[str, str]] = {}
    missing: list[str] = []
    target_root = payload / "enhance-models"
    for relative, digest, size in ENHANCE_MODELS:
        source = local_path(repo / relative)
        if not source.is_file():
            missing.append(relative)
            continue
        if source.stat().st_size != size or file_sha256(source) != digest:
            raise ValueError(f"Enhance weight digest/size mismatch: {relative}")
        name = PurePosixPath(relative).name
        copy_file(source, target_root / name, digest)
        meta[name] = {"sha256": digest, "bytes": str(size)}
    if missing and meta:
        raise ValueError(
            "Partial enhance-models cache; provision both weights "
            "(scripts/wave6b_ai_install.py --skip-packages)."
        )
    if not meta:
        # CI / incomplete build cache: installer still builds; enhance stays fail-closed.
        return {}
    notices = payload / "app" / "vendor" / "licenses"
    notices.mkdir(parents=True, exist_ok=True)
    (notices / "enhance-models-NOTICE.txt").write_text(
        "NAFNet-REDS-width64.pth — MIT (megvii-research/NAFNet)\n"
        "RealESRGAN_x2plus.pth — BSD-3-Clause (xinntao/Real-ESRGAN)\n"
        "Pinned URLs and SHA-256 live in splatvr_studio.enhance.WEIGHTS / ENHANCE_MODELS.\n",
        encoding="utf-8",
    )
    # Optional ALIKED/LightGlue caches (sizes vary by mirror; copy when present).
    feature_src = repo / ".verify" / "vendor" / "feature-models"
    feature_dst = payload / "feature-models"
    if feature_src.is_dir():
        for path in sorted(feature_src.iterdir()):
            if path.is_file() and path.stat().st_size > 1024:
                copy_file(path, feature_dst / path.name)
                meta[f"feature/{path.name}"] = {
                    "sha256": file_sha256(feature_dst / path.name),
                    "bytes": str(path.stat().st_size),
                }
    return meta


def copy_tkdnd(repo: Path, app: Path) -> None:
    wheel = local_path(repo / DND_WHEEL[0])
    if not wheel.is_file() or file_sha256(wheel) != DND_WHEEL[1]:
        raise ValueError("Provision the pinned tkinterdnd2 wheel (see DND_WHEEL).")
    prefix = "tkinterdnd2/tkdnd/win-x64/"
    with zipfile.ZipFile(wheel) as archive:
        names = [n for n in archive.namelist() if n.startswith(prefix) and not n.endswith(".lib")]
        if not any(n.endswith(".dll") for n in names):
            raise ValueError("The tkinterdnd2 wheel has no Windows x64 tkdnd build.")
        for name in names:
            target = app / "vendor/tkdnd" / PurePosixPath(name).name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(name))
        license_text = archive.read("tkinterdnd2-0.7.0.dist-info/licenses/LICENSE")
    (app / "vendor/licenses").mkdir(parents=True, exist_ok=True)
    (app / "vendor/licenses/tkinterdnd2-LICENSE.txt").write_bytes(license_text)
    copy_file(
        repo / TKDND_LICENSE[0], app / "vendor/licenses/tkdnd-license.terms", TKDND_LICENSE[1]
    )


def copy_colmap(upstream: Path, backend: Path) -> None:
    relative = "engines/colmap"
    sums = backend / relative / "SHA256SUMS"
    for row in sums.read_text(encoding="utf-8").splitlines():
        digest, filename = row.split(maxsplit=1)
        parts = PurePosixPath(filename).parts
        if (
            not parts
            or ".." in parts
            or filename != "/".join(parts)
            or ":" in filename
            or "\\" in filename
        ):
            raise ValueError("Invalid path in the pinned COLMAP inventory.")
        copy_file(upstream.joinpath(relative, *parts), backend.joinpath(relative, *parts), digest)


def stage(upstream: Path, destination: Path, viewer_runtime: Path) -> None:
    if sys.version_info[:3] != (3, 11, 9) or sysconfig.get_platform() != "win-amd64":
        raise ValueError(
            "Installer staging requires official Windows x64 CPython 3.11.9 with Tcl/Tk."
        )
    repo = Path(__file__).resolve().parents[1]
    upstream, destination = local_path(upstream), local_path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    python = local_path(Path(sys.base_prefix))
    with TemporaryDirectory(prefix="installer-", dir=destination.parent) as temporary:
        payload = Path(temporary) / "payload"
        runtime = payload / "runtime"
        app = payload / "app"
        backend = payload / "backend"
        for filename in PYTHON_RUNTIME:
            copy_file(python / filename, runtime / filename)
        for folder in ("Lib", "DLLs", "tcl"):
            copy_tree(python / folder, runtime / folder)
        (runtime / "python311._pth").write_text(
            ".\nLib\nLib/site-packages\nDLLs\n../app\n../app/scripts\n",
            encoding="ascii",
        )
        copy_tree(repo / "src/splatvr_studio", app / "splatvr_studio")
        for script in APP_SCRIPTS:
            copy_file(repo / "scripts" / script, app / "scripts" / script)
        masking_vendor = copy_masking_wheels(repo, runtime, app)
        copy_tkdnd(repo, app)
        enhance_vendor = copy_enhance_models(repo, payload)
        for filename, digest in PINNED.items():
            source = (
                viewer_runtime
                if filename == ".cache/html-viewer/runtime.js"
                else upstream / filename
            )
            copy_file(source, backend / filename, digest)
        manifest = json.loads((backend / "engines/manifest.json").read_text("utf-8"))
        for entry in manifest["requiredFiles"]:
            filename = entry["path"]
            copy_file(upstream / filename, backend / filename, entry["sha256"])
        copy_colmap(upstream, backend)
        copy_tree(upstream / "licenses", backend / "licenses")
        brush = next(engine for engine in manifest["engines"] if engine["name"] == "Brush")
        for filename, key in (("LICENSE", "licenseSha256"), ("BUILDINFO.json", "buildInfoSha256")):
            relative = f"engines/brush/{filename}"
            copy_file(upstream / relative, backend / relative, brush[key])
        for filename in (
            "INSTALL-INFO.json",
            "UPSTREAM-README.md",
            "UPSTREAM-SHA256SUMS",
        ):
            relative = f"engines/brush/{filename}"
            copy_file(upstream / relative, backend / relative)
        for relative, digest in UPSTREAM_PATCHES.items():
            copy_file(repo / relative, backend / relative, digest)
        copy_file(repo / "docs/INSTALLER.md", payload / "INSTALLER.md")
        receipt = {
            "schemaVersion": 1,
            "upstreamCommit": UPSTREAM_COMMIT,
            "upstreamPatches": sorted(UPSTREAM_PATCHES),
            "python": "3.11.9",
            "vendor": {
                "tkinterdnd2": {"version": "0.7.0", "wheelSha256": DND_WHEEL[1]},
                **masking_vendor,
                **({"enhanceModels": enhance_vendor} if enhance_vendor else {}),
            },
            "files": {
                path.relative_to(payload).as_posix(): file_sha256(path)
                for path in sorted(payload.rglob("*"))
                if path.is_file()
            },
        }
        (payload / "payload.json").write_text(
            json.dumps(receipt, indent=2) + "\n", encoding="utf-8"
        )
        payload.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("viewer_runtime", type=Path)
    options = parser.parse_args()
    stage(options.upstream, options.destination, options.viewer_runtime)
