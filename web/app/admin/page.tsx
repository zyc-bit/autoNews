"use client";

// 管理员监控与用户管理面板（/admin）。隐藏路由：不在任何导航里出现。
//
// 三态：
//   404 → 本站未启用面板（.env 没配 AUTO_NEWS_ADMIN_TOKEN）
//   401 → 已启用但未登录，显示口令输入
//   200 → 渲染仪表盘
//
// 版式是「铺满宽屏的三栏」，不是居中的单列：
//   左栏（常驻）= 告警中心 + 系统健康  →「有没有出问题」
//   中栏（按 tab 切换）= 概览/管线/用户/信源/社区帖子/消息/配置  →「细节」
//   右栏（常驻）= 评论流 + 待处理请求 + 互动排行  →「现在有人在用吗」
// 两侧栏在 tab 之间不重渲内容，所以切分区时上下文不丢；宽表全部留在中栏，
// 那里才有横向空间。
//
// 刷新是手动的（顶栏按钮 + 上次刷新时间），不做轮询：面板是运维视图，
// 什么时候看数据由人决定，后台静默轮询只会让 SQLite 白挨查询。
//
// 静态导出友好的纯 client page：数据全部在浏览器侧经 /api/admin/* 拉取。
// 图表全部是纯 SVG/CSS（见 components/admin/Primitives.tsx），量级不同的指标
// 一律分开画（small multiples），不做双轴。

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { motion, type Variants } from "framer-motion";
import * as adminApi from "@/lib/admin/adminApi";
import type {
  AdminOverview,
  AdminRegistrationRequest,
  AdminUserDetail,
  AdminUserSummary,
} from "@/lib/admin/adminApi";
import { isApiError } from "@/lib/api";
import { buildAlerts, countBySeverity } from "@/lib/admin/adminAlerts";
import { ADMIN_TABS, tabFromHash, type AdminTab } from "@/lib/admin/adminTabs";
import { formatDateTime } from "@/lib/shared/format";
import AmbientBackground from "@/components/ui/AmbientBackground";
import DataError from "@/components/ui/DataError";
import ThemeToggle from "@/components/ui/ThemeToggle";
import AlertRail from "@/components/admin/AlertRail";
import BoardTab from "@/components/admin/BoardTab";
import ConfigTab from "@/components/admin/ConfigTab";
import LiveRail from "@/components/admin/LiveRail";
import MessagesTab from "@/components/admin/MessagesTab";
import OverviewTab from "@/components/admin/OverviewTab";
import PipelineTab from "@/components/admin/PipelineTab";
import SourcesTab from "@/components/admin/SourcesTab";
import UserDetail from "@/components/admin/UserDetail";
import UsersTab from "@/components/admin/UsersTab";

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

const container: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.06, delayChildren: 0.04 } },
};
const item: Variants = {
  hidden: { opacity: 0, y: 12 },
  show: { opacity: 1, y: 0, transition: { duration: 0.45, ease: [0.16, 1, 0.3, 1] } },
};

type Gate = "loading" | "disabled" | "locked" | "ready";

// ---------------------------------------------------------------------------
// 口令登录
// ---------------------------------------------------------------------------

function LoginCard({ onSuccess }: { onSuccess: () => void }) {
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!token || busy) return;
    setBusy(true);
    setError(null);
    try {
      await adminApi.adminLogin(token);
      setToken("");
      onSuccess();
    } catch (cause) {
      if (isApiError(cause, 429)) {
        setError("尝试过于频繁，请稍后再试。");
      } else if (isApiError(cause, 401)) {
        setError("口令不正确。");
      } else {
        setError(cause instanceof Error ? cause.message : "登录失败");
      }
      setBusy(false);
    }
  }

  return (
    <motion.form
      onSubmit={submit}
      initial={{ opacity: 0, scale: 0.97, y: 10 }}
      animate={{ opacity: 1, scale: 1, y: 0 }}
      transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
      className="relative mx-auto mt-16 flex max-w-md flex-col overflow-hidden rounded-pop border border-line bg-surface/80 px-8 py-10 shadow-pop backdrop-blur-md"
    >
      <span
        aria-hidden="true"
        className="bg-grid-fade pointer-events-none absolute inset-0"
      />
      <p className="relative font-data text-[10px] uppercase tracking-[0.3em] text-brand/75">
        Operator Access
      </p>
      <h1 className="relative mt-3 font-display text-xl font-semibold text-ink">
        管理员监控面板
      </h1>
      <p className="relative mt-1.5 text-[13px] leading-relaxed text-ink-3">
        管理员用户会凭当前账号直接进入；也可输入
        <code className="font-data text-[12px]"> AUTO_NEWS_ADMIN_TOKEN</code>{" "}
        配置的共享口令。
      </p>
      <input
        type="password"
        value={token}
        onChange={(event) => setToken(event.target.value)}
        autoFocus
        autoComplete="current-password"
        placeholder="管理员口令"
        aria-label="管理员口令"
        className={`relative mt-6 w-full rounded-lg border border-line-2/70 bg-surface-2/60 px-3.5 py-2.5 font-data text-[13px] text-ink placeholder:text-ink-3 focus:border-brand/60 focus:outline-none ${FOCUS_RING}`}
      />
      {error ? (
        <p role="alert" className="relative mt-2.5 text-[12px] text-danger">
          {error}
        </p>
      ) : null}
      <button
        type="submit"
        disabled={!token || busy}
        className={`relative mt-5 rounded-chip bg-brand px-6 py-2 text-sm font-semibold text-canvas transition-all duration-150 hover:glow-brand disabled:opacity-45 ${FOCUS_RING}`}
      >
        {busy ? "校验中…" : "进入面板"}
      </button>
      <p className="relative mt-4 text-[11px] leading-relaxed text-ink-3">
        连续失败会触发退避限制；登录记录会写入服务日志。
      </p>
    </motion.form>
  );
}

// ---------------------------------------------------------------------------
// 主页面
// ---------------------------------------------------------------------------

export default function AdminPage() {
  const [gate, setGate] = useState<Gate>("loading");
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [users, setUsers] = useState<AdminUserSummary[]>([]);
  const [registrationRequests, setRegistrationRequests] = useState<
    AdminRegistrationRequest[]
  >([]);
  const [detail, setDetail] = useState<AdminUserDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [deletingUserId, setDeletingUserId] = useState<number | null>(null);
  const [clearingAvatarUserId, setClearingAvatarUserId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<AdminTab>("overview");
  const [refreshing, setRefreshing] = useState(false);
  const [loadedAt, setLoadedAt] = useState<string | null>(null);
  // 当前希望展示的用户与请求序号同步维护：快速切换/关闭时，旧响应不能重新打开旧详情。
  const detailUserIdRef = useRef<number | null>(null);
  const detailRequestEpoch = useRef(0);

  const closeDetail = useCallback(() => {
    detailUserIdRef.current = null;
    detailRequestEpoch.current += 1;
    setDetail(null);
    setDetailLoading(false);
  }, []);

  const loadUserDetail = useCallback(async (userId: number) => {
    const epoch = ++detailRequestEpoch.current;
    if (detailUserIdRef.current !== userId) setDetail(null);
    detailUserIdRef.current = userId;
    setDetailLoading(true);
    try {
      const nextDetail = await adminApi.getAdminUser(userId);
      if (epoch !== detailRequestEpoch.current || detailUserIdRef.current !== userId) return;
      setDetail(nextDetail);
    } catch (cause) {
      if (epoch !== detailRequestEpoch.current || detailUserIdRef.current !== userId) return;
      if (isApiError(cause, 401)) {
        closeDetail();
        setGate("locked");
      } else if (isApiError(cause, 404)) {
        // 用户在列表加载后被删除，不代表整个管理面板未启用。
        closeDetail();
        setError("该用户已不存在，详情已关闭");
      } else {
        setError(cause instanceof Error ? cause.message : "加载用户详情失败");
      }
    } finally {
      if (epoch === detailRequestEpoch.current) setDetailLoading(false);
    }
  }, [closeDetail]);

  const load = useCallback(async (detailUserId: number | null = null) => {
    setError(null);
    setRefreshing(true);
    // 详情请求自行处理 404/401，并与面板主请求并行；不能让详情 404 落入下面的
    // “面板未启用”分支，也不能让它阻止列表与总览更新。
    const detailPromise =
      detailUserId === null ? Promise.resolve() : loadUserDetail(detailUserId);
    try {
      const [overviewData, userData, registrationData] = await Promise.all([
        adminApi.getAdminOverview(),
        adminApi.listAdminUsers(),
        adminApi.listAdminRegistrationRequests(),
      ]);
      setOverview(overviewData);
      setUsers(userData.users);
      setRegistrationRequests(registrationData.requests);
      setLoadedAt(new Date().toISOString());
      setGate("ready");
    } catch (cause) {
      if (isApiError(cause, 404)) {
        closeDetail();
        setGate("disabled");
      } else if (isApiError(cause, 401)) {
        closeDetail();
        setGate("locked");
      } else {
        setGate("ready");
        setError(cause instanceof Error ? cause.message : "加载失败");
      }
    } finally {
      await detailPromise;
      setRefreshing(false);
    }
  }, [closeDetail, loadUserDetail]);

  /** 顶部手动刷新要连同当前打开的用户详情一起更新，避免继续展示旧快照。 */
  const refresh = useCallback(
    () => load(detailUserIdRef.current),
    [load],
  );

  useEffect(() => {
    void load();
  }, [load]);

  // 挂载时回读 hash，让「刷新页面还停在同一个分区」成立。静态导出没有真实
  // 路由，所以只用 hash + replaceState，不产生历史记录堆积。还监听 hashchange：
  // 直接把 /admin/#pipeline 粘到已经打开的面板地址栏里也要能切过去。
  useEffect(() => {
    const sync = () => setTab(tabFromHash(window.location.hash));
    sync();
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);

  const selectTab = useCallback((next: AdminTab) => {
    setTab(next);
    closeDetail();
    window.history.replaceState(null, "", `#${next}`);
  }, [closeDetail]);

  const lockAdmin = useCallback(() => {
    closeDetail();
    setGate("locked");
  }, [closeDetail]);

  const disableAdmin = useCallback(() => {
    closeDetail();
    setGate("disabled");
  }, [closeDetail]);

  const alerts = useMemo(
    () => (overview ? buildAlerts(overview, users) : []),
    [overview, users],
  );
  const severity = useMemo(() => countBySeverity(alerts), [alerts]);

  const openUser = useCallback(
    async (userId: number) => {
      setError(null);
      await loadUserDetail(userId);
    },
    [loadUserDetail],
  );

  const deleteUser = useCallback(
    async (userId: number) => {
      setDeletingUserId(userId);
      setError(null);
      try {
        await adminApi.deleteAdminUser(userId);
        if (detailUserIdRef.current === userId) closeDetail();
        await load();
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "删除用户失败");
      } finally {
        setDeletingUserId(null);
      }
    },
    [closeDetail, load],
  );

  const clearUserAvatar = useCallback(
    async (userId: number) => {
      setClearingAvatarUserId(userId);
      setError(null);
      try {
        await adminApi.clearAdminUserAvatar(userId);
        // 详情与列表都带 avatarVersion，两份都要刷新才不会显示已清除的头像。
        await load(detailUserIdRef.current === userId ? userId : null);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "清除头像失败");
      } finally {
        setClearingAvatarUserId(null);
      }
    },
    [load],
  );

  const reviewRegistration = useCallback(
    async (requestId: number, decision: "approve" | "reject") => {
      if (decision === "approve") {
        await adminApi.approveAdminRegistrationRequest(requestId);
      } else {
        await adminApi.rejectAdminRegistrationRequest(requestId);
      }
      // 审核会同时改变用户列表和待审队列，两份数据一起重新拉取。
      await load();
    },
    [load],
  );

  async function clearSharedSession() {
    try {
      await adminApi.adminLogout();
      setOverview(null);
      setUsers([]);
      setRegistrationRequests([]);
      closeDetail();
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "清除共享口令会话失败");
    }
  }

  return (
    <div className="app-shell relative isolate min-h-screen bg-canvas text-ink">
      <AmbientBackground />

      <header className="command-bar panel-glass sticky top-0 z-30 border-x-0 border-t-0">
        <div className="mx-auto flex max-w-[1800px] flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2.5 xl:px-6">
          <a
            href="/"
            className={`rounded-chip px-2.5 py-1 text-[13px] font-medium text-brand-ink transition-colors duration-150 hover:bg-brand-soft ${FOCUS_RING}`}
          >
            ← 返回首页
          </a>
          <span className="hidden font-data text-[11px] uppercase tracking-[0.2em] text-ink-3 sm:inline">
            Ops Console · 管理
          </span>

          {gate === "ready" && overview ? (
            <nav
              aria-label="面板分区"
              className="order-last flex w-full flex-wrap items-center gap-1 sm:order-none sm:w-auto"
            >
              {ADMIN_TABS.map((entry) => (
                <button
                  key={entry.key}
                  type="button"
                  onClick={() => selectTab(entry.key)}
                  aria-current={tab === entry.key ? "page" : undefined}
                  className={`rounded-chip px-2.5 py-1 text-[13px] transition-colors duration-150 ${
                    tab === entry.key
                      ? "bg-brand-soft font-medium text-brand-ink"
                      : "text-ink-3 hover:text-ink-2"
                  } ${FOCUS_RING}`}
                >
                  {entry.label}
                </button>
              ))}
            </nav>
          ) : null}

          <div className="ml-auto flex items-center gap-1.5">
            {gate === "ready" ? (
              <>
                {severity.critical + severity.warning > 0 ? (
                  <span
                    className="hidden items-center gap-1.5 font-data text-[11px] sm:flex"
                    title="告警数量（详见左栏）"
                  >
                    {severity.critical > 0 ? (
                      <span className="text-danger">■ {severity.critical}</span>
                    ) : null}
                    {severity.warning > 0 ? (
                      <span className="text-gold">▲ {severity.warning}</span>
                    ) : null}
                  </span>
                ) : null}
                <span className="hidden font-data text-[10px] text-ink-3 md:inline">
                  {loadedAt ? `更新于 ${formatDateTime(loadedAt)}` : ""}
                </span>
                <button
                  type="button"
                  onClick={() => void refresh()}
                  disabled={refreshing}
                  className={`rounded-chip border border-line-2/60 px-2.5 py-1 text-[12px] text-ink-2 transition-colors hover:border-brand/60 hover:text-brand-ink disabled:opacity-50 ${FOCUS_RING}`}
                >
                  {refreshing ? "刷新中…" : "↻ 刷新"}
                </button>
                <button
                  type="button"
                  onClick={clearSharedSession}
                  className={`rounded-chip px-2 py-1 text-[12px] text-ink-3 transition-colors hover:text-ink-2 ${FOCUS_RING}`}
                >
                  清除口令会话
                </button>
              </>
            ) : null}
            <ThemeToggle compact />
          </div>
        </div>
      </header>

      <main className="relative z-10 mx-auto max-w-[1800px] px-4 py-4 xl:px-6">
        {gate === "loading" ? (
          <p
            role="status"
            className="flex items-center justify-center gap-2.5 py-20 text-sm text-ink-3"
          >
            <span aria-hidden="true" className="size-2 animate-blink rounded-full bg-brand" />
            面板数据接入中…
          </p>
        ) : gate === "disabled" ? (
          <div className="mx-auto mt-16 max-w-md rounded-pop border border-line bg-surface/80 px-8 py-10 text-center shadow-pop backdrop-blur-md">
            <p className="font-data text-[10px] uppercase tracking-[0.3em] text-ink-3">
              Not Enabled
            </p>
            <p className="mt-3 text-[15px] font-semibold text-ink">本站未启用管理面板</p>
            <p className="mt-2 text-[13px] leading-relaxed text-ink-3">
              在项目根 <code className="font-data text-[12px]">.env</code> 配置
              <code className="font-data text-[12px]"> AUTO_NEWS_ADMIN_TOKEN</code>
              （至少 16 位）后重启 web 服务即可开启。
            </p>
          </div>
        ) : gate === "locked" ? (
          <LoginCard onSuccess={() => void load()} />
        ) : (
          <motion.div variants={container} initial="hidden" animate="show">
            {error ? (
              <motion.div variants={item} className="mb-4">
                <DataError message={error} onRetry={() => void refresh()} compact />
              </motion.div>
            ) : null}

            {overview ? (
              <div
                className={`grid gap-4 lg:grid-cols-[300px_minmax(0,1fr)] xl:grid-cols-[300px_minmax(0,1fr)_300px] ${
                  refreshing ? "opacity-70 transition-opacity" : ""
                }`}
              >
                {/* 左栏：告警 + 健康 */}
                <motion.aside
                  variants={item}
                  aria-label="告警与系统健康"
                  className="signal-list-scroll lg:sticky lg:top-[60px] lg:max-h-[calc(100vh-76px)] lg:overflow-y-auto lg:pr-1"
                >
                  <AlertRail overview={overview} alerts={alerts} onJump={selectTab} />
                </motion.aside>

                {/* 中栏：分区内容或单用户下钻 */}
                <motion.div variants={item} className="min-w-0">
                  {detail ? (
                    <UserDetail
                      key={detail.user?.id ?? "missing-user"}
                      detail={detail}
                      onClose={closeDetail}
                      onDelete={(userId) => void deleteUser(userId)}
                      deleting={deletingUserId === detail.user?.id}
                      onClearAvatar={(userId) => void clearUserAvatar(userId)}
                      clearingAvatar={clearingAvatarUserId === detail.user?.id}
                    />
                  ) : (
                    <>
                      {tab === "overview" ? (
                        <OverviewTab
                          overview={overview}
                          users={users}
                          onJump={selectTab}
                        />
                      ) : null}
                      {tab === "pipeline" ? <PipelineTab runs={overview.runs} /> : null}
                      {tab === "users" ? (
                        <UsersTab
                          users={users}
                          registrationRequests={registrationRequests}
                          pendingRequests={overview.pendingSourceRequests}
                          totalsByStatus={{
                            sources: overview.totals.userSourcesByStatus,
                            interests: overview.totals.interestsByStatus,
                            requests: overview.totals.sourceRequestsByStatus,
                          }}
                          onSelect={(id) => void openUser(id)}
                          onReviewRegistration={reviewRegistration}
                        />
                      ) : null}
                      {tab === "sources" ? (
                        <SourcesTab
                          sourceHealth={overview.sourceHealth}
                          runs={overview.runs}
                          canonicalSources={overview.totals.canonicalSources}
                        />
                      ) : null}
                      {tab === "board" ? (
                        <BoardTab
                          refreshKey={loadedAt}
                          onSelectUser={(id) => void openUser(id)}
                          onUnauthorized={lockAdmin}
                          onDisabled={disableAdmin}
                        />
                      ) : null}
                      {tab === "messages" ? (
                        <MessagesTab recipientCount={overview.totals.users} />
                      ) : null}
                      {tab === "config" ? (
                        <ConfigTab config={overview.config} site={overview.site} />
                      ) : null}
                    </>
                  )}
                  {detailLoading ? (
                    <p role="status" className="mt-2 text-[11px] text-ink-3">
                      正在加载用户详情…
                    </p>
                  ) : null}
                  <p className="mt-4 pb-2 text-center text-[11px] leading-relaxed text-ink-3">
                    用户删除操作需二次确认且无法撤销 · 访问日期按
                    {overview.site.analyticsTimezone} 自然日聚合，时刻按北京时间显示
                  </p>
                </motion.div>

                {/* 右栏：实时流 + 排行。lg 只有两栏时它落到内容下方、横排三格。 */}
                <motion.aside
                  variants={item}
                  aria-label="实时流与排行"
                  className="signal-list-scroll lg:col-span-2 xl:col-span-1 xl:sticky xl:top-[60px] xl:max-h-[calc(100vh-76px)] xl:overflow-y-auto xl:pl-1"
                >
                  <LiveRail
                    comments={overview.recentComments}
                    requests={overview.pendingSourceRequests}
                    users={users}
                    onSelectUser={(id) => void openUser(id)}
                    className="grid items-start gap-3 lg:grid-cols-3 xl:grid-cols-1"
                  />
                </motion.aside>
              </div>
            ) : null}
          </motion.div>
        )}
      </main>
    </div>
  );
}
