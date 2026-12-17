"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { api, User } from "../lib/api";

export default function Home() {
  const router = useRouter();

  useEffect(() => {
    api<{ user: User }>("/api/auth/me")
      .then(() => router.replace("/leaderboard"))
      .catch(() => router.replace("/login"));
  }, [router]);

  return (
    <div className="shell">
      <div className="loading">
          <span className="spinner" />
          加载中…
        </div>
    </div>
  );
}