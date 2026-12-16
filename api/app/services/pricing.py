"""单条视频的预估成本。

price_unit:
  run    每条固定价
  second 每秒单价 × 时长
  token  每百万 token 单价 × 预估 token
Seedance 按 token 计费：token ≈ 宽 × 高 × 帧率 × 时长 ÷ 1024。
各比例下像素面积基本相同（约等于同档 16:9 的面积），所以只按分辨率档位估算。
实测 720p 5s → 上游回报 108900 token，本公式得 108000。
"""

from __future__ import annotations

FPS = 24
SHORT_SIDE = {"480p": 480, "720p": 720, "1080p": 1080}


def estimate_tokens(resolution: str, duration: int) -> int:
    short = SHORT_SIDE.get(resolution or "", 720)
    area = short * short * 16 / 9
    return int(area * FPS * duration / 1024)


def unit_cost(price: float, price_unit: str, duration: int, resolution: str) -> float:
    if price_unit == "second":
        return price * duration
    if price_unit == "token":
        return price * estimate_tokens(resolution, duration) / 1_000_000
    return price
