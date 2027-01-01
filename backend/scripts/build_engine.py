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
    candidates.extend(["clang++", "c++", "g++"])
    for cand in candidates:
        if not cand:
            continue
        path = shutil.which(cand)
        if path:
            return path
    return None


def _compiler_is_clang(cxx: str) -> bool:
    proc = subprocess.run([cxx, "--version"], capture_output=True, text=True)
    return "clang" in (proc.stdout + proc.stderr).lower()


def _probe_flags(cxx: str, compile_flags: list[str], link_flags: list[str]) -> bool:
    """Verify the compiler + linker accept optional optimization flags on this host."""
    with tempfile.TemporaryDirectory(prefix="hexreview_probe_") as td:
        tdir = Path(td)
        src = tdir / "probe.cpp"
        obj = tdir / "probe.o"
        out = tdir / "probe.so"
        src.write_text("extern \"C\" int hexreview_probe() { return 1; }\n", encoding="utf-8")
        c_proc = subprocess.run([cxx, *compile_flags, "-c", str(src), "-o", str(obj)], capture_output=True, text=True)
        if c_proc.returncode != 0:
            return False
        shared_flag = "-dynamiclib" if platform.system() == "Darwin" else "-shared"
        l_proc = subprocess.run([cxx, *link_flags, shared_flag, str(obj), "-o", str(out)], capture_output=True, text=True)
        return l_proc.returncode == 0


def _detect_opt_flags(cxx: str) -> tuple[list[str], list[str]]:
    """Select aggressive host-native C++20 optimization flags (POPCNT/BMI/NEON + LTO)."""
    base_compile = ["-O3", "-DNDEBUG", "-std=c++20", "-fPIC", "-pthread"]
    base_link = ["-O3", "-pthread"]

    arch_flags: list[str] = []
    if os.environ.get("HEXREVIEW_PORTABLE_BUILD", "").strip() not in ("1", "true", "yes"):
        if platform.system() == "Darwin" and platform.machine().lower() in ("arm64", "aarch64"):
            arch_flags = ["-mcpu=native"]
        else:
            arch_flags = ["-march=native"]
        if not _probe_flags(cxx, [*base_compile, *arch_flags], [*base_link, *arch_flags]):
            arch_flags = []

    lto_flag: list[str] = []
    if os.environ.get("HEXREVIEW_DISABLE_LTO", "").strip() not in ("1", "true", "yes"):
        candidates = ["-flto=thin", "-flto"] if _compiler_is_clang(cxx) else ["-flto=auto", "-flto"]
        for cand in candidates:
            if _probe_flags(cxx, [*base_compile, *arch_flags, cand], [*base_link, *arch_flags, cand]):
                lto_flag = [cand]
                break

    return [*base_compile, *arch_flags, *lto_flag], [*base_link, *arch_flags, *lto_flag]


def main() -> int:
    cxx = find_compiler()
    out_path = output_lib_path()
    if cxx is None:
        install_hint = (
            "Run 'xcode-select --install' on macOS"
            if platform.system() == "Darwin"
            else "Install a C++20 compiler (e.g. 'sudo apt-get install g++' on Debian/Ubuntu)"
        )
        print(
            f"ERROR: No C++20 compiler (c++/clang++/g++) found. "
            f"HexReview requires the native C++20 engine to analyze matches. {install_hint}.",
            file=sys.stderr,
        )
        return 1

    sources = [CAE_DIR / rel for rel in CAE_SOURCES] + [BRIDGE]
    missing = [str(s) for s in sources if not s.exists()]
    if missing:
        print(f"ERROR: Missing engine source files: {missing}", file=sys.stderr)
        return 1

    compile_opt, link_opt = _detect_opt_flags(cxx)
    common_flags = [
        *compile_opt,
        f"-I{CAE_DIR / 'include'}",
        f"-I{THIRD_PARTY}",
    ]

    workers = max(1, min(os.cpu_count() or 4, len(sources)))
    opt_summary = " ".join(f for f in compile_opt if f.startswith(("-O", "-m", "-flto")))
    print(f"Building native C++20 Catan engine ({out_path.name}) with {Path(cxx).name} [{opt_summary}] ({workers} threads)...")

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

        link_cmd = [cxx, *link_opt]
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
