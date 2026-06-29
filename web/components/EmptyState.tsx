import { isSupabaseConfigured } from "@/lib/supabase";

export default function EmptyState() {
  return (
    <div className="rounded-2xl border border-dashed border-slate-300 p-10 text-center text-sm text-slate-500 dark:border-slate-700">
      {isSupabaseConfigured ? (
        <p>
          还没有数据。请确认后端已运行 <code className="rounded bg-slate-100 px-1 dark:bg-slate-800">autonews run</code>{" "}
          且成功 synced 到 Supabase。
        </p>
      ) : (
        <p>
          尚未配置 Supabase。请在{" "}
          <code className="rounded bg-slate-100 px-1 dark:bg-slate-800">web/.env.local</code>{" "}
          填入 <code>NEXT_PUBLIC_SUPABASE_URL</code> 和{" "}
          <code>NEXT_PUBLIC_SUPABASE_ANON_KEY</code>，然后重启 dev server。
        </p>
      )}
    </div>
  );
}
