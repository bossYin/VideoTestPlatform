from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "dev"
    app_secret: str = "dev-secret-please-change-0123456789abcdef"
    database_url: str = f"sqlite+aiosqlite:///{(BASE_DIR / 'app.db').as_posix()}"
    data_dir: str = str(BASE_DIR / "data")
    session_cookie: str = "vtp_session"
    session_ttl_days: int = 7
    admin_init_password: str = ""

    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    retention_days: int = 90
    max_video_mb: int = 200

    baidu_vod_base_url: str = "https://vod.gz.baidubce.com"
    baidu_vod_token: str = ""
    ocr_enabled: str = "auto"

    # 上传的参考视频需要让上游能下载：填本平台的公网地址（如 https://vtp.example.com）
    public_base_url: str = ""
    ref_image_max_mb: int = 10
    ref_video_max_mb: int = 50

    # 代码题沙箱：subprocess（本地开发和 CI）/ off；生产环境的 docker 在部署时实现
    code_executor: str = "subprocess"
    code_timeout_s: float = 10
    code_max_parallel: int = 2

    poll_intervals: str = "10,15,20,30"
    max_tasks: int = 16

    def poll_seconds(self) -> list[int]:
        values = [int(item) for item in self.poll_intervals.split(",") if item.strip()]
        return values or [10, 15, 20, 30]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
