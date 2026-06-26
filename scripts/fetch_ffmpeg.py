"""Download BtbN's LGPL FFmpeg (no x264/x265) and extract ffmpeg.exe + ffprobe.exe to bin/."""
from __future__ import annotations

import io
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bin"
URL = ("https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
       "ffmpeg-master-latest-win64-lgpl.zip")


def main() -> int:
    BIN.mkdir(exist_ok=True)
    data = None
    for attempt in range(5):
        try:
            print(f"Downloading {URL} (attempt {attempt+1})...")
            req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=120) as r:  # nosec
                data = r.read()
            print(f"  got {len(data)/1_048_576:.1f} MB")
            break
        except Exception as e:
            print(f"  fail: {e}")
            time.sleep(3)
    if not data:
        print("DOWNLOAD FAILED")
        return 1

    want = {"ffmpeg.exe", "ffprobe.exe"}
    got = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            name = Path(info.filename).name
            if name in want:
                out = BIN / name
                with z.open(info) as src, open(out, "wb") as dst:
                    dst.write(src.read())
                got.append(f"{name} ({out.stat().st_size/1_048_576:.1f} MB)")
    print("Extracted:", *got)
    return 0 if len(got) == len(want) else 1


if __name__ == "__main__":
    sys.exit(main())
