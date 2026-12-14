"use client";

import { useState } from "react";
import { api, ApiError } from "../../lib/api";

export default function AccountPanel({
  mustChange,
  onChanged,
}: {
  mustChange: boolean;
  onChanged?: () => void;
}) {
  const [oldPassword, setOldPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function submit() {
    setError("");
    setMessage("");
    if (newPassword.length < 8) return setError("新密码至少 8 位");
    if (newPassword !== confirm) return setError("两次输入的新密码不一致");
    try {
      await api("/api/auth/password", {
        method: "POST",
        body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
      });
      setMessage("密码已修改");
      setOldPassword("");
      setNewPassword("");
      setConfirm("");
      onChanged?.();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "修改失败");
    }
  }

  return (
    <div className="card" style={{ maxWidth: 480 }}>
      <h2 className="section-title">修改密码</h2>
      {mustChange ? (
        <div className="alert alert-info">这是你第一次登录（或密码刚被重置），请先设置自己的密码。</div>
      ) : null}
      {error ? <div className="alert alert-error">{error}</div> : null}
      {message ? <div className="alert alert-info">{message}</div> : null}
      <div className="field">
        <label>当前密码</label>
        <input type="password" autoComplete="current-password" value={oldPassword} onChange={(e) => setOldPassword(e.target.value)} />
      </div>
      <div className="field">
        <label>新密码</label>
        <input type="password" autoComplete="new-password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} />
      </div>
      <div className="field">
        <label>再输一次新密码</label>
        <input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
      </div>
      <button className="btn btn-primary" onClick={submit}>
        保存
      </button>
    </div>
  );
}
