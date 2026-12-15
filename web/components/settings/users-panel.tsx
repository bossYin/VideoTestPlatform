"use client";

import { useEffect, useState } from "react";
import { api, ApiError, UserRow } from "../../lib/api";

export default function UsersPanel({ currentUserId }: { currentUserId: number }) {
  const [users, setUsers] = useState<UserRow[]>([]);
  const [creating, setCreating] = useState(false);
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [role, setRole] = useState<"member" | "admin">("member");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function load() {
    setUsers(await api<UserRow[]>("/api/users"));
  }

  useEffect(() => {
    load().catch((err) => setError(err instanceof ApiError ? err.message : "加载失败"));
  }, []);

  async function create() {
    setError("");
    setMessage("");
    try {
      await api("/api/users", {
        method: "POST",
        body: JSON.stringify({
          username: username.trim(),
          display_name: displayName.trim() || null,
          role,
          password,
        }),
      });
      setMessage("已创建账号 " + username + "，请把初始密码告诉对方，对方首次登录后需要修改。");
      setCreating(false);
      setUsername("");
      setDisplayName("");
      setPassword("");
      setRole("member");
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "创建失败");
    }
  }

  async function patch(user: UserRow, body: Record<string, unknown>, done: string) {
    setError("");
    setMessage("");
    try {
      await api("/api/users/" + user.id, { method: "PATCH", body: JSON.stringify(body) });
      setMessage(done);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "操作失败");
    }
  }

  function resetPassword(user: UserRow) {
    const value = window.prompt("给 " + user.username + " 设置新密码（至少 8 位）");
    if (!value) return;
    if (value.length < 8) {
      setError("密码至少 8 位");
      return;
    }
    patch(user, { password: value }, "已重置 " + user.username + " 的密码，对方下次登录后需要修改。");
  }

  return (
    <div>
      {error ? <div className="alert alert-error">{error}</div> : null}
      {message ? <div className="alert alert-info">{message}</div> : null}

      {creating ? (
        <div className="card">
          <h2 className="section-title">新建账号</h2>
          <div className="form-grid">
            <div className="field">
              <label>登录名</label>
              <input type="text" value={username} onChange={(e) => setUsername(e.target.value)} placeholder="字母、数字、下划线，3-32 位" />
            </div>
            <div className="field">
              <label>姓名（显示用）</label>
              <input type="text" value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
            </div>
            <div className="field">
              <label>角色</label>
              <select value={role} onChange={(e) => setRole(e.target.value as "member" | "admin")}>
                <option value="member">普通成员（只能测试和看结果）</option>
                <option value="admin">管理员（可管理平台、密钥、账号）</option>
              </select>
            </div>
            <div className="field">
              <label>初始密码</label>
              <input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="至少 8 位" />
            </div>
          </div>
          <div className="row-actions">
            <button className="btn btn-primary" onClick={create}>
              创建
            </button>
            <button className="btn" onClick={() => setCreating(false)}>
              取消
            </button>
          </div>
        </div>
      ) : (
        <div style={{ marginBottom: 16 }}>
          <button className="btn btn-primary" onClick={() => setCreating(true)}>
            + 新建账号
          </button>
        </div>
      )}

      <div className="card" style={{ marginTop: 16 }}>
        <div className="table-wrap">
        <table className="list-table">
          <thead>
            <tr>
              <th>登录名</th>
              <th>姓名</th>
              <th>角色</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>
                  <strong>{u.username}</strong>
                  {u.must_change_password ? <div className="hint">待首次改密</div> : null}
                </td>
                <td>{u.display_name || "-"}</td>
                <td>{u.role === "admin" ? "管理员" : "成员"}</td>
                <td>
                  <span className={"badge " + (u.is_active ? "badge-ok" : "badge-pending")}>
                    {u.is_active ? "正常" : "已停用"}
                  </span>
                </td>
                <td>
                  {u.id === currentUserId ? (
                    <span className="muted">当前账号</span>
                  ) : (
                    <div className="row-actions">
                      <button className="btn btn-sm" onClick={() => resetPassword(u)}>
                        重置密码
                      </button>
                      <button
                        className="btn btn-sm"
                        onClick={() =>
                          patch(
                            u,
                            { role: u.role === "admin" ? "member" : "admin" },
                            "已修改 " + u.username + " 的角色"
                          )
                        }
                      >
                        {u.role === "admin" ? "改为成员" : "设为管理员"}
                      </button>
                      <button
                        className={"btn btn-sm" + (u.is_active ? " btn-danger" : "")}
                        onClick={() =>
                          patch(
                            u,
                            { is_active: !u.is_active },
                            (u.is_active ? "已停用 " : "已启用 ") + u.username
                          )
                        }
                      >
                        {u.is_active ? "停用" : "启用"}
                      </button>
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      </div>
    </div>
  );
}
