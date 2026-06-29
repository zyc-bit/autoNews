import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // 暂未引入 ESLint 配置，避免 build 因缺少 eslint 而中断。
  eslint: { ignoreDuringBuilds: true },
};

export default nextConfig;
