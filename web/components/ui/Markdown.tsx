import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { safeHttpUrl } from "@/lib/shared/url";

/**
 * prose 排版定制：直接覆盖 typography 插件的 --tw-prose-* CSS 变量指向设计令牌，
 * 一套 class 即可同时适配明暗主题，免去 dark:prose-invert 分叉。
 * 结构性细节（标题留白、代码块、引用左线、表格边框、列表间距）用 prose-* 修饰符单独调教。
 */
const PROSE_CLASSES = [
  "prose max-w-none",
  // 颜色变量 → 令牌，明暗主题自动生效
  "[--tw-prose-body:var(--ink)] [--tw-prose-headings:var(--ink)] [--tw-prose-lead:var(--ink-2)]",
  "[--tw-prose-links:var(--brand-ink)] [--tw-prose-bold:var(--ink)] [--tw-prose-counters:var(--ink-3)]",
  "[--tw-prose-bullets:var(--ink-3)] [--tw-prose-hr:var(--line)] [--tw-prose-quotes:var(--ink-2)]",
  "[--tw-prose-quote-borders:var(--brand)] [--tw-prose-captions:var(--ink-3)] [--tw-prose-code:var(--ink)]",
  "[--tw-prose-pre-code:var(--ink)] [--tw-prose-pre-bg:var(--surface-2)] [--tw-prose-th-borders:var(--line)]",
  "[--tw-prose-td-borders:var(--line)]",
  // 标题：display 字体；二级标题底部加细分隔线，撑起长文小节感
  "prose-headings:font-display prose-headings:font-semibold prose-headings:tracking-tight",
  "prose-h2:mt-10 prose-h2:mb-4 prose-h2:border-b prose-h2:border-line prose-h2:pb-2.5 prose-h2:text-xl",
  "prose-h3:mt-8 prose-h3:mb-3 prose-h3:text-base",
  // 正文/列表：中文宽松行高 1.85（设计规范 §2.3）
  "prose-p:leading-[1.85] prose-li:leading-[1.85] prose-li:my-1 prose-li:marker:text-ink-3",
  "prose-ul:my-3 prose-ol:my-3",
  // 链接：品牌文字色 + 弱化下划线，hover 时下划线转品牌色
  "prose-a:font-normal prose-a:text-brand-ink prose-a:underline prose-a:underline-offset-4",
  "prose-a:decoration-line-2 prose-a:transition-colors prose-a:duration-150 hover:prose-a:decoration-brand",
  // 引用：3px 品牌色左线 + brand-soft 浅底，去掉默认斜体（中文斜体观感差）
  "prose-blockquote:border-l-[3px] prose-blockquote:border-l-brand prose-blockquote:font-normal prose-blockquote:not-italic prose-blockquote:text-ink-2",
  "prose-blockquote:rounded-r-lg prose-blockquote:bg-brand-soft/40 prose-blockquote:py-1 prose-blockquote:pr-4",
  // 行内代码：去掉默认反引号装饰，换成浅底徽章感
  "prose-code:rounded prose-code:bg-surface-2 prose-code:px-1 prose-code:py-0.5 prose-code:text-[0.9em] prose-code:font-normal",
  "prose-code:before:content-none prose-code:after:content-none",
  // 代码块：surface-2 底 + 卡片圆角 + 扫描线纹理（CRT 数据终端质感，小面积克制使用）
  "prose-pre:rounded-card prose-pre:border prose-pre:border-line prose-pre:bg-surface-2 prose-pre:bg-scanlines",
  // 分隔线与表格：表头浅底压出层次
  "prose-hr:my-8 prose-hr:border-line",
  "prose-thead:border-line-2 prose-thead:bg-surface-2/60 prose-th:border-line prose-td:border-line",
  "prose-img:rounded-card",
].join(" ");

/**
 * 紧凑档：长河的原地展开区栏宽只有 720px，且正文上方就是 13.5px 的要点列表，
 * 用默认 prose 尺度会出现明显的字号台阶，这里整体降一档并压掉首元素的上边距。
 */
const COMPACT_CLASSES = [
  "prose-sm",
  "prose-h2:mt-7 prose-h2:mb-3 prose-h2:text-[17px]",
  "prose-h3:mt-5 prose-h3:mb-2 prose-h3:text-[15px]",
  "prose-p:leading-[1.8] prose-li:leading-[1.8]",
  "[&>*:first-child]:mt-0",
].join(" ");

/** 渲染速递/正文 markdown。外链一律新标签页打开。纯展示，可作为 Server Component。 */
export default function Markdown({
  children,
  compact = false,
}: {
  children: string;
  compact?: boolean;
}) {
  return (
    <div className={compact ? `${PROSE_CLASSES} ${COMPACT_CLASSES}` : PROSE_CLASSES}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ node: _node, href, children, ...props }) => {
            const safeHref = safeHttpUrl(href);
            return safeHref ? (
              <a {...props} href={safeHref} target="_blank" rel="noreferrer">
                {children}
              </a>
            ) : (
              <span>{children}</span>
            );
          },
          p: ({ node: _node, children, ...props }) => {
            const text = String(children);
            const isOriginalTitle = text.startsWith("原题：");
            return (
              <p
                {...props}
                className={isOriginalTitle ? "text-lg font-normal leading-snug text-ink-2" : undefined}
              >
                {children}
              </p>
            );
          },
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
