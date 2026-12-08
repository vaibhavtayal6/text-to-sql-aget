"use client";

/** The big product preview on the landing page: three tabs, each a real agent run. */

import { Ban, MessageSquareText, Wrench, type LucideIcon } from "lucide-react";
import { useState } from "react";

import { AnswerCard } from "@/components/AnswerCard";
import { cx } from "@/components/ui";
import type { Result } from "@/lib/api";

import { ASK, FIX, GUARD } from "./samples";

const TABS: { id: string; label: string; icon: LucideIcon; run: Result }[] = [
  { id: "ask", label: "Ask in plain English", icon: MessageSquareText, run: ASK },
  { id: "fix", label: "Self-correction", icon: Wrench, run: FIX },
  { id: "guard", label: "Guardrails", icon: Ban, run: GUARD },
];

export function Showcase() {
  const [tab, setTab] = useState(TABS[0].id);
  const run = TABS.find((t) => t.id === tab)!.run;

  return (
    <div>
      <div className="flex flex-wrap justify-center gap-1">
        {TABS.map(({ id, label, icon: Icon }) => (
          <button key={id} onClick={() => setTab(id)}
            className={cx("flex items-center gap-1.5 rounded-full px-4 py-1.5 text-sm transition",
              tab === id ? "bg-white font-medium text-zinc-900 shadow-sm ring-1 ring-zinc-200" : "text-zinc-500 hover:text-zinc-800")}>
            <Icon className={cx("size-4", tab === id ? "text-blue-600" : "text-zinc-400")} /> {label}
          </button>
        ))}
      </div>

      {/* An app window: the same dark UI the product uses */}
      <div className="mx-auto mt-6 max-w-3xl overflow-hidden rounded-2xl bg-bg text-left shadow-2xl shadow-zinc-900/25 ring-1 ring-zinc-900/10">
        <div className="flex items-center gap-1.5 border-b border-line bg-side px-4 py-2.5">
          <span className="size-2.5 rounded-full bg-zinc-700" />
          <span className="size-2.5 rounded-full bg-zinc-700" />
          <span className="size-2.5 rounded-full bg-zinc-700" />
          <span className="ml-3 truncate text-xs text-zinc-500">Demo: SaaS + finance › {run.question}</span>
        </div>
        <div key={tab} className="h-[560px] overflow-y-auto p-5 sm:p-6">
          <div className="mb-4 rounded-xl bg-panel px-4 py-2.5 text-[15px] text-zinc-100">{run.question}</div>
          <AnswerCard r={run} />
        </div>
      </div>
    </div>
  );
}
