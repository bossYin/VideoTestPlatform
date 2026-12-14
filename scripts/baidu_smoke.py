"""百度 VOD · Seedance 冒烟测试：提交 -> 轮询 -> 下载 -> ffprobe。

用法：
  set BAIDU_VOD_TOKEN=vod-v3/...
  python scripts/baidu_smoke.py --prompt "测试提示词"

只依赖标准库 + 本机 ffprobe。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

BASE = "https://vod.gz.baidubce.com"
TASK_PATH = "/async/seedance/api/v3/contents/generations/tasks"
TERMINAL = {"succeeded", "failed", "cancelled", "expired"}


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def call(method: str, url: str, token: str, body: dict | None = None) -> tuple[int, bytes]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def download(url: str, path: str) -> int:
    with urllib.request.urlopen(url, timeout=180) as resp, open(path, "wb") as fh:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
    return os.path.getsize(path)


def ffprobe(path: str) -> dict:
    out = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration,size,bit_rate:format_tags=encoder:stream=codec_type,codec_name,width,height,r_frame_rate,pix_fmt",
            "-of", "json", path,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(out.stdout)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--token", default=os.environ.get("BAIDU_VOD_TOKEN", ""))
    ap.add_argument("--model", default="doubao-seedance-2-0-fast-260128")
    ap.add_argument("--prompt", default="写实风格，清晨窗台上的一盆绿萝，阳光缓慢移动，镜头轻微推近")
    ap.add_argument("--ratio", default="16:9")
    ap.add_argument("--duration", type=int, default=5)
    ap.add_argument("--resolution", default=None)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--watermark", action="store_true")
    ap.add_argument("--interval", type=float, default=8.0)
    ap.add_argument("--timeout", type=int, default=900)
    args = ap.parse_args()

    if not args.token:
        log("缺少 token：设置 BAIDU_VOD_TOKEN 或传 --token")
        return 2

    body: dict = {
        "model": args.model,
        "content": [{"type": "text", "text": args.prompt}],
        "ratio": args.ratio,
        "duration": args.duration,
        "watermark": args.watermark,
    }
    if args.resolution:
        body["resolution"] = args.resolution
    if args.seed is not None:
        body["seed"] = args.seed

    t0 = time.time()
    status, raw = call("POST", BASE + TASK_PATH, args.token, body)
    if status >= 300:
        log(f"提交失败 HTTP {status}: {raw[:300].decode('utf-8', 'replace')}")
        return 1
    task = json.loads(raw)
    task_id = task["id"]
    log(f"提交成功 {task_id}")

    last = None
    deadline = t0 + args.timeout
    while time.time() < deadline:
        time.sleep(args.interval)
        status, raw = call("GET", f"{BASE}{TASK_PATH}/{task_id}", args.token)
        if status >= 300:
            log(f"查询失败 HTTP {status}: {raw[:300].decode('utf-8', 'replace')}")
            return 1
        data = json.loads(raw)
        state = str(data.get("status", "")).lower()
        if state != last:
            log(f"{time.strftime('%H:%M:%S')} {state} elapsed={int(time.time() - t0)}s")
            last = state
        if state in TERMINAL:
            break
        interval = min(args.interval + 2, 30)
    else:
        log("轮询超时")
        return 1

    if data.get("status") != "succeeded":
        print(json.dumps({"ok": False, "task": data}, ensure_ascii=False, indent=2))
        return 1

    url = (data.get("content") or {}).get("video_url")
    if not url:
        log("成功响应里没有 content.video_url")
        return 1

    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out_dir = os.path.join("data", "videos", day)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{task_id}.mp4")
    size = download(url, path)
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    probe = ffprobe(path)

    report = {
        "ok": True,
        "task_id": task_id,
        "model": data.get("model"),
        "status": data.get("status"),
        "latency_ms": int((time.time() - t0) * 1000),
        "upstream_created_at": data.get("created_at"),
        "upstream_updated_at": data.get("updated_at"),
        "resolution": data.get("resolution"),
        "duration_s": data.get("duration"),
        "fps": data.get("framespersecond"),
        "seed": data.get("seed"),
        "usage": data.get("usage"),
        "file": {
            "path": os.path.abspath(path),
            "bytes": size,
            "sha256": digest,
            "probe": probe,
        },
        "raw": data,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())