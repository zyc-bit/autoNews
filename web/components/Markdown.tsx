import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { safeHttpUrl } from "@/lib/url";

/** 渲染速递/正文 markdown。外链一律新标签页打开。纯展示，可作为 Server Component。 */
export default function Markdown({ children }: { children: string }) {
  return (
    <div className="prose prose-slate max-w-none dark:prose-invert prose-headings:font-semibold prose-a:text-indigo-600 prose-a:no-underline hover:prose-a:underline dark:prose-a:text-indigo-400 prose-p:leading-[1.8] prose-li:leading-[1.8]">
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
                className={
                  isOriginalTitle
                    ? "text-xl font-semibold leading-tight text-slate-500 dark:text-slate-400"
                    : undefined
                }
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
