"""GevLive: local latest-frame capture. Importing this module never starts capture.
Requires Python 3.10+ and FFmpeg. No listening socket, disk recording or cloud API.
source='desktop': DXGI Desktop Duplication. source='window': WGC by numeric HWND.
source='demo': FFmpeg test pattern only (does not access the desktop).
"""
from __future__ import annotations
import argparse
from collections import deque
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
from runtime_paths import ROOT
import threading
import time


def find_ffmpeg() -> str:
    packaged=ROOT/"ffmpeg"/"ffmpeg.exe"
    if packaged.is_file():return str(packaged)
    if getattr(sys,"frozen",False):
        raise FileNotFoundError("Portable FFmpeg is missing; restore the complete GevLive folder.")
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    # WinGet's cmd link may not be on PATH in an already-running desktop app.
    root = Path(os.environ.get("LOCALAPPDATA", ".")) / "Microsoft/WinGet/Packages"
    for p in sorted(root.glob("Gyan.FFmpeg_*/ffmpeg-*/bin/ffmpeg.exe"), reverse=True):
        if p.is_file():
            return str(p)
    raise FileNotFoundError("FFmpeg not found. Install a Windows FFmpeg build with ddagrab/gfxcapture, then reopen GevLive.")


@dataclass(frozen=True, slots=True)
class Frame:
    seq: int
    timestamp: float  # monotonic time after the local pipe read, NOT source capture latency
    width: int
    height: int
    rgb: bytes

    def ppm(self) -> bytes:
        return ("P6\n%d %d\n255\n" % (self.width, self.height)).encode("ascii") + self.rgb

    def to_pil(self):
        from PIL import Image
        return Image.frombytes("RGB", (self.width, self.height), self.rgb)


class CaptureStream:
    """Nonblocking latest-frame queue of length one. start/stop normally called by UI thread.
    Output is resized to exactly width x height; no crop/letterbox. Select an output size
    matching the source aspect ratio for natural rendering. seq restarts at one per start().
    """
    def __init__(self, width=960, height=540, fps=30, source="demo",
                 output_idx=0, hwnd=None, draw_mouse=True):
        for name, value, lo, hi in (("width", width, 16, 4096), ("height", height, 16, 4096),
                                    ("fps", fps, 1, 60), ("output_idx", output_idx, 0, 63)):
            if type(value) is not int or not lo <= value <= hi:
                raise ValueError(f"{name}: expected integer in {lo}..{hi}")
        if source not in {"demo", "window", "desktop"}:
            raise ValueError("source must be demo, window or desktop")
        if source == "window" and (type(hwnd) is not int or not 0 < hwnd < 2**64):
            raise ValueError("source=window requires a positive numeric hwnd")
        self.width, self.height, self.fps = width, height, fps
        self.source, self.output_idx, self.hwnd = source, output_idx, hwnd
        self.draw_mouse = bool(draw_mouse)
        self._cv = threading.Condition()
        self._proc = None
        self._frame = None
        self._seq = 0
        self._recent = deque(maxlen=90)
        self._err = deque(maxlen=8)
        self._state = "stopped"
        self._threads = []
        self._exe = None

    def _command(self, exe):
        if self.source != "demo" and os.name != "nt":
            raise OSError("Desktop/window capture requires Windows.")
        args = [exe, "-hide_banner", "-loglevel", "error", "-nostdin"]
        cursor = int(self.draw_mouse)
        if self.source == "demo":
            args.extend(["-re", "-readrate_initial_burst", "0"])
            graph = f"testsrc2=size={self.width}x{self.height}:rate={self.fps},format=rgb24"
        elif self.source == "desktop":
            graph = (f"ddagrab=output_idx={self.output_idx}:draw_mouse={cursor}:framerate={self.fps}"
                     f":output_fmt=bgra,hwdownload,format=bgra,"
                     f"scale={self.width}:{self.height}:flags=bilinear,format=rgb24")
        else:
            # Captures only this window; do not silently fall back to full-screen capture.
            graph = (f"gfxcapture=hwnd={self.hwnd}:capture_cursor={cursor}:capture_border=0:"
                     f"display_border=1:max_framerate={self.fps}:width={self.width}:height={self.height}:"
                     "resize_mode=scale:output_fmt=bgra,hwdownload,format=bgra,"
                     f"scale={self.width}:{self.height}:flags=bilinear,format=rgb24")
        return args + ["-f", "lavfi", "-i", graph, "-map", "0:v:0", "-an", "-sn", "-dn",
                       "-threads:v", "1", "-fps_mode", "passthrough", "-c:v", "rawvideo",
                       "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]

    def start(self):
        """Call only after a local, explicit start/consent. Returns without waiting for a frame."""
        with self._cv:
            if self._proc is not None:
                if self._proc.poll() is None:
                    return self
                raise RuntimeError("Previous capture exited; call stop() before restarting")
            self._frame = None
            self._seq = 0
            self._recent.clear()
            self._err.clear()
            self._state = "starting"
            try:
                self._exe = find_ffmpeg()
                proc = subprocess.Popen(self._command(self._exe), stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, ValueError) as e:
                self._state = "error"
                self._err.append(str(e))
                raise
            self._proc = proc
            self._threads = [
                threading.Thread(target=self._read_err, args=(proc,), name="GevLive-capture-stderr", daemon=True),
                threading.Thread(target=self._read_frames, args=(proc,), name="GevLive-capture-rgb", daemon=True)]
            for t in self._threads:
                t.start()
        return self

    def _read_err(self, proc):
        try:
            with proc.stderr as stream:
                for line in iter(stream.readline, b""):
                    with self._cv:
                        if self._proc is proc:
                            self._err.append(line.decode("utf-8", "replace").strip()[-1000:])
        except (OSError, ValueError):
            pass

    def _read_frames(self, proc):
        size = self.width * self.height * 3
        buf = bytearray(size)
        view = memoryview(buf)
        try:
            with proc.stdout as stream:
                while True:
                    n = 0
                    while n < size:
                        nread = stream.readinto(view[n:])
                        if not nread:
                            return
                        n += nread
                    tick = time.monotonic()
                    payload = bytes(buf)
                    with self._cv:
                        if self._proc is not proc:
                            return
                        self._seq += 1
                        self._frame = Frame(self._seq, tick, self.width, self.height, payload)
                        self._recent.append(tick)
                        self._state = "running"
                        self._cv.notify_all()
        except (ValueError, OSError) as e:
            with self._cv:
                if self._proc is proc:
                    self._err.append(str(e))
        finally:
            with self._cv:
                if self._proc is proc:
                    self._frame = None
                    self._state = "error"
                    self._cv.notify_all()

    def latest(self):
        with self._cv:
            return self._frame

    def wait_next(self, after_seq=0, timeout=2.0):
        with self._cv:
            ok = self._cv.wait_for(lambda: (self._frame is not None and self._seq > after_seq)
                                   or self._state in ("stopped", "error"), timeout)
            return self._frame if ok and self._frame and self._seq > after_seq else None

    def status(self):
        with self._cv:
            delta = self._recent[-1] - self._recent[0] if len(self._recent) > 1 else 0
            return {"state": self._state, "frames": self._seq, "fps": (len(self._recent)-1)/delta if delta else 0.0,
                    "source": self.source, "width": self.width, "height": self.height,
                    "error": "\n".join(self._err), "ffmpeg": self._exe}

    def stop(self):
        """Stop the specific child process, clear last frame, release video device/pipe."""
        with self._cv:
            proc, self._proc = self._proc, None
            threads, self._threads = self._threads, []
            self._state = "stopped"
            self._frame = None
            self._recent.clear()
            self._cv.notify_all()
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
            except ProcessLookupError:
                pass
            for t in threads:
                if t is not threading.current_thread():
                    t.join(timeout=1)

    def __enter__(self):
        return self.start()

    def __exit__(self, *args):
        self.stop()


def self_test():
    """Runs only generated motion; never captures the screen, writes files or opens network."""
    cap = CaptureStream(width=320, height=180, fps=20, source="demo")
    try:
        cap.start()
        first = cap.wait_next(timeout=8)
        if first is None:
            raise RuntimeError(str(cap.status()))
        a = first
        for _ in range(32):
            a = cap.wait_next(a.seq, timeout=2)
            if a is None:
                raise RuntimeError(str(cap.status()))
        assert a.seq > first.seq and a.timestamp > first.timestamp
        assert len(a.rgb) == 320 * 180 * 3 and first.rgb != a.rgb
        assert a.ppm().startswith(b"P6\n320 180\n255\n")
        print("PASS: demo only, RGB24, changing frames; %.1f fps" % cap.status()["fps"])
    finally:
        cap.stop()
    assert cap.latest() is None and cap.status()["state"] == "stopped"
    print("PASS: clean stop; no retained frame")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="only a generated pattern; no screen access")
    if parser.parse_args().self_test:
        raise SystemExit(self_test())
    parser.print_help()
