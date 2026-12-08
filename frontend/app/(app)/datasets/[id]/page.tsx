"use client";

/** One dataset: its tables, its chats, preview rows; rename, delete, start a chat. */

import { Eye, MessageSquare, MessageSquarePlus, Pencil, Table2, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { RenameDataset } from "@/components/datasets";
import { Button, cx, DataTable, KIND } from "@/components/ui";
import { api, timeAgo, type Chat, type DatasetDetail } from "@/lib/api";
import { useWorkspace } from "@/lib/workspace";

export default function DatasetPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { datasets, newChat, refreshDatasets, refreshChats } = useWorkspace();
  const [detail, setDetail] = useState<DatasetDetail | null>(null);
  const [chats, setChats] = useState<Chat[]>([]);
  const [error, setError] = useState("");
  const [renaming, setRenaming] = useState(false);
  const [table, setTable] = useState<string | null>(null);
  const [preview, setPreview] = useState<{ columns: string[]; rows: unknown[][] } | null>(null);
  const label = datasets.find((d) => d.id === id)?.label;   // live: reflects a rename immediately

  useEffect(() => {
    api.dataset(id).then(setDetail).catch((e) => setError(e.message));
    api.chats(0, 100, "", id).then((p) => setChats(p.items)).catch(() => undefined);
  }, [id, label]);

  useEffect(() => {
    if (!table) return;
    api.preview(id, table).then(setPreview).catch(() => setPreview(null));
  }, [id, table]);

  if (error) return <div className="mx-auto max-w-5xl px-8 py-10 text-red-300">{error}</div>;
  if (!detail) return <div className="mx-auto max-w-5xl px-8 py-10 text-zinc-500">Loading…</div>;
  const KindIcon = KIND[detail.kind].icon;

  const remove = async () => {
    if (!confirm(`Delete "${detail.label}" and all ${detail.chats} of its chats? This can't be undone.`)) return;
    await api.deleteDataset(id);
    await Promise.all([refreshDatasets(), refreshChats()]);
    router.push("/kb");
  };

  return (
    <div className="mx-auto max-w-5xl px-8 py-10">
      <div className="text-sm text-zinc-400">
        <Link href="/kb" className="hover:text-zinc-200">Knowledge Base</Link> <span className="mx-1.5">›</span>
        <span className="text-zinc-200">{label ?? detail.label}</span>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <KindIcon className={cx("size-7", KIND[detail.kind].text)} />
        <h1 className="min-w-0 flex-1 truncate text-3xl font-semibold">{label ?? detail.label}</h1>
        <Button variant="primary" icon={MessageSquarePlus} onClick={() => newChat(id)}>New chat</Button>
        <Button icon={Pencil} onClick={() => setRenaming(true)}>Rename</Button>
        <Button variant="danger" icon={Trash2} onClick={remove}>Delete</Button>
      </div>
      <p className="mt-1 text-sm text-zinc-500">{detail.rows.toLocaleString()} rows in {detail.tables} table{detail.tables === 1 ? "" : "s"}</p>

      <h2 className="mb-3 mt-8 text-xl font-semibold">Tables</h2>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {detail.table_list.map((t) => (
          <button key={t.name} onClick={() => setTable(t.name)}
            className={cx("flex items-center gap-3 rounded-xl border bg-panel px-4 py-3 text-left hover:border-zinc-600",
              table === t.name ? "border-accent" : "border-line")}>
            <Table2 className="size-6 flex-none text-violet-400" />
            <div className="min-w-0">
              <div className="truncate font-mono text-sm font-semibold text-zinc-100">{t.name}</div>
              <div className="text-xs text-zinc-500">{t.rows.toLocaleString()} rows · {t.columns.length} columns</div>
            </div>
          </button>
        ))}
      </div>
      {table && (
        <div className="mt-4">
          <div className="mb-2 flex items-center gap-2 text-sm text-zinc-400"><Eye className="size-4" /> First 20 rows of <code className="text-zinc-200">{table}</code></div>
          {preview ? <DataTable columns={preview.columns} rows={preview.rows} /> : <p className="text-sm text-zinc-500">Loading…</p>}
        </div>
      )}

      <h2 className="mb-3 mt-8 text-xl font-semibold">Chats</h2>
      {chats.length === 0 ? (
        <p className="text-sm text-zinc-500">No chats on this dataset yet.</p>
      ) : (
        <div className="divide-y divide-line overflow-hidden rounded-xl border border-line">
          {chats.map((c) => (
            <Link key={c.id} href={`/chats/${c.id}`} className="flex items-center gap-3 px-4 py-3 hover:bg-white/[0.03]">
              <MessageSquare className="size-4 flex-none text-zinc-500" />
              <span className="min-w-0 flex-1 truncate">{c.title}</span>
              <span className="text-xs text-zinc-500">{timeAgo(c.updated_at)}</span>
            </Link>
          ))}
        </div>
      )}
      <RenameDataset key={label} d={{ ...detail, label: label ?? detail.label }} open={renaming} onClose={() => setRenaming(false)} />
    </div>
  );
}
