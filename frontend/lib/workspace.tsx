"use client";

/**
 * App-wide state: who is logged in, their knowledge base, and their chat history.
 * Loaded once after login, refreshed after any change, shared by the sidebar and pages.
 *
 * Chat history is paged: the sidebar shows the newest `chats_page_size` (20) chats
 * and "Load more" fetches the next page. Nothing is deleted automatically.
 *
 * Guests (no account) get the full app. After their first answer we offer, once per
 * browser session, to save their chats by creating an account (see SaveChatsDialog).
 */

import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

import { SaveChatsDialog } from "@/components/SaveChatsDialog";

import { api, ApiError, type Chat, type Config, type Dataset, type User } from "./api";

type Workspace = {
  user: User;
  config: Config;
  datasets: Dataset[];
  chats: Chat[];
  hasMoreChats: boolean;
  search: string;
  provider: string | null;
  setSearch: (s: string) => void;
  setProvider: (p: string) => void;
  refreshDatasets: () => Promise<void>;
  refreshChats: () => Promise<void>;
  loadMoreChats: () => Promise<void>;
  newChat: (datasetId: string) => Promise<void>;
  logout: () => Promise<void>;
  /** Guests only: suggest creating an account. `force` ignores "already asked this session". */
  promptSave: (force?: boolean) => void;
};

const PROMPTED_KEY = "t2s-save-prompted";

const WorkspaceContext = createContext<Workspace | null>(null);

export function useWorkspace(): Workspace {
  const ws = useContext(WorkspaceContext);
  if (!ws) throw new Error("useWorkspace must be used inside <WorkspaceProvider>");
  return ws;
}

export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [config, setConfig] = useState<Config | null>(null);
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [chats, setChats] = useState<Chat[]>([]);
  const [hasMoreChats, setHasMoreChats] = useState(false);
  const [search, setSearch] = useState("");
  const [provider, setProvider] = useState<string | null>(null);
  const [saveOpen, setSaveOpen] = useState(false);

  const pageSize = config?.chats_page_size ?? 20;

  // An expired or revoked session anywhere -> back to the login page.
  const guard = useCallback(
    async <T,>(work: Promise<T>): Promise<T | undefined> => {
      try {
        return await work;
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) router.replace("/login");
        else throw e;
      }
    },
    [router],
  );

  const refreshDatasets = useCallback(async () => {
    const list = await guard(api.datasets());
    if (list) setDatasets(list);
  }, [guard]);

  const refreshChats = useCallback(async () => {
    // Keep as many chats as are already shown (so "Load more" pages aren't lost).
    const page = await guard(api.chats(0, Math.max(pageSize, chats.length), search));
    if (page) {
      setChats(page.items);
      setHasMoreChats(page.has_more);
    }
  }, [guard, pageSize, chats.length, search]);

  const loadMoreChats = useCallback(async () => {
    const page = await guard(api.chats(chats.length, pageSize, search));
    if (page) {
      setChats((prev) => [...prev, ...page.items.filter((c) => !prev.some((p) => p.id === c.id))]);
      setHasMoreChats(page.has_more);
    }
  }, [guard, chats.length, pageSize, search]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const me = await guard(api.me());
      if (!me || cancelled) return;
      const [cfg, list, page] = await Promise.all([api.config(), api.datasets(), api.chats(0, 20)]);
      if (cancelled) return;
      setUser(me);
      setConfig(cfg);
      setProvider(cfg.default_provider);
      setDatasets(list);
      setChats(page.items);
      setHasMoreChats(page.has_more);
    })();
    return () => {
      cancelled = true;
    };
  }, [guard]);

  // Search runs on the server (titles AND message text), debounced.
  useEffect(() => {
    if (!user) return;
    const t = setTimeout(async () => {
      const page = await guard(api.chats(0, pageSize, search));
      if (page) {
        setChats(page.items);
        setHasMoreChats(page.has_more);
      }
    }, 250);
    return () => clearTimeout(t);
  }, [search, user, guard, pageSize]);

  const newChat = useCallback(
    async (datasetId: string) => {
      const chat = await guard(api.createChat(datasetId));
      if (!chat) return;
      setChats((prev) => [chat, ...prev]);
      await refreshDatasets();
      router.push(`/chats/${chat.id}`);
    },
    [guard, refreshDatasets, router],
  );

  const logout = useCallback(async () => {
    if (user?.guest && !confirm("Leave guest mode? Your guest chats and datasets will be deleted.\n\nTip: create an account to keep them.")) return;
    await api.logout().catch(() => undefined);
    router.replace("/");
  }, [router, user?.guest]);

  const promptSave = useCallback((force = false) => {
    if (!user?.guest) return;
    if (!force && sessionStorage.getItem(PROMPTED_KEY)) return;
    sessionStorage.setItem(PROMPTED_KEY, "1");
    setSaveOpen(true);
  }, [user?.guest]);

  if (!user || !config) {
    return (
      <div className="flex h-dvh items-center justify-center text-sm text-zinc-500">
        <span className="animate-pulse">Loading your workspace…</span>
      </div>
    );
  }

  return (
    <WorkspaceContext.Provider
      value={{
        user, config, datasets, chats, hasMoreChats, search, provider, setSearch,
        setProvider, refreshDatasets, refreshChats, loadMoreChats, newChat, logout, promptSave,
      }}
    >
      {children}
      <SaveChatsDialog open={saveOpen} chats={chats.length} onClose={() => setSaveOpen(false)} />
    </WorkspaceContext.Provider>
  );
}
