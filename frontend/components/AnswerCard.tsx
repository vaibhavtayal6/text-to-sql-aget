"use client";

/** One assistant reply: activity timeline, answer, trust badges, and Result / Chart / SQL tabs. */

import { Ban, BarChart3, Code2, Database, Download, ShieldCheck, Timer, TriangleAlert, Repeat, Bot, Wrench, Table2, BadgeCheck } from "lucide-react";
import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import type { Result } from "@/lib/api";

import { ActivityTimeline, timelineState } from "./ActivityTimeline";
import { Badge, cx, DataTable, formatNumber, toCsv } from "./ui";

export function Markdown({ text }: { text: string }) {
  return (
    <div className="prose-answer text-[15px] text-zinc-200">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
    </div>
  );
}

function ResultChart({ r }: { r: Result }) {
  if (!r.chart || !r.result) return null;
  const { x, y, kind } = r.chart;
  const xi = r.result.columns.indexOf(x);
  const yi = r.result.columns.indexOf(y[0]);
  let data = r.result.rows.map((row) => ({ x: String(row[xi]), y: Number(row[yi]) }));
  if (kind === "line") data = [...data].sort((a, b) => a.x.localeCompare(b.x));  // ISO dates sort as text
  const axis = { stroke: "#71717a", fontSize: 12, tickLine: false };
  const tooltip = (
    <Tooltip
      contentStyle={{ background: "#1f1f23", border: "1px solid #2e2e34", borderRadius: 8, color: "#e4e4e7" }}
      formatter={(v) => [formatNumber(Number(v)), y[0]]}
    />
  );
  return (
    <div className="h-72 rounded-xl border border-line bg-panel p-3">
      <ResponsiveContainer width="100%" height="100%">
        {kind === "line" ? (
          <LineChart data={data}>
            <CartesianGrid stroke="#2e2e34" vertical={false} />
            <XAxis dataKey="x" {...axis} />
            <YAxis {...axis} width={70} tickFormatter={(v) => formatNumber(Number(v))} />
            {tooltip}
            <Line isAnimationActive={false} dataKey="y" stroke="#3b82f6" strokeWidth={2} dot={{ r: 3 }} />
          </LineChart>
        ) : (
          <BarChart data={data}>
            <CartesianGrid stroke="#2e2e34" vertical={false} />
            <XAxis dataKey="x" {...axis} />
            <YAxis {...axis} width={70} tickFormatter={(v) => formatNumber(Number(v))} />
            {tooltip}
            <Bar isAnimationActive={false} dataKey="y" fill="#3b82f6" radius={[4, 4, 0, 0]} />
          </BarChart>
        )}
      </ResponsiveContainer>
    </div>
  );
}

type Tab = "result" | "chart" | "sql";

export function AnswerCard({ r }: { r: Result }) {
  const [tab, setTab] = useState<Tab>("result");
  const declined = r.stop_reason === "out_of_scope";
  const answered = r.stop_reason === "answered";

  const download = () => {
    if (!r.result) return;
    const url = URL.createObjectURL(new Blob([toCsv(r.result.columns, r.result.rows)], { type: "text/csv" }));
    Object.assign(document.createElement("a"), { href: url, download: "result.csv" }).click();
    URL.revokeObjectURL(url);
  };

  const tabs: { id: Tab; label: string; icon: typeof Table2 }[] = [
    { id: "result", label: "Result", icon: Table2 },
    ...(r.chart ? [{ id: "chart" as Tab, label: "Chart", icon: BarChart3 }] : []),
    { id: "sql", label: "SQL", icon: Code2 },
  ];

  return (
    <div className="space-y-3">
      <ActivityTimeline question={r.question} tables={r.tables} steps={r.trace} state={timelineState(r.stop_reason)} stopReason={r.stop_reason} />

      {answered ? (
        <Markdown text={r.answer} />
      ) : (
        <div className={cx("flex gap-3 rounded-xl border px-4 py-3 text-sm",
          declined ? "border-blue-900/60 bg-blue-950/40 text-blue-200" : "border-amber-900/60 bg-amber-950/30 text-amber-200")}>
          {declined ? <Ban className="mt-0.5 size-4 flex-none" /> : <TriangleAlert className="mt-0.5 size-4 flex-none" />}
          <div className="whitespace-pre-line">{r.answer}</div>
        </div>
      )}

      <div className="flex flex-wrap gap-1.5">
        {declined ? (
          <>
            <Badge tone="blue" icon={Ban}>Outside this dataset</Badge>
            <Badge icon={ShieldCheck}>guardrail</Badge>
          </>
        ) : (
          <>
            {r.grounded ? <Badge tone="green" icon={BadgeCheck}>Grounded in SQL</Badge> : <Badge tone="amber" icon={TriangleAlert}>No query backs this</Badge>}
            {r.self_corrected > 0 && <Badge tone="violet" icon={Wrench}>Self-corrected {r.self_corrected}×</Badge>}
            <Badge icon={Repeat}>{r.steps} steps</Badge>
            <Badge icon={Timer}>{r.seconds}s</Badge>
            {r.result && <Badge icon={Database}>~{r.result.estimated_scan_rows.toLocaleString()} rows scanned</Badge>}
            {r.model && <Badge icon={Bot}>{r.model}</Badge>}
          </>
        )}
      </div>

      {r.result && r.sql && (
        <div>
          <div className="mb-2 flex items-center gap-1 border-b border-line">
            {tabs.map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                onClick={() => setTab(id)}
                className={cx("-mb-px flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm",
                  tab === id ? "border-accent text-blue-400" : "border-transparent text-zinc-400 hover:text-zinc-200")}
              >
                <Icon className="size-4" />
                {label}
              </button>
            ))}
            <button onClick={download} className="ml-auto flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-zinc-400 hover:bg-white/5 hover:text-zinc-200">
              <Download className="size-3.5" /> CSV
            </button>
          </div>
          {tab === "result" && (
            <>
              <DataTable columns={r.result.columns} rows={r.result.rows} />
              {r.result.truncated && <p className="mt-1 text-xs text-zinc-500">Showing the first {r.result.rows.length} rows (row limit).</p>}
            </>
          )}
          {tab === "chart" && <ResultChart r={r} />}
          {tab === "sql" && (
            <pre className="overflow-x-auto rounded-xl border border-line bg-panel p-4 font-mono text-[13px] leading-relaxed text-zinc-200">{r.sql.trim()}</pre>
          )}
        </div>
      )}
    </div>
  );
}
