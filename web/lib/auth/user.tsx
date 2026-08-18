"use client";

// 用户身份 + 反馈状态的全局 context（在 app/layout.tsx 挂一次，所有页面共享）。
// 职责：
//   1. 身份：首渲染调 /api/me 判定登录态；login() 走 POST /api/users 密码认证。
//   2. 登录引导：任何需要登录的操作（反馈/收藏/评论）在未登录时调 requestLogin()
//      弹出昵称输入框，由 Provider 统一渲染 <LoginDialog>。
//   3. 收藏：登录后从 GET /api/favorites 加载为 Set，toggle 乐观更新、失败回滚；
//      首次登录时把旧 localStorage 收藏（autonews.starred.v1）一次性合并上传。
//   4. 👍/👎：按 itemId 维护覆盖层（服务端返回的计数为展示起点，用户操作乐观叠加，
//      my_feedback 以服务端响应为准），行卡片与详情区据此保持同步。

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import * as api from "../api";
import LoginDialog from "@/components/auth/LoginDialog";
import type { FeedbackSignal } from "../brief/types";

export type AuthUser = api.ApiUser;

export type FeedbackState = {
  my: FeedbackSignal[];
  likeCount: number;
  dislikeCount: number;
};

/** 行卡片/详情共用：只需要这三个字段即可算出展示态。 */
export type FeedbackTarget = {
  id: string;
  like_count: number;
  dislike_count: number;
  my_feedback: FeedbackSignal[];
};

type UserContextValue = {
  user: AuthUser | null;
  /** 首次 /api/me 判定完成前为 true，消费方据此避免「未登录」态闪烁。 */
  authLoading: boolean;
  /** 密码登录；旧账号首次登录会先返回确认设密步骤。 */
  login: (
    nickname: string,
    password: string,
    passwordConfirmation?: string,
  ) => Promise<api.ApiLoginResponse>;
  /** 打开登录框（需要登录的操作在未登录时调用）。 */
  requestLogin: () => void;
  /**
   * 头像上传/删除后就地更新身份里的版本号（顶栏与画像页同时刷新）。
   * userId 与当前身份不一致时忽略：上传途中切了账号，不能把 A 的头像写到 B 上。
   */
  applyAvatarVersion: (userId: AuthUser["id"], version: string | null) => void;
  favorites: Set<string>;
  favoritesLoaded: boolean;
  toggleFavorite: (itemId: string) => void;
  feedbackFor: (item: FeedbackTarget) => FeedbackState;
  toggleFeedback: (item: FeedbackTarget, signal: FeedbackSignal) => void;
  /** 记录原文打开；明确判定为游客后静默跳过。 */
  trackClick: (itemId: string) => void;
  /** 记录条目从折叠态变为展开态；明确判定为游客后静默跳过。 */
  trackExpand: (itemId: string) => void;
};

const UserContext = createContext<UserContextValue | null>(null);

/** 旧 localStorage 收藏键：登录后一次性合并上传，成功后删除。已读键（read.v1）保持本地方案不动。 */
const LEGACY_STARRED_KEY = "autonews.starred.v1";

function readLegacyStarred(): string[] {
  try {
    const raw = window.localStorage.getItem(LEGACY_STARRED_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === "string") : [];
  } catch {
    return [];
  }
}

export function UserProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [loginOpen, setLoginOpen] = useState(false);
  const [favorites, setFavorites] = useState<Set<string>>(new Set());
  const [favoritesLoaded, setFavoritesLoaded] = useState(false);
  const [feedbackOverlay, setFeedbackOverlay] = useState<Map<string, FeedbackState>>(new Map());
  // 防止旧身份的 /api/me 响应覆盖新登录态（切换账号时序保护）。
  const authEpoch = useRef(0);

  const refreshFavorites = useCallback(async (epoch: number) => {
    try {
      const data = await api.listFavorites();
      if (epoch !== authEpoch.current) return;
      setFavorites(new Set(data.items.map((item) => item.id)));
    } catch {
      // 401（身份刚好被切换）或网络异常：保持现状，下次操作时再试
    } finally {
      if (epoch === authEpoch.current) setFavoritesLoaded(true);
    }
  }, []);

  // 首次渲染：cookie 里有 token 即恢复身份，401 即游客。
  useEffect(() => {
    const epoch = authEpoch.current;
    api
      .getMe()
      .then((data) => {
        if (epoch !== authEpoch.current) return;
        setUser(data.user);
        void refreshFavorites(epoch);
      })
      .catch(() => {
        // 401 = 未登录；其他错误也按游客降级，不阻塞内容浏览
      })
      .finally(() => {
        if (epoch === authEpoch.current) setAuthLoading(false);
      });
  }, [refreshFavorites]);

  const login = useCallback(
    async (nickname: string, password: string, passwordConfirmation?: string) => {
      const switchingUser = user !== null;
      const data = await api.login(nickname, password, passwordConfirmation);
      // 待审核和首次设密确认都不创建身份 cookie，也不能覆盖当前登录态。
      if ("registrationRequest" in data || "passwordSetupRequired" in data) return data;

      const epoch = ++authEpoch.current;
      setUser(data.user);
      setFeedbackOverlay(new Map()); // 反馈覆盖层属于旧身份，作废
      setFavorites(new Set()); // 不让新身份短暂看到旧身份的星标
      setFavoritesLoaded(false);

      // 迁移桥：旧 localStorage 收藏一次性合并上传，成功后删除本地键。
      // 切换已有账号时不迁移，避免共享终端把 A 的旧本地收藏写进 B。
      const legacy = switchingUser ? [] : readLegacyStarred();
      if (legacy.length > 0) {
        const results = await Promise.allSettled(legacy.map((id) => api.setFavorite(id, true)));
        if (results.every((r) => r.status === "fulfilled")) {
          try {
            window.localStorage.removeItem(LEGACY_STARRED_KEY);
          } catch {
            // 隐私模式等场景删除失败可忽略；重复上传幂等，无副作用
          }
        }
      }
      await refreshFavorites(epoch);
      return data;
    },
    [refreshFavorites, user],
  );

  const requestLogin = useCallback(() => setLoginOpen(true), []);

  // 不重新拉 /api/me：上传/删除的响应已带权威版本号，省一个往返。
  const applyAvatarVersion = useCallback(
    (userId: AuthUser["id"], version: string | null) => {
      setUser((prev) =>
        prev && prev.id === userId ? { ...prev, avatarVersion: version } : prev,
      );
    },
    [],
  );

  const toggleFavorite = useCallback(
    (itemId: string) => {
      if (!user) {
        requestLogin();
        return;
      }
      const epoch = authEpoch.current;
      const on = !favorites.has(itemId);
      setFavorites((prev) => {
        const next = new Set(prev);
        if (on) next.add(itemId);
        else next.delete(itemId);
        return next;
      });
      api.setFavorite(itemId, on).catch(() => {
        if (epoch !== authEpoch.current) return;
        // 回滚乐观更新
        setFavorites((prev) => {
          const next = new Set(prev);
          if (on) next.delete(itemId);
          else next.add(itemId);
          return next;
        });
      });
    },
    [user, favorites, requestLogin],
  );

  const feedbackFor = useCallback(
    (item: FeedbackTarget): FeedbackState => {
      return (
        feedbackOverlay.get(item.id) ?? {
          my: item.my_feedback,
          likeCount: item.like_count,
          dislikeCount: item.dislike_count,
        }
      );
    },
    [feedbackOverlay],
  );

  const toggleFeedback = useCallback(
    (item: FeedbackTarget, signal: FeedbackSignal) => {
      if (!user) {
        requestLogin();
        return;
      }
      const epoch = authEpoch.current;
      const prev =
        feedbackOverlay.get(item.id) ?? {
          my: item.my_feedback,
          likeCount: item.like_count,
          dislikeCount: item.dislike_count,
        };
      const on = !prev.my.includes(signal);
      // 乐观更新，镜像服务端的 like/dislike 互斥语义。
      const optimistic: FeedbackState = { my: [...prev.my], likeCount: prev.likeCount, dislikeCount: prev.dislikeCount };
      if (on) {
        if (signal === "like") {
          optimistic.likeCount += 1;
          if (optimistic.my.includes("dislike")) optimistic.dislikeCount -= 1;
        } else {
          optimistic.dislikeCount += 1;
          if (optimistic.my.includes("like")) optimistic.likeCount -= 1;
        }
        optimistic.my = [signal];
      } else {
        if (signal === "like") optimistic.likeCount -= 1;
        else optimistic.dislikeCount -= 1;
        optimistic.my = [];
      }
      setFeedbackOverlay((map) => new Map(map).set(item.id, optimistic));

      api
        .postFeedback(item.id, signal, on)
        .then((res) => {
          if (epoch !== authEpoch.current) return;
          // my_feedback 以服务端为准（互斥切换的最终结果）；计数保留乐观值
          // （响应不含计数，避免为此再拉一次详情）。
          setFeedbackOverlay((map) =>
            new Map(map).set(item.id, {
              my: res.myFeedback.filter((v): v is FeedbackSignal => v === "like" || v === "dislike"),
              likeCount: optimistic.likeCount,
              dislikeCount: optimistic.dislikeCount,
            }),
          );
        })
        .catch((cause) => {
          if (epoch !== authEpoch.current) return;
          if (api.isApiError(cause, 401)) requestLogin();
          setFeedbackOverlay((map) => new Map(map).set(item.id, prev));
        });
    },
    [user, feedbackOverlay, requestLogin],
  );

  const trackClick = useCallback(
    (itemId: string) => {
      // /api/me 尚未返回时 cookie 可能已经有效，照常尝试，避免身份恢复竞态漏报。
      if (!authLoading && !user) return;
      void api.trackClick(itemId).catch((cause) => {
        // 身份恢复最终落到游客时 401 是预期结果，不制造控制台噪音。
        if (!user && api.isApiError(cause, 401)) return;
        console.warn("原文打开上报失败", { itemId, cause });
      });
    },
    [authLoading, user],
  );

  const trackExpand = useCallback(
    (itemId: string) => {
      if (!authLoading && !user) return;
      void api.trackExpand(itemId).catch((cause) => {
        if (!user && api.isApiError(cause, 401)) return;
        console.warn("条目展开上报失败", { itemId, cause });
      });
    },
    [authLoading, user],
  );

  const value = useMemo<UserContextValue>(
    () => ({
      user,
      authLoading,
      login,
      requestLogin,
      applyAvatarVersion,
      favorites,
      favoritesLoaded,
      toggleFavorite,
      feedbackFor,
      toggleFeedback,
      trackClick,
      trackExpand,
    }),
    [
      user,
      authLoading,
      login,
      requestLogin,
      applyAvatarVersion,
      favorites,
      favoritesLoaded,
      toggleFavorite,
      feedbackFor,
      toggleFeedback,
      trackClick,
      trackExpand,
    ],
  );

  return (
    <UserContext.Provider value={value}>
      {children}
      <LoginDialog
        open={loginOpen}
        onClose={() => setLoginOpen(false)}
        onLogin={login}
      />
    </UserContext.Provider>
  );
}

export function useUser(): UserContextValue {
  const ctx = useContext(UserContext);
  if (!ctx) throw new Error("useUser 必须在 <UserProvider> 内使用");
  return ctx;
}
