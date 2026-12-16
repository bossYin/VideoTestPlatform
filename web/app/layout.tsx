import type { Metadata } from "next";
import "./globals.css";
import TopNav from "../components/top-nav";

export const metadata: Metadata = {
  title: "视频生成测试平台",
  description: "多平台视频生成对比测试",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body>
        <TopNav />
        <main className="app-main">{children}</main>
      </body>
    </html>
  );
}