import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Space_Grotesk, JetBrains_Mono } from "next/font/google";
import { UserProvider } from "@/lib/auth/user";
import AskAssistant from "@/components/ui/AskAssistant";
import MotionProvider from "@/components/ui/MotionProvider";
import PageViewTracker from "@/components/ui/PageViewTracker";
import SiteNoticeGate from "@/components/ui/SiteNoticeGate";
import "./globals.css";

export const metadata: Metadata = {
  title: "autoNews · 前沿动态",
  description: "学术优先、精准筛选、可追溯的每日前沿资讯",
  icons: {
    icon: "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>📡</text></svg>",
  },
};

/* 科技感字体组合：拉丁字母/数字用 Space Grotesk（屏显标题感），数据/代码用
   JetBrains Mono；中文始终回退系统栈保证内网稳定。next/font 构建期下载并自托管
   到 out/，运行时无外链请求。CSS 变量注入 <html>，globals.css 的 font-sans /
   font-display / font-mono / font-data 均引用它们。 */
const spaceGrotesk = Space_Grotesk({
  subsets: ["latin"],
  variable: "--font-space-grotesk",
  display: "swap",
});
const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains-mono",
  display: "swap",
});

// 阻塞执行，避免首屏主题闪烁；key/取值/解析规则需与 lib/theme.ts 保持一致
// （包括 DEFAULT_THEME_PREFERENCE —— 这里无法 import，改动时两处一起改）。
const THEME_INIT_SCRIPT = `(function(){try{var KEY="autonews.theme.v4";var s=localStorage.getItem(KEY);var pref=s==="light"||s==="dark"||s==="system"?s:"light";var dark=pref==="dark"||(pref==="system"&&window.matchMedia("(prefers-color-scheme: dark)").matches);var root=document.documentElement;root.classList.toggle("dark",dark);root.style.colorScheme=dark?"dark":"light";}catch(e){}})();`;

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html
      lang="zh-CN"
      suppressHydrationWarning
      className={`${spaceGrotesk.variable} ${jetbrainsMono.variable}`}
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body className="font-sans antialiased bg-canvas text-ink">
        <MotionProvider>
          <UserProvider>
            <PageViewTracker />
            <SiteNoticeGate>
              {children}
              {/* 面向读者的右下角助手浮标（占位版，见组件注释）。
                  组件自己按路由决定是否出现——/admin 运维台不显示。 */}
              <AskAssistant />
            </SiteNoticeGate>
          </UserProvider>
        </MotionProvider>
      </body>
    </html>
  );
}
