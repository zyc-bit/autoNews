import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

/** 渲染速递/正文 markdown。外链一律新标签页打开。纯展示，可作为 Server Component。 */
export default function Markdown({ children }: { children: string }) {
  return (
    <div className="prose prose-slate max-w-none dark:prose-invert prose-headings:font-semibold prose-a:text-indigo-600 prose-a:no-underline hover:prose-a:underline dark:prose-a:text-indigo-400 prose-p:leading-[1.8] prose-li:leading-[1.8]">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ node: _node, ...props }) => <a {...props} target="_blank" rel="noreferrer" />,
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
