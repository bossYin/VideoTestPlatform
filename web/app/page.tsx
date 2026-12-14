"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { api, User } from "../lib/api";

export default function Home() {
  const router = useRouter();

  useEffect(() => {
    api<{ user: User }>("/api/auth/me")
      .then(() => router.replace("/workbench"))
      .catch(() => router.replace("/login"));
  }, [router]);

  return (
    <div className="shell">
      <p className="muted">加载中…</p>
    </div>
  );
}