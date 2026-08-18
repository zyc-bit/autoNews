"use client";

import { useEffect, useRef, type CSSProperties } from "react";
import { useReducedMotion } from "framer-motion";

type AmbientProperties = CSSProperties & {
  "--ambient-x": string;
  "--ambient-y": string;
  "--ambient-shift-x": string;
  "--ambient-shift-y": string;
};

const INITIAL_POSITION: AmbientProperties = {
  "--ambient-x": "50vw",
  "--ambient-y": "28vh",
  "--ambient-shift-x": "0px",
  "--ambient-shift-y": "0px",
};

/**
 * Viewport-level decorative atmosphere. Mount it before the page content and
 * keep the content in a higher stacking layer (for example `relative z-10`).
 * The root never accepts pointer events and is hidden from assistive tech.
 */
export default function AmbientBackground() {
  const rootRef = useRef<HTMLDivElement>(null);
  const reduceMotion = useReducedMotion();

  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;

    const setRestingPosition = () => {
      root.style.setProperty("--ambient-x", "50vw");
      root.style.setProperty("--ambient-y", "28vh");
      root.style.setProperty("--ambient-shift-x", "0px");
      root.style.setProperty("--ambient-shift-y", "0px");
    };

    const finePointer = window.matchMedia("(hover: hover) and (pointer: fine)");
    if (reduceMotion || !finePointer.matches) {
      setRestingPosition();
      return;
    }

    let frame: number | null = null;
    let currentX = window.innerWidth * 0.5;
    let currentY = window.innerHeight * 0.28;
    let targetX = currentX;
    let targetY = currentY;

    const paint = () => {
      frame = null;

      // A low-pass interpolation keeps the glow drifting instead of tracking
      // the cursor mechanically. The loop stops as soon as it has converged.
      currentX += (targetX - currentX) * 0.055;
      currentY += (targetY - currentY) * 0.055;

      const viewportWidth = Math.max(window.innerWidth, 1);
      const viewportHeight = Math.max(window.innerHeight, 1);
      const shiftX = ((currentX / viewportWidth - 0.5) * 24).toFixed(2);
      const shiftY = ((currentY / viewportHeight - 0.5) * 18).toFixed(2);

      root.style.setProperty("--ambient-x", `${currentX.toFixed(2)}px`);
      root.style.setProperty("--ambient-y", `${currentY.toFixed(2)}px`);
      root.style.setProperty("--ambient-shift-x", `${shiftX}px`);
      root.style.setProperty("--ambient-shift-y", `${shiftY}px`);

      if (Math.hypot(targetX - currentX, targetY - currentY) > 0.35) {
        frame = window.requestAnimationFrame(paint);
      }
    };

    const schedulePaint = () => {
      if (frame === null) frame = window.requestAnimationFrame(paint);
    };

    const handlePointerMove = (event: PointerEvent) => {
      // Touch scrolling should remain completely untouched by the decoration.
      if (event.pointerType === "touch") return;
      targetX = event.clientX;
      targetY = event.clientY;
      schedulePaint();
    };

    const handleResize = () => {
      targetX = Math.min(targetX, window.innerWidth);
      targetY = Math.min(targetY, window.innerHeight);
      schedulePaint();
    };

    const recenter = () => {
      targetX = window.innerWidth * 0.5;
      targetY = window.innerHeight * 0.28;
      schedulePaint();
    };

    window.addEventListener("pointermove", handlePointerMove, { passive: true });
    window.addEventListener("resize", handleResize, { passive: true });
    window.addEventListener("blur", recenter);

    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("resize", handleResize);
      window.removeEventListener("blur", recenter);
      if (frame !== null) window.cancelAnimationFrame(frame);
    };
  }, [reduceMotion]);

  return (
    <div
      ref={rootRef}
      aria-hidden="true"
      className="ambient-background pointer-events-none fixed inset-0 z-0 select-none overflow-hidden"
      style={INITIAL_POSITION}
    >
      <div className="ambient-nebula" />
      <div className="ambient-pointer-glow" />
      <div className="ambient-stars ambient-stars-far" />
      <div className="ambient-stars ambient-stars-near" />

      <div className="ambient-orbit-cluster">
        <span className="ambient-orbit ambient-orbit-outer" />
        <span className="ambient-orbit ambient-orbit-middle" />
        <span className="ambient-orbit ambient-orbit-inner" />
        <span className="ambient-orbit-core" />
      </div>

      <div className="ambient-horizon">
        <span />
      </div>

      <style jsx>{`
        .ambient-background {
          contain: strict;
          isolation: isolate;
          pointer-events: none;
        }

        .ambient-nebula,
        .ambient-pointer-glow,
        .ambient-stars,
        .ambient-orbit-cluster,
        .ambient-horizon {
          position: absolute;
          pointer-events: none;
        }

        .ambient-nebula {
          inset: -18%;
          opacity: 0.52;
          background:
            radial-gradient(
              ellipse 34% 30% at 16% 14%,
              color-mix(in srgb, var(--brand) 13%, transparent),
              transparent 72%
            ),
            radial-gradient(
              ellipse 30% 26% at 84% 10%,
              color-mix(in srgb, var(--accent) 12%, transparent),
              transparent 74%
            ),
            radial-gradient(
              ellipse 38% 28% at 58% 92%,
              color-mix(in srgb, var(--brand) 7%, transparent),
              transparent 75%
            );
          filter: blur(22px) saturate(1.12);
          animation: ambient-nebula-breathe 18s ease-in-out infinite alternate;
        }

        .ambient-pointer-glow {
          left: 0;
          top: 0;
          width: min(46rem, 72vw);
          aspect-ratio: 1;
          border-radius: 50%;
          opacity: 0.88;
          background: radial-gradient(
            circle,
            color-mix(in srgb, var(--brand) 16%, transparent),
            color-mix(in srgb, var(--brand) 5%, transparent) 42%,
            transparent 72%
          );
          filter: blur(4px) saturate(1.15);
          transform: translate3d(
            calc(var(--ambient-x) - 50%),
            calc(var(--ambient-y) - 50%),
            0
          );
          will-change: transform;
        }

        .ambient-stars {
          inset: -8%;
          transform: translate3d(var(--ambient-shift-x), var(--ambient-shift-y), 0);
          will-change: transform;
        }

        .ambient-stars-far {
          opacity: 0.42;
          background-image:
            radial-gradient(
              circle,
              color-mix(in srgb, var(--ink) 34%, transparent) 0 0.55px,
              transparent 0.9px
            ),
            radial-gradient(
              circle,
              color-mix(in srgb, var(--brand) 42%, transparent) 0 0.65px,
              transparent 1px
            ),
            radial-gradient(
              circle,
              color-mix(in srgb, var(--accent) 36%, transparent) 0 0.5px,
              transparent 0.9px
            );
          background-position: 13px 19px, 47px 71px, 89px 31px;
          background-size: 67px 79px, 127px 139px, 181px 193px;
          animation: ambient-stars-far-drift 52s linear infinite alternate;
        }

        .ambient-stars-near {
          inset: -12%;
          opacity: 0.58;
          background-image:
            radial-gradient(
              circle,
              color-mix(in srgb, var(--ink) 58%, transparent) 0 0.8px,
              transparent 1.25px
            ),
            radial-gradient(
              circle,
              color-mix(in srgb, var(--brand) 68%, transparent) 0 1px,
              transparent 1.45px
            );
          background-position: 23px 41px, 103px 17px;
          background-size: 149px 163px, 263px 277px;
          animation: ambient-stars-near-drift 38s ease-in-out infinite alternate;
        }

        .ambient-orbit-cluster {
          top: clamp(-17rem, -18vw, -7rem);
          right: clamp(-16rem, -14vw, -6rem);
          width: clamp(25rem, 43vw, 43rem);
          aspect-ratio: 1;
          opacity: 0.5;
          transform: translate3d(var(--ambient-shift-x), var(--ambient-shift-y), 0);
          will-change: transform;
        }

        .ambient-orbit,
        .ambient-orbit-core {
          position: absolute;
          inset: 50% auto auto 50%;
          display: block;
          aspect-ratio: 1;
          border-radius: 999px;
        }

        .ambient-orbit {
          border: 1px solid color-mix(in srgb, var(--line-2) 58%, transparent);
        }

        .ambient-orbit::before,
        .ambient-orbit::after {
          content: "";
          position: absolute;
          border-radius: 999px;
        }

        .ambient-orbit::before {
          top: -2px;
          left: 50%;
          width: 5px;
          height: 5px;
          background: var(--brand);
          box-shadow:
            0 0 8px color-mix(in srgb, var(--brand) 80%, transparent),
            0 0 20px color-mix(in srgb, var(--brand) 50%, transparent);
        }

        .ambient-orbit::after {
          right: 12%;
          bottom: 12%;
          width: 3px;
          height: 3px;
          background: var(--accent);
          box-shadow: 0 0 12px color-mix(in srgb, var(--accent) 70%, transparent);
        }

        .ambient-orbit-outer {
          width: 100%;
          border-style: dashed;
          border-color: color-mix(in srgb, var(--brand) 24%, transparent);
          transform: translate(-50%, -50%);
          animation: ambient-orbit-clockwise 42s linear infinite;
        }

        .ambient-orbit-middle {
          width: 70%;
          border-right-color: color-mix(in srgb, var(--accent) 55%, transparent);
          border-bottom-color: transparent;
          transform: translate(-50%, -50%);
          animation: ambient-orbit-counter 28s linear infinite;
        }

        .ambient-orbit-inner {
          width: 39%;
          border-top-color: color-mix(in srgb, var(--brand) 68%, transparent);
          border-left-color: transparent;
          transform: translate(-50%, -50%);
          animation: ambient-orbit-clockwise 19s linear infinite;
        }

        .ambient-orbit-core {
          width: 6.5%;
          transform: translate(-50%, -50%);
          background: radial-gradient(
            circle,
            color-mix(in srgb, var(--brand) 55%, transparent),
            color-mix(in srgb, var(--accent) 14%, transparent) 45%,
            transparent 72%
          );
          box-shadow:
            0 0 22px color-mix(in srgb, var(--brand) 24%, transparent),
            0 0 64px color-mix(in srgb, var(--accent) 15%, transparent);
        }

        .ambient-horizon {
          left: clamp(-19rem, -18vw, -8rem);
          bottom: clamp(-20rem, -22vw, -10rem);
          width: clamp(34rem, 58vw, 58rem);
          aspect-ratio: 1;
          border: 1px solid color-mix(in srgb, var(--brand) 18%, transparent);
          border-radius: 50%;
          opacity: 0.55;
          transform: translate3d(var(--ambient-shift-x), var(--ambient-shift-y), 0)
            rotate(-14deg);
        }

        .ambient-horizon::before,
        .ambient-horizon::after,
        .ambient-horizon span {
          content: "";
          position: absolute;
          inset: 9%;
          border: 1px solid color-mix(in srgb, var(--line-2) 40%, transparent);
          border-radius: 50%;
        }

        .ambient-horizon::after {
          inset: 25%;
          border-style: dashed;
          border-color: color-mix(in srgb, var(--accent) 24%, transparent);
          animation: ambient-horizon-spin 48s linear infinite;
        }

        .ambient-horizon span {
          inset: 41%;
          border-color: color-mix(in srgb, var(--brand) 32%, transparent);
        }

        @keyframes ambient-nebula-breathe {
          0% {
            transform: translate3d(-1.5%, 1%, 0) scale(0.98);
          }
          100% {
            transform: translate3d(1.5%, -1.25%, 0) scale(1.04);
          }
        }

        @keyframes ambient-stars-far-drift {
          0% {
            transform: translate3d(
              calc(var(--ambient-shift-x) - 10px),
              calc(var(--ambient-shift-y) - 7px),
              0
            );
          }
          100% {
            transform: translate3d(
              calc(var(--ambient-shift-x) + 10px),
              calc(var(--ambient-shift-y) + 7px),
              0
            );
          }
        }

        @keyframes ambient-stars-near-drift {
          0% {
            transform: translate3d(
              calc(var(--ambient-shift-x) + 8px),
              calc(var(--ambient-shift-y) - 5px),
              0
            );
            opacity: 0.4;
          }
          58% {
            opacity: 0.66;
          }
          100% {
            transform: translate3d(
              calc(var(--ambient-shift-x) - 8px),
              calc(var(--ambient-shift-y) + 5px),
              0
            );
            opacity: 0.48;
          }
        }

        @keyframes ambient-orbit-clockwise {
          from {
            transform: translate(-50%, -50%) rotate(0deg);
          }
          to {
            transform: translate(-50%, -50%) rotate(360deg);
          }
        }

        @keyframes ambient-orbit-counter {
          from {
            transform: translate(-50%, -50%) rotate(360deg);
          }
          to {
            transform: translate(-50%, -50%) rotate(0deg);
          }
        }

        @keyframes ambient-horizon-spin {
          from {
            transform: rotate(360deg);
          }
          to {
            transform: rotate(0deg);
          }
        }

        @media (max-width: 640px) {
          .ambient-pointer-glow {
            opacity: 0.68;
          }

          .ambient-stars-near,
          .ambient-orbit-cluster {
            display: none;
          }

          .ambient-horizon {
            left: -22rem;
            opacity: 0.34;
          }
        }

        @media (hover: none), (pointer: coarse) {
          .ambient-nebula,
          .ambient-stars,
          .ambient-orbit,
          .ambient-horizon::after {
            animation: none;
          }

          .ambient-stars-near,
          .ambient-orbit-cluster {
            display: none;
          }
        }

        @media (prefers-reduced-motion: reduce) {
          .ambient-nebula,
          .ambient-stars,
          .ambient-orbit,
          .ambient-horizon::after {
            animation: none !important;
          }

          .ambient-stars,
          .ambient-orbit-cluster,
          .ambient-horizon {
            transform: none !important;
            will-change: auto;
          }
        }
      `}</style>
    </div>
  );
}
