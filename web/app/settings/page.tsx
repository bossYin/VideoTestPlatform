"use client";

import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { api, ApiError, User } from "../../lib/api";
import ProvidersPanel from "../../components/settings/providers-panel";
import ModelsPanel from "../../components/settings/models-panel";
import UsersPanel from "../../components/settings/users-panel";
import AccountPanel from "../../components/settings/account-panel";

type Tab = "providers" | "models" | "users" | "account";

const ADMIN_TABS: Array<[Tab, string]> = [
  ["providers", "中转平台"],
  ["models", "模型"],
  ["users", "账号"],
  ["account", "我的密码"],
];

function SettingsInner() {
  const router = useRouter();
  const params = useSearchParams();
  const [user, setUser] = useState<User | null>(null);
  const [tab, setTab] = useState<Tab>("providers");
  const [version, setVersion] = useState(0);
  const [error, setError] = useState("");

  async function loadUser() {
    try {
      const data = await api<{ user: User }>("/api/auth/me");
      setUser(data.user);
      const wanted = params.get("tab") as Tab | null;
      if (data.user.must_change_password) setTab("account");
      else if (data.user.role !== "admin") setTab("account");
      else if (wanted && ADMIN_TABS.some(([key]) => key === wanted)) setTab(wanted);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
        return;
      }
      setError(err instanceof ApiError ? err.message : "加载失败");
    }
  }

  useEffect(() => {
    loadUser();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (error) {
    return (
      <div className="shell">
        <div className="alert alert-error">{error}</div>
      </div>
    );
  }
  if (!user) {
    return (
      <div className="shell">
        <div className="loading">
          <span className="spinner" />
          加载中…
        </div>
      </div>
    );
  }

  const isAdmin = user.role === "admin";
  const tabs = isAdmin ? ADMIN_TABS : ADMIN_TABS.filter(([key]) => key === "account");

  return (
    <div className="shell">
      <div className="topbar">
        <div>
          <div className="eyebrow">系统 / 设置</div>
          <h1 className="title">设置</h1>
          <div className="subtitle">
            {isAdmin ? "管理中转平台、密钥、模型和账号" : "普通成员只能修改自己的密码；平台和模型由管理员维护"}
          </div>
        </div>
      </div>

      <div className="tabs">
        {tabs.map(([key, label]) => (
          <div
            key={key}
            className={"tab" + (tab === key ? " active" : "")}
            onClick={() => {
              setTab(key);
              router.replace("/settings?tab=" + key);
            }}
          >
            {label}
          </div>
        ))}
      </div>

      {tab === "providers" && isAdmin ? (
        <ProvidersPanel onChanged={() => setVersion((v) => v + 1)} />
      ) : null}
      {tab === "models" && isAdmin ? <ModelsPanel version={version} /> : null}
      {tab === "users" && isAdmin ? <UsersPanel currentUserId={user.id} /> : null}
      {tab === "account" ? (
        <AccountPanel mustChange={user.must_change_password} onChanged={loadUser} />
      ) : null}
    </div>
  );
}

export default function SettingsPage() {
  return (
    <Suspense
      fallback={
        <div className="shell">
          <div className="loading">
          <span className="spinner" />
          加载中…
        </div>
        </div>
      }
    >
      <SettingsInner />
    </Suspense>
  );
}
