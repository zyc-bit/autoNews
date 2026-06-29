import type { Metadata } from "next";
import type { ReactNode } from "react";
import Sidebar from "@/components/Sidebar";
import "./globals.css";

export const metadata: Metadata = {
  title: "autoNews · 前沿动态",
  description: "学术优先、精准筛选、可追溯的每日前沿资讯",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="zh-CN">
      <body className="antialiased">
        <div className="md:flex md:h-screen md:overflow-hidden">
          <Sidebar />
          <main className="md:flex-1 md:overflow-hidden">{children}</main>
        </div>
      </body>
    </html>
  );
}
