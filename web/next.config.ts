import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // 静态导出到 out/，适配 Cloudflare Pages（纯静态托管）。
  output: "export",
  images: { unoptimized: true },
  eslint: { ignoreDuringBuilds: true },
};

export default nextConfig;
