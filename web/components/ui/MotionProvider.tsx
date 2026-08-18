"use client";

import { MotionConfig } from "framer-motion";
import type { ReactNode } from "react";

/**
 * 全站 Framer Motion 配置。reducedMotion="user" 会读取系统的减少动态偏好，
 * 将 layout / transform 类动画一并降级；CSS 动画仍由 globals.css 的媒体查询兜底。
 */
export default function MotionProvider({ children }: { children: ReactNode }) {
  return (
    <MotionConfig reducedMotion="user" transition={{ ease: [0.16, 1, 0.3, 1] }}>
      {children}
    </MotionConfig>
  );
}
