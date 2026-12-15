"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, User } from "../lib/api";

export default function TopNav() {
  const pathname = usePathname();
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);

  useEffect(() => {
    if (pathname === "/login") return;
    api<{ user: User }>("/api/auth/me")
      .then((data) => setUser(data.user))
      .catch(() => setUser(null));
  }, [pathname]);

  if (pathname === "/login") {
    return null;
  }

  async function logout() {
    await api("/api/auth/logout", { method: "POST" }).catch(() => undefined);
    setUser(null);
    router.replace("/login");
  }

  const batchesActive =
    pathname === "/runs" ||
    pathname.startsWith("/runs/") ||
    pathname === "/compare";

  return (
    <div className="nav">
      <div className="nav-inner">
        <Link href="/workbench" className="nav-brand">
          视频生成测试平台
        </Link>
        <Link
          href="/workbench"
          className={"nav-link" + (pathname === "/workbench" ? " active" : "")}
        >
          新建测试
        </Link>
        <Link
          href="/runs"
          className={"nav-link" + (batchesActive ? " active" : "")}
        >
          历史批次
        </Link>
        <Link
          href="/settings"
          className={"nav-link" + (pathname === "/settings" ? " active" : "")}
        >
          设置
        </Link>
        <span className="nav-spacer" />
        {user ? <span className="muted nav-user">{user.display_name || user.username}</span> : null}
        <button className="btn btn-sm" onClick={logout}>
          退出
        </button>
      </div>
    </div>
  );
}