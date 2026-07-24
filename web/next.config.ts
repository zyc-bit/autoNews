import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // 静态导出到 out/，由本机 FastAPI 与 /api 同源托管（内网部署）。
  output: "export",
  images: { unoptimized: true },
  // 子路由导出为 out/<route>/index.html（目录索引形态），静态托管 / SPA fallback 都能直接命中。
  trailingSlash: true,
};

export default nextConfig;
