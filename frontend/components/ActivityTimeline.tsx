"use client";

/**
 * The agent loop, drawn as it runs:
 *
 *   Retrieve  ● Retriever found [customers] [user_activity]
 *   Act       ● Agent wrote SQL, the Sandbox ran it on [...] → 0 rows
 *             ● Error: no such column ...            (red dot)
 *             ╰● Agent fixed the query → 12 rows      (branch = self-correction)
 *   Answer    ● Answer written from the query result  (or: Guardrail declined)
 *
 * The same component draws the live stream (steps arrive one by one over SSE)
 * and stored answers from chat history.
 */

import type { Step } from "@/lib/api";

import { cx } from "./ui";

export type TimelineState = "working" | "done" | "stopped" | "declined";

const ROLE_COLOR: Record<string, string> = {
  Retriever: "#38bdf8", Agent: "#818cf8", Error: "#f87171", Answer: "#34d399", Guardrail: "#f59e0b",
};

function Chips({ names }: { names?: string[] }) {
  return (
    <>
      {(names ?? []).slice(0, 4).map((n) => (
        <span key={n} className="mx-0.5 inline-flex rounded-md border border-zinc-700 bg-zinc-800/80 px-1.5 py-px font-mono text-xs text-zinc-200">
          {n}
        </span>
      ))}
    </>
  );
}

function Row({ role, at, kind, first, children }: { role: string; at?: number; kind?: string; first?: boolean; children: React.ReactNode }) {
  return (
    <div className={cx("tl-row text-sm text-zinc-300", kind, first && "tl-first")}>
      <span className="tl-dot" />
      <span className="tl-px" style={{ "--c": ROLE_COLOR[role] ?? "#9ca3af" } as React.CSSProperties} />
      <span className="min-w-0 flex-1">
        <b className="font-semibold text-zinc-100">{role}</b> {children}
      </span>
      {at !== undefined && <span className="ml-auto pl-3 text-xs tabular-nums text-zinc-500">+{at.toFixed(1)}s</span>}
    </div>
  );
}

const Phase = ({ children }: { children: string }) => <div className="tl-phase mb-0.5 ml-[52px] mt-2 text-xs text-zinc-500">{children}</div>;

export function ActivityTimeline({ question, tables, steps, state, stopReason }: {
  question: string; tables: string[] | null; steps: Step[]; state: TimelineState; stopReason?: string;
}) {
  const act = steps.filter((s) => s.tool && !["decline", "retrieve_schema"].includes(s.tool));
  const final = [...steps].reverse().find((s) => s.tool === null || s.tool === "decline");
  const layout = branchLayout(act);

  const label = { working: "Working", done: "Done", stopped: "Stopped", declined: "Declined" }[state];
  const labelColor = { working: "text-blue-400", done: "text-emerald-400", stopped: "text-red-400", declined: "text-amber-400" }[state];

  return (
    <div className="rounded-xl border border-line bg-panel px-4 pb-3 pt-3">
      <div className="mb-1 flex items-baseline gap-2">
        <span className="font-semibold text-zinc-100">Activity</span>
        <span className="min-w-0 flex-1 truncate text-sm text-zinc-500">{question}</span>
        <span className={cx("text-xs", labelColor)}>{label}</span>
      </div>

      <Phase>Retrieve</Phase>
      {tables === null ? (
        <div className="tl-row tl-first tl-pending text-sm italic text-zinc-500"><span className="tl-dot" />searching the schema…</div>
      ) : (
        <Row role="Retriever" at={0} first>
          {tables.length ? <>found the relevant tables <Chips names={tables} /></> : "found no matching table, so the agent will look around"}
        </Row>
      )}

      {act.length > 0 && <Phase>Act</Phase>}
      {act.map((s, i) => {
        const { branch, fixed } = layout[i];
        if (!s.ok) {
          return (
            <Row key={i} role="Error" at={s.at} kind={cx("tl-fail", branch && "tl-branch")}>
              <code className="rounded bg-zinc-800 px-1 text-xs">{s.tool}</code> failed:{" "}
              <span className="text-red-300">{s.message}</span>
            </Row>
          );
        }
        return (
          <Row key={i} role="Agent" at={s.at} kind={branch ? "tl-branch" : undefined}>
            {s.tool === "run_sql" ? (
              <>
                {fixed ? "fixed the query, and the Sandbox ran it on" : "wrote SQL, and the Sandbox ran it on"} <Chips names={s.tables} />{" "}
                → {s.row_count} row{s.row_count === 1 ? "" : "s"}
              </>
            ) : s.tool === "describe_table" ? (
              <>inspected <Chips names={s.tables} /></>
            ) : (
              "listed the tables in the dataset"
            )}
          </Row>
        );
      })}

      {state === "working" ? (
        tables !== null && <div className="tl-row tl-pending text-sm italic text-zinc-500"><span className="tl-dot" />thinking…</div>
      ) : (
        <>
          <Phase>Answer</Phase>
          {state === "declined" ? (
            <Row role="Guardrail" at={final?.at} kind="tl-warn">stopped the loop: the question is outside this dataset</Row>
          ) : state === "done" ? (
            <Row role="Answer" at={final?.at} kind="tl-ok">written from the query result, so the loop stops</Row>
          ) : (
            <Row role="Error" at={final?.at} kind="tl-fail">
              loop stopped: <code className="rounded bg-zinc-800 px-1 text-xs">{stopReason ?? "stopped"}</code>
            </Row>
          )}
        </>
      )}
    </div>
  );
}

/**
 * After a failed tool call, the following steps are drawn on a side branch until a
 * query succeeds again: that branch IS the self-correction. Pure, so it can run in render.
 */
function branchLayout(steps: Step[]): { branch: boolean; fixed: boolean }[] {
  let retrying = false;
  return steps.map((s) => {
    const branch = retrying;
    if (!s.ok) {
      retrying = true;
      return { branch, fixed: false };
    }
    const fixed = retrying && s.tool === "run_sql";
    if (s.tool === "run_sql") retrying = false;
    return { branch, fixed };
  });
}

export function timelineState(stop: string): TimelineState {
  return stop === "answered" ? "done" : stop === "out_of_scope" ? "declined" : "stopped";
}
