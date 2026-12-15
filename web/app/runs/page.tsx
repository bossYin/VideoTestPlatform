"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, ApiError } from "../../lib/api";

type BatchItem = {
  id: string;
  name: string;
  status: string;
  total_jobs: number;
  created_by: string | null;
  created_at: string;
  updated_at: string;
};

function batchLabel(status: string): string {
  const map: Record<string, string> = {
    running: "进行中",
    done: "已完成",
    partial: "部分失败",
    cancelled: "已取消",
  };
  return map[status] || status;
}

function batchBadge(status: string): string {
  if (status === "done") return "badge badge-ok";
  if (status === "partial" || status === "cancelled") return "badge badge-bad";
  return "badge badge-running";
}

export default function RunsPage() {
  const router = useRouter();
  const [items, setItems] = useState<BatchItem[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api<{ items: BatchItem[] }>("/api/batches?page=1&size=50")
      .then((data) => setItems(data.items))
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiError ? err.message : "加载失败");
      })
      .finally(() => setLoading(false));
  }, [router]);

  return (
    <div className="shell">
      <div className="topbar">
        <div>
          <h1 className="title">历史批次</h1>
          <div className="muted">点「任务墙」看实时进度与视频，点「对比」并排看片</div>
        </div>
        <Link href="/workbench" className="btn btn-primary">
          新建测试
        </Link>
      </div>

      {error ? <div className="alert alert-error">{error}</div> : null}

      <div className="card">
        {loading ? (
          <p className="muted">加载中…</p>
        ) : items.length === 0 ? (
          <p className="muted">还没有批次，去工作台提交一次测试。</p>
        ) : (
          <div className="table-wrap">
          <table className="list-table">
            <thead>
              <tr>
                <th>批次</th>
                <th>状态</th>
                <th>任务数</th>
                <th>创建人</th>
                <th>创建时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id}>
                  <td style={{ fontWeight: 600 }}>
                    <Link href={"/runs/" + item.id} style={{ color: "inherit" }}>
                      {item.name}
                    </Link>
                  </td>
                  <td>
                    <span className={batchBadge(item.status)}>{batchLabel(item.status)}</span>
                  </td>
                  <td>{item.total_jobs}</td>
                  <td>{item.created_by || "-"}</td>
                  <td>{item.created_at.replace("T", " ").slice(0, 19)}</td>
                  <td>
                    <div className="row-actions">
                      <Link href={"/runs/" + item.id} className="btn btn-sm">
                        任务墙
                      </Link>
                      <Link href={"/compare?batch=" + item.id} className="btn btn-sm">
                        对比
                      </Link>
                      <a href={"/api/batches/" + item.id + "/export.xlsx"} className="btn btn-sm">
                        导出
                      </a>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}
      </div>
    </div>
  );
}