"use client";

/**
 * A chat: questions answered ONLY from this chat's dataset. Each answer streams in live:
 * the activity timeline grows step by step (SSE), then the answer card appears.
 */

import { ArrowUp, Bot, FileText, Lightbulb, Lock, User } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { ActivityTimeline } from "@/components/ActivityTimeline";
import { AnswerCard } from "@/components/AnswerCard";
import { cx } from "@/components/ui";
import { api, ask, type Chat, type Message, type Step } from "@/lib/api";
import { useWorkspace } from "@/lib/workspace";

type Pending = { question: string; tables: string[] | null; steps: Step[] };

function Avatar({ role }: { role: "user" | "assistant" }) {
  const Icon = role === "user" ? User : Bot;
  return (
    <div className="flex size-8 flex-none items-center justify-center rounded-lg border border-line bg-panel-2">
      <Icon className="size-4 text-zinc-300" />
    </div>
  );
}

export default function ChatPage() {
  const { id } = useParams<{ id: string }>();
  // key={id}: switching chats mounts a fresh view, so no state leaks between chats.
  return <ChatView key={id} id={id} />;
}

function ChatView({ id }: { id: string }) {
  const { provider, datasets, refreshChats, refreshDatasets, promptSave } = useWorkspace();
  const [chat, setChat] = useState<Chat | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [pending, setPending] = useState<Pending | null>(null);
  const [input, setInput] = useState("");
  const [error, setError] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const label = datasets.find((d) => d.id === chat?.dataset_id)?.label ?? chat?.dataset_label;

  useEffect(() => {
    api.chat(id).then((c) => {
      setChat(c.chat);
      setMessages(c.messages);
      if (!c.messages.length) api.dataset(c.chat.dataset_id).then((d) => setSuggestions(d.suggestions)).catch(() => undefined);
    }).catch((e) => setError(e.message));
  }, [id]);

  useEffect(() => {
    end.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, pending?.steps.length, pending?.tables]);

  const send = async (question: string) => {
    question = question.trim();
    if (!question || pending) return;
    setInput("");
    setError("");
    setMessages((m) => [...m, { role: "user", content: question }]);
    setPending({ question, tables: null, steps: [] });
    await ask(id, question, provider, {
      onRetrieval: (s) => setPending((p) => p && { ...p, tables: s.tables ?? [] }),
      onStep: (s) => setPending((p) => p && { ...p, steps: [...p.steps, s] }),
      onResult: (r) => {
        setMessages((m) => [...m, { role: "assistant", result: r }]);
        setPending(null);
        setTimeout(() => promptSave(), 1500);   // guests: offer to save, once they have something worth keeping
      },
      onError: (msg) => {
        setError(msg);
        setPending(null);
      },
    });
    setPending(null);
    void Promise.all([refreshChats(), refreshDatasets()]);   // title + "updated" order changed
    if (messages.length === 0) setChat((c) => c && { ...c, title: question.slice(0, 60) });
  };

  if (error && !chat) return <div className="mx-auto max-w-4xl px-8 py-10 text-red-300">{error}</div>;
  if (!chat) return <div className="mx-auto max-w-4xl px-8 py-10 text-zinc-500">Loading…</div>;

  return (
    // ONE column for messages AND the question box, so they always line up.
    <div className="mx-auto flex min-h-full max-w-4xl flex-col px-8">
      <header className="pt-8">
        <div className="text-sm text-zinc-400">
          <Link href="/kb" className="hover:text-zinc-200">Knowledge Base</Link> <span className="mx-1.5">›</span>
          <Link href={`/datasets/${chat.dataset_id}`} className="hover:text-zinc-200">{label}</Link> <span className="mx-1.5">›</span>
          <span className="text-zinc-200">{chat.title}</span>
        </div>
        <div className="mt-2 flex items-center gap-3">
          <h1 className="min-w-0 flex-1 truncate text-2xl font-semibold">{chat.title}</h1>
          {messages.length > 0 && (
            <a href={api.reportUrl(id)} className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-panel px-3 py-1.5 text-sm hover:bg-panel-2">
              <FileText className="size-4" /> Report
            </a>
          )}
        </div>
        <p className="mt-1 flex items-center gap-1.5 text-xs text-zinc-500">
          <Lock className="size-3.5" />
          <span>Answers come only from <b className="font-medium text-zinc-300">{label}</b>. Other datasets and chats are not visible here.</span>
        </p>
      </header>

      <div className="flex-1 space-y-6 py-6">
        {messages.length === 0 && !pending && suggestions.length > 0 && (
          <div>
            <p className="mb-2 text-sm font-medium text-zinc-300">Try one of these:</p>
            <div className="grid gap-2 sm:grid-cols-2">
              {suggestions.map((q) => (
                <button key={q} onClick={() => send(q)}
                  className="flex items-center gap-2 rounded-xl border border-line bg-panel px-4 py-3 text-left text-sm text-zinc-300 hover:border-zinc-600 hover:text-zinc-100">
                  <Lightbulb className="size-4 flex-none text-amber-400" /> {q}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map((m, i) => (
          <div key={i} className="flex gap-3">
            <Avatar role={m.role} />
            <div className="min-w-0 flex-1">
              {m.role === "user"
                ? <div className="rounded-xl bg-panel px-4 py-2.5 text-[15px] text-zinc-100">{m.content}</div>
                : <AnswerCard r={m.result} />}
            </div>
          </div>
        ))}

        {pending && (
          <div className="flex gap-3">
            <Avatar role="assistant" />
            <div className="min-w-0 flex-1">
              <ActivityTimeline question={pending.question} tables={pending.tables} steps={pending.steps} state="working" />
            </div>
          </div>
        )}
        {error && <p role="alert" className="rounded-lg border border-red-900/60 bg-red-950/40 px-3 py-2 text-sm text-red-300">{error}</p>}
        <div ref={end} />
      </div>

      <form
        onSubmit={(e) => { e.preventDefault(); void send(input); }}
        className="sticky bottom-0 bg-gradient-to-t from-bg via-bg to-bg/0 pb-6 pt-3"
      >
        <div className="flex items-end gap-2 rounded-2xl border border-line bg-panel px-4 py-2.5 focus-within:border-zinc-600">
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(input); } }}
            placeholder={`Ask about ${label}`}
            rows={1}
            maxLength={1000}
            className="max-h-40 min-h-[28px] flex-1 resize-none bg-transparent py-1 text-[15px] text-zinc-100 outline-none placeholder:text-zinc-500"
          />
          <button type="submit" disabled={!input.trim() || !!pending} aria-label="Send"
            className={cx("flex size-8 items-center justify-center rounded-lg transition",
              input.trim() && !pending ? "bg-accent text-white hover:bg-blue-500" : "bg-zinc-800 text-zinc-500")}>
            <ArrowUp className="size-4" />
          </button>
        </div>
      </form>
    </div>
  );
}
