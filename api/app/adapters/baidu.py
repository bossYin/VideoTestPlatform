"""百度智能云 VOD · Seedance 适配器。

接口（2026-12-14 实测）与方舟 v3 一致，只是路径固定为：
  POST {base}/async/seedance/api/v3/contents/generations/tasks
  GET  {base}/async/seedance/api/v3/contents/generations/tasks/{id}
鉴权：Authorization: Bearer <token>
百度这条通道目前不支持参考图 / 参考视频，只做文生视频。
"""

from __future__ import annotations

from .ark import ArkCompatibleAdapter

TASK_PATH = "/async/seedance/api/v3/contents/generations/tasks"


class BaiduVodAdapter(ArkCompatibleAdapter):
    protocol = "baidu_vod"
    fixed_task_path = TASK_PATH
