"use client";

/** Small shared UI primitives (buttons, inputs, badges, dialog, table). */

import { CloudDownload, FileSpreadsheet, Loader2, Rocket, X, type LucideIcon } from "lucide-react";
import { useEffect, useRef, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode } from "react";

import type { DatasetKind } from "@/lib/api";

export function cx(...parts: (string | false | null | undefined)[]) {
  return parts.filter(Boolean).join(" ");
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "ghost" | "danger";
  icon?: LucideIcon;
  loading?: boolean;
};

export function Button({ variant = "secondary", icon: Icon, loading, className, children, disabled, ...rest }: ButtonProps) {
  return (
    <button
      {...rest}
      disabled={disabled || loading}
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium transition",
        "disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-accent",
        variant === "primary" && "bg-accent text-white hover:bg-blue-500",
        variant === "secondary" && "border border-line bg-panel text-zinc-200 hover:bg-panel-2",
        variant === "ghost" && "text-zinc-300 hover:bg-white/5",
        variant === "danger" && "border border-red-900/60 bg-red-950/40 text-red-300 hover:bg-red-950/70",
        className,
      )}
    >
      {loading ? <Loader2 className="size-4 animate-spin" /> : Icon && <Icon className="size-4" />}
      {children}
    </button>
  );
}

export function Input({ className, ...rest }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      {...rest}
      className={cx(
        "w-full rounded-lg border border-line bg-panel px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500",
        "outline-none focus:border-accent focus:ring-2 focus:ring-accent/25",
        className,
      )}
    />
  );
}

export function Badge({ tone = "gray", icon: Icon, children }: { tone?: "gray" | "green" | "violet" | "blue" | "amber"; icon?: LucideIcon; children: ReactNode }) {
  const tones = {
    gray: "bg-zinc-800/80 text-zinc-300",
    green: "bg-emerald-950/70 text-emerald-300",
    violet: "bg-violet-950/70 text-violet-300",
    blue: "bg-blue-950/70 text-blue-300",
    amber: "bg-amber-950/60 text-amber-300",
  };
  return (
    <span className={cx("inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs", tones[tone])}>
      {Icon && <Icon className="size-3.5" />}
      {children}
    </span>
  );
}

export function Dialog({ open, title, onClose, children }: { open: boolean; title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (open && !ref.current?.open) ref.current?.showModal();
    if (!open && ref.current?.open) ref.current.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      onClose={onClose}
      className="m-auto w-full max-w-md rounded-2xl border border-line bg-panel p-0 text-zinc-100 backdrop:bg-black/60"
    >
      <div className="flex items-center justify-between border-b border-line px-5 py-3">
        <h3 className="font-semibold">{title}</h3>
        <button onClick={onClose} className="rounded p-1 text-zinc-400 hover:bg-white/5" aria-label="Close">
          <X className="size-4" />
        </button>
      </div>
      <div className="p-5">{children}</div>
    </dialog>
  );
}

export const KIND: Record<DatasetKind, { icon: LucideIcon; label: string; from: string; to: string; text: string }> = {
  demo: { icon: Rocket, label: "Demo", from: "#2563eb", to: "#60a5fa", text: "text-blue-400" },
  upload: { icon: FileSpreadsheet, label: "Upload", from: "#6d28d9", to: "#a78bfa", text: "text-violet-400" },
  url: { icon: CloudDownload, label: "URL", from: "#b45309", to: "#fbbf24", text: "text-amber-400" },
};

export function DataTable({ columns, rows, max = 200 }: { columns: string[]; rows: unknown[][]; max?: number }) {
  return (
    <div className="max-h-96 overflow-auto rounded-xl border border-line">
      <table className="w-full text-left text-sm">
        <thead className="sticky top-0 bg-panel-2 text-xs text-zinc-400">
          <tr>{columns.map((c, i) => <th key={i} className="whitespace-nowrap px-3 py-2 font-medium">{c}</th>)}</tr>
        </thead>
        <tbody>
          {rows.slice(0, max).map((row, r) => (
            <tr key={r} className="border-t border-line/70 hover:bg-white/[0.02]">
              {row.map((v, c) => (
                <td key={c} className={cx("whitespace-nowrap px-3 py-1.5", typeof v === "number" && "text-right tabular-nums")}>
                  {v === null ? <span className="text-zinc-600">null</span> : typeof v === "number" ? formatNumber(v) : String(v)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function formatNumber(v: number): string {
  return Number.isInteger(v) ? v.toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 4 });
}

export function toCsv(columns: string[], rows: unknown[][]): string {
  const cell = (v: unknown) => {
    const s = v === null || v === undefined ? "" : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [columns, ...rows].map((r) => r.map(cell).join(",")).join("\n");
}
