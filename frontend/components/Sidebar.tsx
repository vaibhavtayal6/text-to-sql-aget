"use client";

/**
 * Left sidebar: user workspace, search, navigation, the knowledge base (datasets),
 * and the user's recent chats (newest 20, then "Load more").
 * It collapses to a narrow icon rail; the choice is remembered in localStorage.
 */

import {
  BookmarkCheck, Folder, Home, Library, LogOut, MessageSquare, MoreHorizontal, PanelLeftClose, PanelLeftOpen, Pencil, Plus, Search, ShieldCheck, Trash2,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, useSyncExternalStore } from "react";

import { api, type Chat } from "@/lib/api";
import { useWorkspace } from "@/lib/workspace";

import { Button, cx, Dialog, Input, KIND } from "./ui";

function NavLink({ href, icon: Icon, children, active }: { href: string; icon: typeof Home; children: React.ReactNode; active: boolean }) {
  return (
    <Link href={href} className={cx("flex items-center gap-3 rounded-lg px-3 py-2 text-[15px]",
      active ? "bg-white/[0.06] text-zinc-100" : "text-zinc-300 hover:bg-white/[0.04]")}>
      <Icon className="size-[18px] text-zinc-400" />
      {children}
    </Link>
  );
}

const Section = ({ children, action }: { children: string; action?: React.ReactNode }) => (
  <div className="mb-1 mt-5 flex items-center justify-between px-3 text-[11px] font-medium uppercase tracking-[0.08em] text-zinc-500">
    {children}
    {action}
  </div>
);

function ChatRow({ chat, active }: { chat: Chat; active: boolean }) {
  const { refreshChats, refreshDatasets } = useWorkspace();
  const router = useRouter();
  const [menu, setMenu] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [title, setTitle] = useState(chat.title);

  const remove = async () => {
    setMenu(false);
    if (!confirm(`Delete the chat "${chat.title}"? Its dataset stays in the knowledge base.`)) return;
    await api.deleteChat(chat.id);
    await Promise.all([refreshChats(), refreshDatasets()]);
    if (active) router.push(`/datasets/${chat.dataset_id}`);
  };

  return (
    <div className="group relative">
      <Link
        href={`/chats/${chat.id}`}
        className={cx("block rounded-lg px-3 py-1.5 pr-8", active ? "bg-white/[0.07]" : "hover:bg-white/[0.04]")}
      >
        <div className={cx("truncate text-sm", active ? "text-zinc-100" : "text-zinc-300")}>{chat.title}</div>
        <div className="truncate text-[11px] text-zinc-500">{chat.dataset_label}</div>
      </Link>
      <button
        onClick={() => setMenu((m) => !m)}
        aria-label="Chat options"
        className={cx("absolute right-1.5 top-2 rounded p-1 text-zinc-400 hover:bg-white/10",
          menu ? "block" : "hidden group-hover:block")}
      >
        <MoreHorizontal className="size-4" />
      </button>
      {menu && (
        <div className="absolute right-1 top-9 z-20 w-36 rounded-lg border border-line bg-panel-2 p-1 shadow-xl" onMouseLeave={() => setMenu(false)}>
          <button onClick={() => { setMenu(false); setRenaming(true); }} className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-white/5">
            <Pencil className="size-3.5" /> Rename
          </button>
          <button onClick={remove} className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-sm text-red-300 hover:bg-white/5">
            <Trash2 className="size-3.5" /> Delete
          </button>
        </div>
      )}
      <Dialog open={renaming} title="Rename chat" onClose={() => setRenaming(false)}>
        <form
          className="space-y-3"
          onSubmit={async (e) => {
            e.preventDefault();
            await api.renameChat(chat.id, title);
            setRenaming(false);
            await refreshChats();
          }}
        >
          <Input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={80} autoFocus />
          <div className="flex justify-end"><Button variant="primary" type="submit">Save</Button></div>
        </form>
      </Dialog>
    </div>
  );
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/* The collapsed flag lives in localStorage; useSyncExternalStore reads it safely
   (false on the server, the saved value in the browser) and re-renders on change. */
const COLLAPSED_KEY = "t2s_sidebar_collapsed";
const collapsedListeners = new Set<() => void>();
const collapsedStore = {
  subscribe: (fn: () => void) => { collapsedListeners.add(fn); return () => { collapsedListeners.delete(fn); }; },
  get: () => localStorage.getItem(COLLAPSED_KEY) === "1",
  getServer: () => false,
  set: (value: boolean) => { localStorage.setItem(COLLAPSED_KEY, value ? "1" : "0"); collapsedListeners.forEach((fn) => fn()); },
};

/** One square icon button in the collapsed rail, with the label as a tooltip. */
function RailLink({ href, icon: Icon, label, active }: { href: string; icon: typeof Home; label: string; active?: boolean }) {
  return (
    <Link href={href} title={label} aria-label={label}
      className={cx("flex size-10 items-center justify-center rounded-lg",
        active ? "bg-white/[0.07] text-zinc-100" : "text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-200")}>
      <Icon className="size-[18px]" />
    </Link>
  );
}

/** The narrow version of the sidebar: just enough to navigate and to expand it again. */
function CollapsedRail({ initials, onExpand }: { initials: string; onExpand: () => void }) {
  const pathname = usePathname();
  const { user, logout, promptSave } = useWorkspace();
  return (
    <aside className="flex h-dvh w-16 flex-none flex-col items-center gap-1 border-r border-line bg-side py-4">
      <div className="mb-2 flex size-9 items-center justify-center rounded-lg border border-zinc-700 bg-zinc-800 text-sm font-semibold" title={user.guest ? "Guest workspace" : user.name}>{initials}</div>
      <button onClick={onExpand} title="Expand sidebar" aria-label="Expand sidebar"
        className="flex size-10 items-center justify-center rounded-lg text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-200">
        <PanelLeftOpen className="size-[18px]" />
      </button>
      <RailLink href="/app" icon={Home} label="Add dataset" active={pathname === "/app"} />
      <RailLink href="/kb" icon={Library} label="Knowledge base" active={pathname === "/kb"} />
      <div className="flex-1" />
      {user.guest && (
        <button onClick={() => promptSave(true)} title="Save my chats" aria-label="Save my chats"
          className="flex size-10 items-center justify-center rounded-lg text-blue-300 hover:bg-blue-950/40">
          <BookmarkCheck className="size-[18px]" />
        </button>
      )}
      <button onClick={logout} title={user.guest ? "Exit guest mode" : "Log out"} aria-label={user.guest ? "Exit guest mode" : "Log out"}
        className="flex size-10 items-center justify-center rounded-lg text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-200">
        <LogOut className="size-[18px]" />
      </button>
    </aside>
  );
}

export function Sidebar() {
  const pathname = usePathname();
  const { user, config, datasets, chats, hasMoreChats, loadMoreChats, search, setSearch, provider, setProvider, logout, promptSave } = useWorkspace();
  const [loadingMore, setLoadingMore] = useState(false);
  const shownDatasets = datasets.filter((d) => d.label.toLowerCase().includes(search.toLowerCase()));
  const totalChats = datasets.reduce((n, d) => n + d.chats, 0);
  const initials = user.name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();

  const collapsed = useSyncExternalStore(collapsedStore.subscribe, collapsedStore.get, collapsedStore.getServer);
  const toggle = collapsedStore.set;

  if (collapsed) return <CollapsedRail initials={initials} onExpand={() => toggle(false)} />;

  return (
    <aside className="flex h-dvh w-72 flex-none flex-col border-r border-line bg-side">
      <div className="flex items-center gap-3 px-5 pb-3 pt-5">
        <div className="flex size-9 items-center justify-center rounded-lg border border-zinc-700 bg-zinc-800 text-sm font-semibold">{initials}</div>
        <div className="min-w-0 flex-1">
          <div className="truncate font-semibold leading-tight">{user.guest ? "Guest workspace" : `${user.name}'s workspace`}</div>
          <div className="text-xs text-zinc-500">{plural(datasets.length, "dataset")} · {plural(totalChats, "chat")}</div>
        </div>
        <button onClick={() => toggle(true)} title="Collapse sidebar" aria-label="Collapse sidebar"
          className="rounded-md p-1.5 text-zinc-500 hover:bg-white/5 hover:text-zinc-200">
          <PanelLeftClose className="size-[18px]" />
        </button>
      </div>

      <div className="px-4">
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-2.5 size-4 text-zinc-500" />
          <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search datasets and chats" className="pl-9" />
        </div>
      </div>

      <nav className="min-h-0 flex-1 overflow-y-auto px-2 pb-3 pt-3">
        <NavLink href="/app" icon={Home} active={pathname === "/app"}>Add dataset</NavLink>
        <NavLink href="/kb" icon={Library} active={pathname === "/kb"}>Knowledge base</NavLink>

        <Section action={<Link href="/app" aria-label="Add dataset" className="rounded p-0.5 hover:bg-white/10"><Plus className="size-3.5" /></Link>}>
          Datasets
        </Section>
        {shownDatasets.length === 0 && <p className="px-3 text-xs text-zinc-500">{search ? "No dataset matches." : "No datasets yet."}</p>}
        {shownDatasets.map((d) => {
          const active = pathname === `/datasets/${d.id}`;
          return (
            <Link key={d.id} href={`/datasets/${d.id}`}
              className={cx("flex items-center gap-2.5 rounded-lg px-3 py-1.5 text-sm", active ? "bg-white/[0.07] text-zinc-100" : "text-zinc-300 hover:bg-white/[0.04]")}>
              <Folder className={cx("size-4 flex-none fill-current/30", KIND[d.kind].text)} />
              <span className="min-w-0 flex-1 truncate">{d.label}</span>
              <span className="text-xs tabular-nums text-zinc-500">{d.chats}</span>
            </Link>
          );
        })}

        <Section>Recent chats</Section>
        {chats.length === 0 && (
          <p className="flex items-center gap-2 px-3 text-xs text-zinc-500"><MessageSquare className="size-3.5" />{search ? "No chat matches." : "No chats yet."}</p>
        )}
        {chats.map((c) => <ChatRow key={c.id} chat={c} active={pathname === `/chats/${c.id}`} />)}
        {hasMoreChats && (
          <Button variant="ghost" className="mt-1 w-full text-xs text-zinc-400" loading={loadingMore}
            onClick={async () => { setLoadingMore(true); await loadMoreChats(); setLoadingMore(false); }}>
            Load more
          </Button>
        )}
      </nav>

      {user.guest && (
        <div className="mx-3 mb-3 rounded-xl border border-blue-900/60 bg-blue-950/30 p-3">
          <div className="flex items-center gap-2 text-sm font-medium text-blue-200"><BookmarkCheck className="size-4" /> Guest mode</div>
          <p className="mt-1 text-xs leading-snug text-zinc-400">Chats are temporary. Create an account to keep them.</p>
          <Button variant="primary" className="mt-2 w-full py-1.5 text-xs" onClick={() => promptSave(true)}>Save my chats</Button>
        </div>
      )}

      <div className="space-y-3 border-t border-line px-4 py-3">
        <div className="flex items-center gap-2 text-xs text-zinc-400">
          <span>Model</span>
          <select value={provider ?? ""} onChange={(e) => setProvider(e.target.value)}
            className="min-w-0 flex-1 rounded-md border border-line bg-panel px-2 py-1 text-xs text-zinc-200">
            {config.providers.length === 0 && <option value="">none configured</option>}
            {config.providers.map((p) => (
              <option key={p} value={p}>{p === "gemini" ? `Gemini · ${config.gemini_model}` : `Local · ${config.ollama_model}`}</option>
            ))}
          </select>
        </div>
        <p className="flex items-start gap-1.5 text-[11px] leading-snug text-zinc-500">
          <ShieldCheck className="mt-px size-3.5 flex-none" />
          Read-only · on-topic only · ≤{config.limits.max_rows} rows · ≤{config.limits.query_timeout_s}s/query · ≤{config.limits.max_steps} steps
        </p>
        <div className="flex items-center gap-2">
          <div className="min-w-0 flex-1 truncate text-xs text-zinc-400" title={user.email}>{user.guest ? "Not signed in" : user.email}</div>
          <button onClick={logout} className="flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-zinc-400 hover:bg-white/5 hover:text-zinc-200">
            <LogOut className="size-3.5" /> {user.guest ? "Exit guest mode" : "Log out"}
          </button>
        </div>
      </div>
    </aside>
  );
}
