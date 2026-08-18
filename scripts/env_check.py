"""Environment diagnostic: Python, FFmpeg, ffprobe, yt-dlp, packages."""
import importlib
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rankforge.validation import FFMPEG as _FFMPEG, FFPROBE as _FFPROBE  # noqa: E402

results = []


def check(name, fn):
    try:
        value = fn()
        results.append(f"OK   {name}: {value}")
    except Exception as exc:  # noqa: BLE001
        results.append(f"FAIL {name}: {exc}")


def run_version(cmd):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        first = (out.stdout or out.stderr).strip().splitlines()
        return first[0] if first else "no output"
    except FileNotFoundError:
        raise RuntimeError("not found on PATH")
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(str(exc))


def _version_of(binary):
    if binary in ("ffmpeg", "ffprobe"):
        raise RuntimeError("not found")
    out = subprocess.run([binary, "-version"], capture_output=True, text=True, timeout=30)
    return (out.stdout or out.stderr).strip().splitlines()[0]


check("python", lambda: sys.version.split()[0])
check("ffmpeg", lambda: _version_of(_FFMPEG))
check("ffprobe", lambda: _version_of(_FFPROBE))
check("yt-dlp", lambda: run_version(["yt-dlp", "--version"]))

for pkg in ("telethon", "yt_dlp", "dotenv", "requests",
            "google.generativeai", "PIL", "curl_cffi"):
    def _import(pkg=pkg):
        mod = importlib.import_module(pkg)
        return getattr(mod, "__version__", "imported")
    check(f"package {pkg}", _import)

with open("env_check.txt", "w", encoding="utf-8") as fh:
    fh.write("\n".join(results) + "\n")
print("\n".join(results))
