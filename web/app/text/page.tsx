"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, ApiError } from "../../lib/api";
import { batchStatusBadge, batchStatusLabel, TextBatchItem } from "../../lib/text";
import { IconBook, IconPlus } from "../../components/icons";

export default function TextBatchesPage() {
  const router = useRouter();
  const [items, setItems] = useState<TextBatchItem[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    api<{ items: TextBatchItem[] }>("/api/text/batches?page=1&size=50")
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
          <div className="eyebrow">代码生成 / 模型测评</div>
          <h1 className="title">代码生成模型测评</h1>
          <div className="subtitle">用同一套题对比中转通道与参照通道，看模型是否被替换、掺水或注入</div>
        </div>
        <Link href="/text/new" className="btn btn-primary">
          <IconPlus size={15} />
          新建测评
        </Link>
      </div>

      {error ? <div className="alert alert-error">{error}</div> : null}

      <div className="card flush">
        {loading ? (
          <div className="loading" style={{ padding: 40, justifyContent: "center" }}>
            <span className="spinner" />
            加载中…
          </div>
        ) : items.length === 0 ? (
          <div className="empty">
            <div className="empty-icon">
              <IconBook size={22} />
            </div>
            <div className="empty-title">还没有测评</div>
            <div style={{ marginBottom: 16 }}>先在设置里添加代码生成平台和模型，再新建一次测评</div>
            <Link href="/text/new" className="btn btn-primary">
              <IconPlus size={15} />
              新建测评
            </Link>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="list-table">
              <thead>
                <tr>
                  <th>测评</th>
                  <th>状态</th>
                  <th>题库 / 档位</th>
                  <th>调用数</th>
                  <th>创建人</th>
                  <th>创建时间</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id}>
                    <td>
                      <Link href={"/text/" + item.id} className="cell-title">
                        {item.name}
                      </Link>
                    </td>
                    <td>
                      <span className={batchStatusBadge(item.status)}>{batchStatusLabel(item.status)}</span>
                    </td>
                    <td className="muted">
                      {item.suite_id} / {item.tier === "full" ? "完整" : "快速"}
                    </td>
                    <td className="num">{item.total_jobs}</td>
                    <td>{item.created_by || "-"}</td>
                    <td className="muted num" style={{ fontSize: 13 }}>
                      {(item.created_at || "").replace("T", " ").slice(0, 16)}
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
