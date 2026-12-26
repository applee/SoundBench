"""Local launch and stop. An unexpected service on the same port is never controlled."""

from __future__ import annotations

import fcntl
import http.client
import json
import os
import subprocess
import sys
import time
import webbrowser

from .config import HOME, PORT, URL, exclusive_workspace, instance, require_workspace
from .records import BASE, directory, safe_path


def request(stop=False, *, timeout=4):
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    try:
        if stop:
            conn.request(
                "POST",
                "/api/stop",
                b"{}",
                {
                    "Content-Type": "application/json",
                    "X-SoundBench": "1",
                    "X-SoundBench-Instance": instance(),
                },
            )
        else:
            conn.request("GET", "/api/ping")
        res = conn.getresponse()
        data = json.loads(res.read(65536))
        if stop:
            if res.status != 200:
                raise SystemExit(data.get("error", "无法停止工作台"))
        elif res.status != 200 or data.get("app") != "SoundBench" or data.get("instance") != instance():
            raise SystemExit(f"端口 {PORT} 已被其他工作区或程序使用，未进行操作")
        return data
    except ConnectionRefusedError:
        return None
    except (http.client.HTTPException, TimeoutError, ValueError, AttributeError, ConnectionResetError):
        raise SystemExit(f"端口 {PORT} 已被其他程序占用或无响应。") from None
    finally:
        conn.close()


def launch(runtime):
    logs = directory(runtime, "logs")
    path = safe_path(logs, "server.log")
    temp = directory(directory(runtime, "cache"), "tmp")
    env = dict(os.environ, TMPDIR=str(temp), TMP=str(temp), TEMP=str(temp))
    env.pop("SOUNDBENCH_TOKEN", None)
    with path.open("ab") as log:
        proc = subprocess.Popen(
            [sys.executable, "-u", "-B", "-m", "app.server"],
            stdout=log,
            stderr=log,
            cwd=BASE,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            env=env,
        )
    for _ in range(200):
        if proc.poll() is not None:
            raise SystemExit(f"启动失败，工作区可能正在使用。日志位于 {path}")
        # The new process can bind before indexing a cold external disk. Keep
        # ordinary status and identity checks short when no launch is underway.
        if request(timeout=30):
            return
        time.sleep(0.15)
    raise SystemExit(f"启动超时，请查看 {path}")


def main(cmd):
    if cmd not in ("stop", "start", "open", "status"):
        raise SystemExit("service start | open | status | stop")
    runtime = directory(require_workspace(HOME), "runtime")
    with safe_path(runtime, "service.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = request()
        if cmd == "status":
            print("SoundBench " + URL if state else "已停止")
            return
        if cmd == "stop":
            if state:
                request(True)
                for _ in range(100):
                    time.sleep(0.08)
                    try:
                        with exclusive_workspace(HOME):
                            break
                    except ValueError:
                        continue
                else:
                    raise SystemExit("仍在停止，请稍后确认")
            print("已停止")
            return
        if not state:
            launch(runtime)
    print("SoundBench " + URL)
    if cmd == "open":
        if sys.platform == "darwin":
            subprocess.run(["/usr/bin/open", URL], check=True)
        else:
            webbrowser.open(URL)


if __name__ == "__main__":
    try:
        main(sys.argv[1] if len(sys.argv) > 1 else "open")
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(str(exc)) from None
