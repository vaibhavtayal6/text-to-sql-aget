"use client";

/** The knowledge base: one card per dataset. */

import { FolderOpen, MessageSquarePlus, Pencil, Plus } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { DatasetArt, RenameDataset } from "@/components/datasets";
import { Button } from "@/components/ui";
import type { Dataset } from "@/lib/api";
import { useWorkspace } from "@/lib/workspace";

function DatasetCard({ d }: { d: Dataset }) {
  const { newChat } = useWorkspace();
  const [renaming, setRenaming] = useState(false);
  return (
    <div className="rounded-2xl border border-line bg-panel p-3.5">
      <Link href={`/datasets/${d.id}`}><DatasetArt d={d} /></Link>
      <div className="mt-3 truncate text-center font-semibold" title={d.label}>{d.label}</div>
      <div className="text-center text-xs text-zinc-500">
        {d.missing ? "files missing" : `${d.rows.toLocaleString()} rows`} · {d.chats} chat{d.chats === 1 ? "" : "s"}
      </div>
      <div className="mt-3 grid grid-cols-[1fr_1fr_auto] gap-2">
        <Link href={`/datasets/${d.id}`} className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-line bg-panel-2 py-1.5 text-sm hover:bg-zinc-700/40">
          <FolderOpen className="size-4" /> Open
        </Link>
        <Button icon={MessageSquarePlus} onClick={() => newChat(d.id)} className="py-1.5">Ask</Button>
        <Button icon={Pencil} aria-label="Rename" title="Rename" onClick={() => setRenaming(true)} className="px-2.5 py-1.5" />
      </div>
      <RenameDataset d={d} open={renaming} onClose={() => setRenaming(false)} />
    </div>
  );
}

export default function KnowledgeBasePage() {
  const { datasets } = useWorkspace();
  return (
    <div className="mx-auto max-w-5xl px-8 py-10">
      <div className="text-sm text-zinc-400"><span className="text-zinc-200">Knowledge Base</span></div>
      <div className="mt-2 flex items-center justify-between">
        <h1 className="text-3xl font-semibold">Datasets</h1>
        <Link href="/app" className="inline-flex items-center gap-2 rounded-lg bg-accent px-3.5 py-2 text-sm font-medium text-white hover:bg-blue-500">
          <Plus className="size-4" /> Add dataset
        </Link>
      </div>
      {datasets.length === 0 ? (
        <p className="mt-10 text-zinc-400">Your knowledge base is empty. <Link href="/app" className="text-blue-400 hover:underline">Add a dataset</Link> to start.</p>
      ) : (
        <div className="mt-6 grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {datasets.map((d) => <DatasetCard key={d.id} d={d} />)}
        </div>
      )}
    </div>
  );
}
