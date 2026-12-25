"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError, User } from "../../lib/api";
import { IconLogo } from "../../components/icons";

export default function LoginPage() {
  const router = useRouter();
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setLoading(true);
    setError("");
    try {
      const data = await api<{ user: User }>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      router.replace(data.user.must_change_password ? "/settings?tab=account" : "/leaderboard");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "登录失败");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="login-wrap">
      <section className="login-art">
        <div className="sb-brand" style={{ padding: 0 }}>
          <span className="sb-logo">
            <IconLogo size={21} />
          </span>
          <span className="sb-brand-text">
            <span className="sb-brand-name">模型测试平台</span>
            <span className="sb-brand-sub">Model Bench</span>
          </span>
        </div>
        <div>
          <h2 className="login-headline">
            同一句提示词，
            <br />
            <em>多家平台同屏对比</em>
          </h2>
          <p className="login-lede">
            视频生成：多个中转平台同屏生成、逐帧对比、自动检测画质。代码生成：同一套题对比中转与参照，识别换模型、掺水与注入。
          </p>
          <div className="film-strip">
            <div>
              <i />
              平台 A · 已完成
            </div>
            <div>
              <i />
              平台 B · 生成中
            </div>
            <div>
              <i />
              平台 C · 已完成
            </div>
          </div>
        </div>
        <div className="login-foot">内部工具 · 仅限授权成员使用</div>
      </section>

      <section className="login-pane">
        <div className="login-card">
          <h1 className="title">欢迎回来</h1>
          <p className="muted" style={{ margin: "0 0 28px", fontSize: 14 }}>
            请使用管理员分配的账号登录
          </p>
          {error ? <div className="alert alert-error">{error}</div> : null}
          <form onSubmit={submit}>
            <div className="field">
              <label>用户名</label>
              <input
                type="text"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                autoComplete="username"
              />
            </div>
            <div className="field">
              <label>密码</label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
                placeholder="输入密码"
              />
            </div>
            <button className="btn btn-primary btn-block btn-lg" style={{ marginTop: 8 }} disabled={loading}>
              {loading ? "登录中…" : "登录"}
            </button>
          </form>
        </div>
      </section>
    </div>
  );
}
