import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "视频生成测试平台",
  description: "多平台视频生成对比测试",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}