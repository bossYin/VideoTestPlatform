"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, User } from "../lib/api";
import { IconBook, IconLayers, IconLogo, IconLogout, IconManual, IconPlus, IconSettings, IconSpark, IconTrophy } from "./icons";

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

  const batchesActive = pathname === "/runs" || pathname.startsWith("/runs/") || pathname === "/compare";
  const textNewActive = pathname === "/text/new";
  // 历史记录：测评列表和每次测评的报告
  const textHistoryActive = pathname === "/text" || (pathname.startsWith("/text/") && !textNewActive);

  const name = user ? user.display_name || user.username : "";

  return (
    <aside className="sidebar">
      <Link href="/leaderboard" className="sb-brand">
        <span className="sb-logo">
          <IconLogo size={21} />
        </span>
        <span className="sb-brand-text">
          <span className="sb-brand-name">模型测试平台</span>
          <span className="sb-brand-sub">Model Bench</span>
        </span>
      </Link>

      <Link href="/text/new" className="sb-cta">
        <IconPlus size={16} />
        新建测评
      </Link>

      <div className="sb-label">代码生成</div>
      <nav className="sb-nav">
        <Link href="/leaderboard" className={"sb-link" + (pathname === "/leaderboard" ? " active" : "")}>
          <IconTrophy size={17} />
          <span>榜单</span>
        </Link>
        <Link href="/text/new" className={"sb-link" + (textNewActive ? " active" : "")}>
          <IconPlus size={17} />
          <span>新建测评</span>
        </Link>
        <Link href="/text" className={"sb-link" + (textHistoryActive ? " active" : "")}>
          <IconBook size={17} />
          <span>历史记录</span>
        </Link>
      </nav>

      <div className="sb-label">视频生成</div>
      <nav className="sb-nav">
        <Link href="/workbench" className={"sb-link" + (pathname === "/workbench" ? " active" : "")}>
          <IconSpark size={17} />
          <span>新建测试</span>
        </Link>
        <Link href="/runs" className={"sb-link" + (batchesActive ? " active" : "")}>
          <IconLayers size={17} />
          <span>历史批次</span>
        </Link>
      </nav>

      <div className="sb-label">管理</div>
      <nav className="sb-nav">
        <Link href="/settings" className={"sb-link" + (pathname === "/settings" ? " active" : "")}>
          <IconSettings size={17} />
          <span>设置</span>
        </Link>
        <Link href="/manual" className={"sb-link" + (pathname === "/manual" ? " active" : "")}>
          <IconManual size={17} />
          <span>使用手册</span>
        </Link>
      </nav>

      <div className="sb-spacer" />

      <div className="sb-foot">
        <span className="avatar">{name ? name.slice(0, 1).toUpperCase() : "·"}</span>
        <div className="sb-user">
          <div className="sb-user-name">{name || "未登录"}</div>
          <div className="sb-user-role">{user ? (user.role === "admin" ? "管理员" : "成员") : ""}</div>
        </div>
        <button className="sb-icon-btn" onClick={logout} title="退出登录" aria-label="退出登录">
          <IconLogout size={16} />
        </button>
      </div>
    </aside>
  );
}
