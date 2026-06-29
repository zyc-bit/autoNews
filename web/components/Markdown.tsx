import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

/** 渲染 run.summary_markdown。纯展示，可作为 Server Component。 */
export default function Markdown({ children }: { children: string }) {
  return (
    <div className="prose prose-slate max-w-none dark:prose-invert prose-headings:font-semibold prose-a:text-blue-600 prose-a:no-underline hover:prose-a:underline">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{children}</ReactMarkdown>
    </div>
  );
}
