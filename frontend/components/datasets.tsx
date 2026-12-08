"use client";

/** Dataset card artwork and the rename dialog (used by the knowledge base and dataset pages). */

import { Database } from "lucide-react";
import { useState } from "react";

import { api, type Dataset } from "@/lib/api";
import { useWorkspace } from "@/lib/workspace";

import { Button, Dialog, Input, KIND } from "./ui";

export function DatasetArt({ d }: { d: Dataset }) {
  const kind = KIND[d.kind];
  const KindIcon = kind.icon;
  return (
    <div className="relative flex h-32 items-center justify-center rounded-xl shadow-[inset_0_1px_0_rgb(255_255_255/0.25)]"
      style={{ background: `linear-gradient(135deg, ${kind.from}, ${kind.to})` }}>
      <Database className="size-12 text-white/95" strokeWidth={1.6} />
      <KindIcon className="absolute left-3 top-3 size-4 text-white/80" />
      <span className="absolute bottom-2.5 right-2.5 rounded-full bg-black/35 px-2.5 py-0.5 text-[11px] text-white backdrop-blur">
        {kind.label} · {d.tables} table{d.tables === 1 ? "" : "s"}
      </span>
    </div>
  );
}

export function RenameDataset({ d, open, onClose }: { d: Dataset; open: boolean; onClose: () => void }) {
  const { refreshDatasets, refreshChats } = useWorkspace();
  const [name, setName] = useState(d.label);
  const [error, setError] = useState("");
  return (
    <Dialog open={open} title="Rename dataset" onClose={onClose}>
      <form className="space-y-3" onSubmit={async (e) => {
        e.preventDefault();
        try {
          await api.renameDataset(d.id, name);
          await Promise.all([refreshDatasets(), refreshChats()]);
          onClose();
        } catch (err) {
          setError(err instanceof Error ? err.message : "Could not rename.");
        }
      }}>
        <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={80} autoFocus />
        {error && <p className="text-sm text-red-300">{error}</p>}
        <div className="flex justify-end"><Button variant="primary" type="submit" disabled={!name.trim()}>Save</Button></div>
      </form>
    </Dialog>
  );
}

