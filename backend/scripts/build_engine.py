#!/usr/bin/env python3
"""Compile the vendored MIT catan-analysis-engine C++20 shared library for HexReview."""

from __future__ import annotations

import concurrent.futures
import ctypes
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
CAE_DIR = BACKEND / "third_party" / "catan_analysis_engine"
THIRD_PARTY = BACKEND / "third_party"
BRIDGE = BACKEND / "catan_review" / "cae_bridge.cpp"

CAE_SOURCES = [
    "src/accuracy.cpp",
    "src/arena.cpp",
    "src/belief.cpp",
    "src/bits.cpp",
    "src/elites.cpp",
    "src/expert.cpp",
    "src/game.cpp",
    "src/golden.cpp",
    "src/map_elites.cpp",
    "src/mcts.cpp",
    "src/random_player.cpp",
    "src/record.cpp",
    "src/replay.cpp",
    "src/review.cpp",
    "src/setup_review.cpp",
    "src/winrate.cpp",
    "src/zoo.cpp",
]


def output_lib_path() -> Path:
    system = platform.system()
    if system == "Darwin":
        name = "_cae_engine.dylib"
    elif system == "Windows":
        name = "_cae_engine.dll"
    else:
        name = "_cae_engine.so"
    return BACKEND / "catan_review" / name


def find_compiler() -> str | None:
    env_cxx = os.environ.get("CXX")
    candidates = [env_cxx] if env_cxx else []
    candidates.extend(["c++", "clang++", "g++"])
    for cand in candidates:
        if not cand:
            continue
        path = shutil.which(cand)
        if path:
            return path
    return None


def main() -> int:
    cxx = find_compiler()
    out_path = output_lib_path()
    if cxx is None:
        print(
            "WARNING: No C++20 compiler (clang++/g++/c++) found; skipping native engine build. "
            "HexReview will use the slower pure-Python fallback.",
            file=sys.stderr,
        )
        return 0

    sources = [CAE_DIR / rel for rel in CAE_SOURCES] + [BRIDGE]
    missing = [str(s) for s in sources if not s.exists()]
    if missing:
        print(f"ERROR: Missing engine source files: {missing}", file=sys.stderr)
        return 1

    common_flags = [
        "-O3",
        "-std=c++20",
        "-fPIC",
        "-pthread",
        f"-I{CAE_DIR / 'include'}",
        f"-I{THIRD_PARTY}",
    ]

    workers = max(1, min(os.cpu_count() or 4, len(sources)))
    print(f"Building native C++20 Catan engine ({out_path.name}) with {Path(cxx).name} ({workers} threads)...")

    with tempfile.TemporaryDirectory(prefix="hexreview_cae_") as tmpdir:
        tmp = Path(tmpdir)

        def compile_one(src: Path) -> tuple[Path, int, str]:
            obj = tmp / f"{src.stem}.o"
            cmd = [cxx, *common_flags, "-c", str(src), "-o", str(obj)]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            return obj, proc.returncode, proc.stderr

        objs: list[Path] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            for obj, rc, err in ex.map(compile_one, sources):
                if rc != 0:
                    print(f"ERROR compiling {obj.stem}.cpp:\n{err}", file=sys.stderr)
                    return rc
                objs.append(obj)

        link_cmd = [cxx, "-O3", "-pthread"]
        if platform.system() == "Darwin":
            link_cmd.append("-dynamiclib")
        else:
            link_cmd.append("-shared")
        link_cmd.extend(["-o", str(out_path), *(str(o) for o in objs)])
        link_proc = subprocess.run(link_cmd, capture_output=True, text=True)
        if link_proc.returncode != 0:
            print(f"ERROR linking {out_path.name}:\n{link_proc.stderr}", file=sys.stderr)
            return link_proc.returncode

    size_kb = out_path.stat().st_size / 1024.0
    print(f"Built {out_path} ({size_kb:.0f} KB)")

    lib = ctypes.CDLL(str(out_path))
    lib.cae_init.argtypes = [ctypes.c_char_p]
    lib.cae_init.restype = ctypes.c_int
    elites_path = CAE_DIR / "data" / "elites.json"
    loaded = lib.cae_init(str(elites_path).encode("utf-8"))
    if loaded <= 0:
        print(f"ERROR: Failed to initialize elites from {elites_path} (rc={loaded})", file=sys.stderr)
        return 1
    print(f"Verified engine load: {loaded} MAP-Elites bots initialized.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
