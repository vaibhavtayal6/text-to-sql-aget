/**
 * Public landing page. A server component: it only checks whether a session cookie
 * exists, to show "Open the app" instead of "Log in / Sign up". No account is needed
 * to try the product: "Get started" opens the app in guest mode.
 */

import {
  BadgeCheck, Cpu, FileSpreadsheet, Lock, MessageSquareText, Route, ShieldCheck, Upload, Wrench, type LucideIcon,
} from "lucide-react";
import { cookies } from "next/headers";
import Link from "next/link";

import { GetStarted } from "@/components/landing/GetStarted";
import { Showcase } from "@/components/landing/Showcase";
import { QuerentMark } from "@/components/QuerentMark";

const FEATURES: { icon: LucideIcon; title: string; text: string }[] = [
  { icon: Route, title: "A loop you can watch", text: "Every step streams live: which tables it found, the SQL it ran, what came back, and when it stopped." },
  { icon: Wrench, title: "Fixes its own mistakes", text: "A failed query comes back as an error written for the model, so it corrects the SQL and tries again." },
  { icon: Lock, title: "Read-only sandbox", text: "One SELECT at a time, checked as a syntax tree, with a cost estimate, row cap and timeout before it runs." },
  { icon: ShieldCheck, title: "Stays on your data", text: "Off-topic questions, prompt injection and write requests are declined. Answers no query backs are never shown." },
  { icon: FileSpreadsheet, title: "Bring any dataset", text: "Upload Excel, CSV or Parquet, or paste a Kaggle or Hugging Face link. Messy money and dates are cleaned on load." },
  { icon: Cpu, title: "Cloud or fully local", text: "Runs on Gemini, or on a local model through Ollama so your data never leaves the machine." },
];

const STEPS: { icon: LucideIcon; title: string; text: string }[] = [
  { icon: Upload, title: "Add your data", text: "Start with the demo warehouse, upload files, or import from a link." },
  { icon: MessageSquareText, title: "Ask a question", text: "“Which channel brings the most overdue invoices?” No SQL needed." },
  { icon: BadgeCheck, title: "Check the work", text: "See the SQL, the rows and a chart behind every answer, and download them." },
];

/** Soft pixel confetti on the panel's edges: a fixed layout computed once, so server and browser agree. */
function pixelLayout(seed: number) {
  const colors = ["#93c5fd", "#c4b5fd", "#fca5a5", "#fcd34d", "#86efac", "#e4e4e7"];
  const rand = () => (seed = (seed * 9301 + 49297) % 233280) / 233280;
  return Array.from({ length: 42 }, () => ({
    size: 6 + Math.floor(rand() * 3) * 6,
    top: Math.floor(rand() * 100),
    inset: Math.floor(rand() * 6) * 12,
    color: colors[Math.floor(rand() * colors.length)],
    opacity: 0.25 + rand() * 0.45,
  }));
}
const PIXELS = { left: pixelLayout(7), right: pixelLayout(13) };

function Pixels({ side }: { side: "left" | "right" }) {
  return (
    <div aria-hidden className={`pointer-events-none absolute inset-y-0 ${side === "left" ? "left-0" : "right-0"} w-24 overflow-hidden`}>
      {PIXELS[side].map((p, i) => (
        <span key={i} className="absolute block"
          style={{ width: p.size, height: p.size, top: `${p.top}%`, [side]: p.inset, background: p.color, opacity: p.opacity }} />
      ))}
    </div>
  );
}

function Logo() {
  return (
    <span className="flex items-center gap-2 font-semibold tracking-tight text-zinc-900">
      <span className="flex size-7 items-center justify-center rounded-lg bg-gradient-to-br from-blue-600 to-blue-400">
        <QuerentMark className="size-[18px] text-white" />
      </span>
      Querent
    </span>
  );
}

export default async function LandingPage() {
  const loggedIn = (await cookies()).has("t2s_session");

  return (
    <div className="min-h-dvh bg-white text-zinc-900 [color-scheme:light]">
      {/* --- nav ------------------------------------------------------------- */}
      <header className="sticky top-0 z-30 border-b border-zinc-100 bg-white/80 backdrop-blur">
        <nav className="mx-auto flex h-16 max-w-5xl items-center justify-between px-6">
          <Link href="/"><Logo /></Link>
          <div className="hidden items-center gap-8 text-sm text-zinc-600 md:flex">
            <a href="#features" className="hover:text-zinc-900">Features</a>
            <a href="#how" className="hover:text-zinc-900">How it works</a>
            <a href="#safety" className="hover:text-zinc-900">Safety</a>
          </div>
          <div className="flex items-center gap-2 text-sm">
            {loggedIn ? (
              <Link href="/app" className="rounded-full bg-blue-600 px-4 py-1.5 font-medium text-white hover:bg-blue-500">Open app</Link>
            ) : (
              <>
                <Link href="/login" className="rounded-full px-4 py-1.5 font-medium text-zinc-800 ring-1 ring-zinc-200 hover:bg-zinc-50">Log in</Link>
                <Link href="/login?mode=register" className="rounded-full bg-blue-600 px-4 py-1.5 font-medium text-white hover:bg-blue-500">Sign up</Link>
              </>
            )}
          </div>
        </nav>
      </header>

      {/* --- hero ------------------------------------------------------------ */}
      <section className="mx-auto max-w-5xl px-6 pb-10 pt-16 sm:pt-20">
        <h1 className="text-4xl font-semibold tracking-tight sm:text-5xl">The AI analyst for your data</h1>
        <p className="mt-2 text-2xl text-zinc-400 sm:text-[2rem] sm:leading-tight">Ask in plain English. Watch it write, run and fix the SQL.</p>
        <GetStarted loggedIn={loggedIn} className="mt-8" />
        {!loggedIn && <p className="mt-3 text-sm text-zinc-500">No account needed. Sign up later to save your chats.</p>}
      </section>

      {/* --- product preview ------------------------------------------------- */}
      <section className="mx-auto max-w-5xl px-6">
        <div className="relative overflow-hidden rounded-3xl border border-zinc-200 bg-zinc-50/70 px-4 pb-10 pt-6 sm:px-10">
          <Pixels side="left" />
          <Pixels side="right" />
          <div className="relative"><Showcase /></div>
        </div>
      </section>

      {/* --- how it works ---------------------------------------------------- */}
      <section id="how" className="mx-auto max-w-5xl scroll-mt-20 px-6 pt-24">
        <h2 className="text-3xl font-semibold tracking-tight">How it works</h2>
        <p className="mt-2 text-lg text-zinc-500">From a spreadsheet to an answer you can check, in three steps.</p>
        <div className="mt-8 grid gap-4 sm:grid-cols-3">
          {STEPS.map(({ icon: Icon, title, text }, i) => (
            <div key={title} className="rounded-2xl border border-zinc-200 p-6">
              <div className="flex items-center gap-3">
                <span className="flex size-9 items-center justify-center rounded-xl bg-blue-50 text-blue-600"><Icon className="size-5" /></span>
                <span className="text-sm font-medium text-zinc-400">Step {i + 1}</span>
              </div>
              <h3 className="mt-4 font-semibold">{title}</h3>
              <p className="mt-1 text-sm leading-relaxed text-zinc-600">{text}</p>
            </div>
          ))}
        </div>
      </section>

      {/* --- features -------------------------------------------------------- */}
      <section id="features" className="mx-auto max-w-5xl scroll-mt-20 px-6 pt-24">
        <h2 className="text-3xl font-semibold tracking-tight">An agent, not a prompt</h2>
        <p className="mt-2 text-lg text-zinc-500">A hand-written reasoning loop with explicit stop rules and guardrails at every layer.</p>
        <div id="safety" className="mt-8 grid scroll-mt-24 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map(({ icon: Icon, title, text }) => (
            <div key={title} className="rounded-2xl border border-zinc-200 bg-zinc-50/60 p-6 transition-colors hover:border-zinc-300 hover:bg-white">
              <span className="flex size-9 items-center justify-center rounded-xl bg-blue-50 text-blue-600"><Icon className="size-5" strokeWidth={1.8} /></span>
              <h3 className="mt-4 font-semibold">{title}</h3>
              <p className="mt-1 text-sm leading-relaxed text-zinc-600">{text}</p>
            </div>
          ))}
        </div>
      </section>

      {/* --- call to action -------------------------------------------------- */}
      <section className="mx-auto max-w-5xl px-6 py-24">
        <div className="flex flex-col items-center rounded-3xl bg-gradient-to-br from-slate-800 to-slate-900 px-6 py-14 text-center ring-1 ring-slate-700/50">
          <svg viewBox="0 0 40 28" aria-hidden="true" className="h-8 w-14 text-white">
            <path d="M2 14H12L16.5 5.5L23.5 22.5L28 14H38" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <h2 className="mt-4 text-3xl font-semibold tracking-tight text-white">Ask your first question</h2>
          <p className="mt-2 max-w-md text-slate-300">The demo warehouse is ready: customers, invoices, transactions and product activity.</p>
          <GetStarted loggedIn={loggedIn} label="Try the demo" className="mt-7" />
        </div>
      </section>

      <footer className="border-t border-zinc-100">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-6 py-6 text-sm text-zinc-500">
          <Logo />
          <a href="https://github.com/vaibhavtayal6" target="_blank" rel="noreferrer"
            className="inline-flex items-center gap-1.5 hover:text-zinc-800">
            <svg viewBox="0 0 16 16" aria-hidden="true" className="size-4 fill-current">
              <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8z" />
            </svg>
            vaibhavtayal6
          </a>
        </div>
      </footer>
    </div>
  );
}
