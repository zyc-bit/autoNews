import type { Metadata } from "next";
import type { ReactNode } from "react";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "autoNews · 前沿动态",
  description: "学术优先、精准筛选、可追溯的每日前沿资讯",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="zh-CN">
      <body className="min-h-screen antialiased">
        <header className="border-b border-slate-200 dark:border-slate-800">
          <div className="mx-auto flex max-w-3xl items-center justify-between px-4 py-4">
            <Link href="/" className="font-semibold">
              autoNews <span className="text-slate-400">· 前沿动态</span>
            </Link>
            <nav className="flex gap-4 text-sm text-slate-500">
              <Link href="/" className="hover:text-slate-900 dark:hover:text-slate-200">
                今日
              </Link>
              <Link href="/archive" className="hover:text-slate-900 dark:hover:text-slate-200">
                历史
              </Link>
            </nav>
          </div>
        </header>
        <main className="mx-auto max-w-3xl px-4 py-8">{children}</main>
        <footer className="mx-auto max-w-3xl px-4 py-10 text-center text-xs text-slate-400">
          autoNews · 学术优先 · 可追溯输出
        </footer>
      </body>
    </html>
  );
}
