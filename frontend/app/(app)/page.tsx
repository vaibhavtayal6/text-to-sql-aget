"use client";

/** Add a dataset to the knowledge base: the demo, an upload, or a Kaggle / Hugging Face link. */

import { Link2, Play, Rocket, Upload } from "lucide-react";
import { useState } from "react";

import { Button, cx, Input } from "@/components/ui";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/workspace";

type Source = "demo" | "upload" | "url";
const EXAMPLES = ["https://huggingface.co/datasets/scikit-learn/iris", "https://www.kaggle.com/datasets/uciml/iris"];

export default function HomePage() {
  const { config, newChat, refreshDatasets } = useWorkspace();
  const [source, setSource] = useState<Source>("demo");
  const [files, setFiles] = useState<File[]>([]);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const run = async (work: () => Promise<{ id: string }>) => {
    setBusy(true);
    setError("");
    try {
      const ds = await work();
      await refreshDatasets();
      await newChat(ds.id);   // straight into a chat on the new dataset
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong.");
      setBusy(false);
    }
  };

  const tabs: { id: Source; label: string; icon: typeof Rocket }[] = [
    { id: "demo", label: "Demo dataset", icon: Rocket },
    { id: "upload", label: "Upload files", icon: Upload },
    { id: "url", label: "From URL", icon: Link2 },
  ];

  return (
    <div className="mx-auto max-w-5xl px-8 py-14">
      <h1 className="text-4xl font-semibold tracking-tight">Ask your data anything.</h1>
      <p className="mt-3 max-w-2xl text-lg text-zinc-400">
        Add a dataset to your knowledge base, then ask in plain English. Watch the agent find the tables, write SQL,
        fix its own mistakes and answer: read-only, and only from that dataset.
      </p>

      <div className="mt-10 flex gap-1 border-b border-line">
        {tabs.map(({ id, label, icon: Icon }) => (
          <button key={id} onClick={() => { setSource(id); setError(""); }}
            className={cx("-mb-px flex items-center gap-2 border-b-2 px-4 py-2.5 text-sm",
              source === id ? "border-accent text-blue-400" : "border-transparent text-zinc-400 hover:text-zinc-200")}>
            <Icon className="size-4" /> {label}
          </button>
        ))}
      </div>

      <div className="mt-6 max-w-2xl space-y-4">
        {source === "demo" && (
          <>
            <p className="text-zinc-300">5 tables of synthetic SaaS and banking data: customers, product activity, accounts, transactions and invoices.</p>
            <Button variant="primary" icon={Play} loading={busy} onClick={() => run(api.addDemo)}>Start with the demo</Button>
          </>
        )}
        {source === "upload" && (
          <>
            <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-line bg-panel/50 px-6 py-10 text-center hover:border-zinc-600">
              <Upload className="size-7 text-zinc-500" />
              <span className="text-sm text-zinc-300">{files.length ? files.map((f) => f.name).join(", ") : "Choose Excel, CSV or Parquet files"}</span>
              <span className="text-xs text-zinc-500">Each file (and each Excel sheet) becomes a table · up to {config.limits.max_upload_mb} MB</span>
              <input type="file" multiple accept=".csv,.xlsx,.xls,.parquet" className="hidden"
                onChange={(e) => setFiles(Array.from(e.target.files ?? []))} />
            </label>
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Dataset name (optional), e.g. Q3 ledger" maxLength={80} />
            <Button variant="primary" icon={Upload} loading={busy} disabled={!files.length} onClick={() => run(() => api.upload(files, name))}>
              Add to knowledge base
            </Button>
          </>
        )}
        {source === "url" && (
          <>
            <Input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://huggingface.co/datasets/owner/name" />
            <p className="text-xs text-zinc-500">
              Hugging Face or Kaggle dataset pages, or a direct .csv/.xlsx/.parquet link. Try:{" "}
              {EXAMPLES.map((u) => (
                <button key={u} onClick={() => setUrl(u)} className="mr-2 font-mono text-blue-400 hover:underline">{u.replace("https://", "")}</button>
              ))}
            </p>
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Dataset name (optional)" maxLength={80} />
            <Button variant="primary" icon={Link2} loading={busy} disabled={!url.trim()} onClick={() => run(() => api.importUrl(url, name))}>
              Download and add
            </Button>
          </>
        )}
        {error && <p role="alert" className="rounded-lg border border-red-900/60 bg-red-950/40 px-3 py-2 text-sm text-red-300">{error}</p>}
      </div>
    </div>
  );
}
