"""Apply Windows-only patches needed to JIT-compile gsplat against torch cu128."""

from __future__ import annotations

import os
from pathlib import Path


def patch_torch_small() -> None:
    import torch  # type: ignore[import-not-found]

    path = (
        Path(torch.__file__).resolve().parent
        / "include"
        / "c10"
        / "cuda"
        / "CUDACachingAllocator.h"
    )
    text = path.read_text(encoding="utf-8")
    if "bool small_" in text:
        print("torch small_ patch already applied", path)
        return
    if "bool small," not in text:
        print("torch header layout unexpected; skip small patch", path)
        return
    text = text.replace("bool small,", "bool small_", 1)
    text = text.replace("is_small_pool(small)", "is_small_pool(small_)", 1)
    path.write_text(text, encoding="utf-8")
    print("applied torch small_ patch", path)


def patch_gsplat_backend() -> None:
    import gsplat  # type: ignore[import-not-found]

    path = Path(gsplat.__file__).resolve().parent / "cuda" / "_backend.py"
    text = path.read_text(encoding="utf-8")
    changed = False

    old_flags = 'extra_cflags = [opt_level, "-Wno-attributes"]'
    new_flags = 'extra_cflags = [opt_level] if os.name == "nt" else [opt_level, "-Wno-attributes"]'
    if new_flags not in text and old_flags in text:
        text = text.replace(old_flags, new_flags, 1)
        changed = True
        print("applied gsplat MSVC cflags patch")
    else:
        print("gsplat MSVC cflags ok")

    # Prefer a warm .pyd/.lib/.so without re-entering torch JIT (needs cl.exe).
    warm_marker = "SPLATVR_WARM_PYD_LOAD"
    if warm_marker not in text:
        old_block = """        if (
            os.path.exists(os.path.join(build_dir, f"{name}.so"))
            or os.path.exists(os.path.join(build_dir, f"{name}.lib"))
            or os.path.exists(os.path.join(build_dir, f"{name}.pyd"))
        ):
            # If the build exists, we assume the extension has been built
            # and we can load it.
            _C = load_extension(
                name=name,
                sources=sources,
                extra_cflags=extra_cflags,
                extra_cuda_cflags=extra_cuda_cflags,
                extra_include_paths=extra_include_paths,
                build_directory=build_dir,
                verbose=VERBOSE,
            )"""
        # Also match the pre-.pyd-patch variant.
        old_block_orig = (
            '        if os.path.exists(os.path.join(build_dir, f"{name}.so"))'
            " or os.path.exists(\n"
            '            os.path.join(build_dir, f"{name}.lib")\n'
            "        ):\n"
            "            # If the build exists, we assume the extension has been built\n"
            "            # and we can load it.\n"
            "            _C = load_extension(\n"
            "                name=name,\n"
            "                sources=sources,\n"
            "                extra_cflags=extra_cflags,\n"
            "                extra_cuda_cflags=extra_cuda_cflags,\n"
            "                extra_include_paths=extra_include_paths,\n"
            "                build_directory=build_dir,\n"
            "                verbose=VERBOSE,\n"
            "            )"
        )
        new_block = (
            f"        # {warm_marker}: load warm .pyd without cl.exe/JIT.\n"
            "        if (\n"
            '            os.path.exists(os.path.join(build_dir, f"{name}.so"))\n'
            '            or os.path.exists(os.path.join(build_dir, f"{name}.lib"))\n'
            '            or os.path.exists(os.path.join(build_dir, f"{name}.pyd"))\n'
            "        ):\n"
            "            _C = _import_module_from_library(name, build_dir, True)"
        )
        if old_block in text:
            text = text.replace(old_block, new_block, 1)
            changed = True
            print("applied gsplat warm .pyd load patch")
        elif old_block_orig in text:
            text = text.replace(old_block_orig, new_block, 1)
            changed = True
            print("applied gsplat warm .pyd load patch (orig)")
        else:
            print("gsplat warm load layout unexpected; skip")
    else:
        print("gsplat warm .pyd load ok")

    if changed:
        path.write_text(text, encoding="utf-8")


def main() -> int:
    if os.name != "nt":
        print("non-Windows: no patches")
        return 0
    patch_torch_small()
    patch_gsplat_backend()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
