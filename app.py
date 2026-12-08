# -*- coding: utf-8 -*-
"""Dota 中路分析 · 桌面版启动器

标准库 HTTP 服务 + Edge 应用窗口（不引入额外 GUI 依赖）:

    python app.py                     # 打开应用窗口
    python app.py --serve-only        # 只开服务（调试/截图）
    python app.py --serve-only --port 8899 --no-browser

打包:  pyinstaller build.spec   （见 README）
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
APP_NAME = "DotaMidlane"


def ui_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(sys._MEIPASS, "ui")  # type: ignore[attr-defined]
    return os.path.join(HERE, "ui")


# 先定数据目录，再导入 midlane（模块在导入时创建目录）
_ap = argparse.ArgumentParser(add_help=False)
_ap.add_argument("--data-dir", default=None)
_known, _ = _ap.parse_known_args()
if _known.data_dir:
    os.environ["MIDLANE_DATA"] = os.path.abspath(_known.data_dir)

import midlane  # noqa: E402

LOCK = threading.Lock()
JOBS: dict[str, "Job"] = {}
CURRENT = {"id": None}
LAST_SEEN = {"t": time.time(), "first": 0.0}


class Job:
    def __init__(self, mid: int, minutes: int, fast: bool, reparse: bool, override: str | None = None):
        self.id = uuid.uuid4().hex[:10]
        self.mid = mid
        self.minutes = minutes
        self.fast = fast
        self.reparse = reparse
        self.override = override
        self.lines: list[str] = []
        self.status = "running"
        self.error: str | None = None
        self.payload: dict | None = None
        self.t0 = time.time()

    def add(self, line: str) -> None:
        line = str(line).rstrip("\r\n")
        if not line.strip():
            return
        if self.lines and self.lines[-1] == line:
            return
        self.lines.append(line)
        if len(self.lines) > 500:
            del self.lines[:200]

    def snapshot(self) -> dict:
        return {
            "job_id": self.id, "status": self.status, "mid": self.mid,
            "lines": self.lines[-40:], "error": self.error,
            "payload": self.payload, "elapsed": round(time.time() - self.t0, 1),
        }


class LogWriter:
    """把 midlane 写到 stderr 的进度行收进任务日志。"""

    def __init__(self, job: Job):
        self.job = job
        self.buf = ""

    def write(self, s: str) -> int:
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self.job.add(line)
        return len(s)

    def flush(self) -> None:
        pass


def run_job(job: Job) -> None:
    w = LogWriter(job)
    try:
        with redirect_stderr(w):
            job.add("[1/4] 读取比赛元数据 …")
            r = midlane.run(job.mid, job.minutes, job.fast, job.override, job.reparse)
            if w.buf:
                job.add(w.buf)
        job.payload = r["payload"]
        job.status = "done"
        job.add(f"[完成] 用时 {time.time() - job.t0:.1f}s")
    except (Exception, SystemExit) as e:
        job.status = "error"
        job.error = f"{type(e).__name__}: {e}"
        job.add("[失败] " + job.error)
        job.add(traceback.format_exc(limit=2))
    finally:
        with LOCK:
            if CURRENT['id'] == job.id:
                CURRENT["id"] = None


class Handler(BaseHTTPRequestHandler):
    server_version = "MidlaneLab/1.0"

    def log_message(self, *a):  # 静音
        pass

    # ---------- helpers ----------
    def _send(self, code: int, body: bytes | str, ctype: str = "application/json; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _static(self, rel: str):
        root = ui_dir()
        rel = unquote(rel).replace("\\", "/").lstrip("/")
        if ".." in rel.split("/"):
            return self._send(404, "not found", "text/plain; charset=utf-8")
        path = os.path.normpath(os.path.join(root, rel))
        if ':' in rel:
            return self._send(404, 'not found', 'text/plain; charset=utf-8')
        if os.path.commonpath([root, path]) != root or not os.path.isfile(path):
            return self._send(404, "not found", "text/plain; charset=utf-8")
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(path, "rb") as f:
            self._send(200, f.read(), ctype)

    def _body_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 <= n <= 16384:
            raise ValueError('请求过大')
        if n <= 0:
            return {}
        obj = json.loads(self.rfile.read(n).decode('utf-8'))
        if not isinstance(obj, dict):
            raise ValueError('请求必须是 JSON 对象')
        return obj

    # ---------- GET ----------
    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self._static("index.html")
        if path.startswith("/ui/"):
            return self._static(path[4:])
        if path == "/favicon.ico":
            return self._static("assets/favicon.png")
        if path == "/api/health":
            return self._json({"ok": True})
        if path == '/api/current':
            with LOCK:
                return self._json({'job_id': CURRENT['id']})
        if path == "/api/ping":
            LAST_SEEN["t"] = time.time()
            if not LAST_SEEN["first"]:
                LAST_SEEN["first"] = LAST_SEEN["t"]
            return self._json({"ok": True})
        if path == "/api/heroes":
            return self._static("assets/heroes.json")
        if path.startswith("/api/job/"):
            jid = path.rsplit("/", 1)[-1]
            with LOCK:
                job = JOBS.get(jid)
            if not job:
                return self._json({"error": "任务不存在"}, 404)
            return self._json(job.snapshot())
        if path == "/api/reports":
            return self._json({"items": list_reports()})
        if path.startswith("/api/report/"):
            mid = path.rsplit("/", 1)[-1]
            if not re.fullmatch(r'[0-9]{6,12}', mid):
                return self._json({'error': '比赛编号无效'}, 400)
            p = os.path.join(midlane.REPORTS, f"mid_{mid}.json")
            if not os.path.isfile(p):
                return self._json({"error": "报告不存在"}, 404)
            payload = midlane.read_json(p)
            if not isinstance(payload, dict):
                return self._json({'error': '报告损坏，请重新分析这场比赛。'}, 422)
            return self._json({"payload": payload})
        if path.startswith("/api/markdown/"):
            mid = path.rsplit("/", 1)[-1]
            if not re.fullmatch(r'[0-9]{6,12}', mid):
                return self._json({'error': '比赛编号无效'}, 400)
            p = os.path.join(midlane.REPORTS, f"mid_{mid}.md")
            if not os.path.isfile(p):
                return self._send(404, "报告不存在", "text/plain; charset=utf-8")
            with open(p, encoding="utf-8") as f:
                return self._send(200, f.read(), "text/plain; charset=utf-8")
        return self._send(404, "not found", "text/plain; charset=utf-8")

    # ---------- POST ----------
    def do_POST(self):
        path = urlparse(self.path).path
        origin = self.headers.get('Origin')
        if origin and origin != 'http://' + self.headers.get('Host', ''):
            return self._json({'error': '不接受其他网站发起的请求'}, 403)
        try:
            body = self._body_json()
        except (ValueError, UnicodeError) as exc:
            return self._json({'error': str(exc)}, 400)
        if path == "/api/analyze":
            try:
                raw = body.get('match_id')
                if isinstance(raw, bool) or not str(raw).isascii() or not str(raw).isdigit():
                    raise ValueError('比赛编号必须是 6–12 位整数')
                mid = int(raw)
                minutes = body.get('minutes', 6)
                if not 100000 <= mid < 10**12:
                    raise ValueError('比赛编号必须是 6–12 位整数')
                if type(minutes) is not int or not 1 <= minutes <= 30:
                    raise ValueError('统计窗口必须为 1–30 分钟的整数')
                if any(type(body[k]) is not bool for k in ('fast', 'reparse') if k in body):
                    raise ValueError('fast/reparse 必须为布尔值')
                override = body.get('mid') or None
                if override is not None and (not isinstance(override, str) or len(override) > 200):
                    raise ValueError('中单选择无效')
            except ValueError as exc:
                return self._json({'error': str(exc)}, 400)
            with LOCK:
                cur = JOBS.get(CURRENT["id"] or "")
                if cur and cur.status == "running":
                    return self._json({"error": "已经有一个任务在跑，等它结束", "job_id": cur.id}, 409)
                job = Job(mid, minutes, body.get('fast', True), body.get('reparse', False), override)
                JOBS[job.id] = job
                CURRENT["id"] = job.id
                for old_id in list(JOBS)[:-20]:
                    if JOBS[old_id].status != 'running':
                        del JOBS[old_id]
            threading.Thread(target=run_job, args=(job,), daemon=True).start()
            return self._json({"job_id": job.id})
        if path == "/api/open":
            what = body.get("what")
            target = midlane.REPORTS if what == "reports" else midlane.ROOT
            try:
                os.startfile(target)  # noqa: S606  (Windows)
                return self._json({"ok": True, "path": target})
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 500)
        return self._send(404, "not found", "text/plain; charset=utf-8")


def list_reports() -> list[dict]:
    out = []
    try:
        names = [n for n in os.listdir(midlane.REPORTS) if n.startswith("mid_") and n.endswith(".json")]
    except FileNotFoundError:
        return out
    for n in names:
        p = os.path.join(midlane.REPORTS, n)
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            out.append({
                "match_id": d.get("match_id"), "duration": d.get("duration"),
                "radiant_win": d.get("radiant_win"), "minutes": d.get("minutes"),
                "mids": d.get("mids", []), "mtime": os.path.getmtime(p),
                "start_time": d.get("start_time"),
            })
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda x: x.get("mtime") or 0, reverse=True)
    return out


def free_port(start: int = 8899) -> int:
    for port in range(start, start + 40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_edge() -> str | None:
    for p in (r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
              r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"):
        p2 = os.path.expandvars(p)
        if os.path.isfile(p2):
            return p2
    return None


def open_window(url: str) -> bool:
    exe = find_edge()
    if not exe:
        webbrowser.open(url)
        return False
    args = [exe, f"--app={url}", "--window-size=1440,940", "--no-first-run", "--no-default-browser-check",
            "--disable-features=msEdgeSidebarV2,msUndersideButton"]
    try:
        proc = subprocess.Popen(args, close_fds=True)
    except Exception:  # noqa: BLE001
        webbrowser.open(url)
        return False
    time.sleep(1.5)  # Edge 已在前台运行时，这个新进程会立刻交棒退出（returncode 0）
    if proc.poll() not in (None, 0):
        webbrowser.open(url)
        return False
    return True


def say(*args) -> None:
    """窗口模式（无控制台）下 sys.stdout 是 None，直接 print 会炸。"""
    try:
        if sys.stdout:
            print(*args)
    except Exception:  # noqa: BLE001
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description="Dota 中路分析 桌面版")
    ap.add_argument("--serve-only", action="store_true", help="只启动 HTTP 服务")
    ap.add_argument("--no-browser", action="store_true", help="不打开窗口")
    ap.add_argument("--port", type=int, default=0, help="固定端口（默认自动选）")
    ap.add_argument("--data-dir", default=None, help="自定义数据目录")
    args = ap.parse_args()

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    port = httpd.server_address[1]
    httpd.daemon_threads = True
    url = f"http://127.0.0.1:{port}/"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    say(f"[服务] {url}")
    say(f"[数据] {midlane.ROOT}")

    if args.serve_only or args.no_browser:
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        return

    opened = open_window(url)
    if not opened:
        say("[提示] 没找到 Edge，已用默认浏览器打开（功能相同）")
    LAST_SEEN["t"] = time.time()
    try:
        while True:
            now = time.time()
            if LAST_SEEN["first"]:  # 页面已经在心跳：窗口一关就退出
                if now - LAST_SEEN["t"] > 300 and CURRENT['id'] is None:
                    break
            elif now - LAST_SEEN["t"] > 300 and CURRENT['id'] is None:
                break
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    httpd.shutdown()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if getattr(sys, 'frozen', False):
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f'启动失败：{exc}\n请检查数据目录权限或端口占用。', APP_NAME, 0x10)
        else:
            raise
