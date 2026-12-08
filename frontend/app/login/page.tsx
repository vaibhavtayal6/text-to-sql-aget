"use client";

/** Log in or create an account. The session lives in an httpOnly cookie set by the backend. */

import { Database, Loader2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button, Input } from "@/components/ui";
import { api } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (mode === "login") await api.login(email, password);
      else await api.register(email, password, name);
      router.replace("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
      setBusy(false);
    }
  };

  return (
    <main className="flex min-h-dvh items-center justify-center bg-[radial-gradient(ellipse_at_top,#1e293b_0%,#18181b_55%)] px-4">
      <div className="w-full max-w-sm">
        <div className="mb-8 text-center">
          <div className="mx-auto mb-4 flex size-12 items-center justify-center rounded-2xl bg-gradient-to-br from-blue-600 to-blue-400 shadow-lg shadow-blue-900/40">
            <Database className="size-6 text-white" />
          </div>
          <h1 className="text-2xl font-semibold">SQL Analyst Agent</h1>
          <p className="mt-1 text-sm text-zinc-400">Ask your data in plain English. Watch the agent work.</p>
        </div>

        <form onSubmit={submit} className="space-y-3 rounded-2xl border border-line bg-panel/80 p-6 shadow-2xl backdrop-blur">
          <div className="mb-2 grid grid-cols-2 rounded-lg bg-zinc-900 p-1 text-sm">
            {(["login", "register"] as const).map((m) => (
              <button key={m} type="button" onClick={() => { setMode(m); setError(""); }}
                className={`rounded-md py-1.5 ${mode === m ? "bg-panel-2 text-zinc-100 shadow" : "text-zinc-400"}`}>
                {m === "login" ? "Log in" : "Create account"}
              </button>
            ))}
          </div>
          {mode === "register" && (
            <label className="block text-sm">
              <span className="mb-1 block text-zinc-400">Name</span>
              <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Ada Lovelace" autoComplete="name" maxLength={60} />
            </label>
          )}
          <label className="block text-sm">
            <span className="mb-1 block text-zinc-400">Email</span>
            <Input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" autoComplete="email" />
          </label>
          <label className="block text-sm">
            <span className="mb-1 block text-zinc-400">Password</span>
            <Input type="password" required minLength={mode === "register" ? 8 : undefined} value={password}
              onChange={(e) => setPassword(e.target.value)} placeholder={mode === "register" ? "At least 8 characters" : ""}
              autoComplete={mode === "login" ? "current-password" : "new-password"} />
          </label>
          {error && <p role="alert" className="rounded-lg border border-red-900/60 bg-red-950/40 px-3 py-2 text-sm text-red-300">{error}</p>}
          <Button variant="primary" type="submit" className="w-full" disabled={busy}>
            {busy && <Loader2 className="size-4 animate-spin" />}
            {mode === "login" ? "Log in" : "Create account"}
          </Button>
        </form>
        <p className="mt-4 text-center text-xs text-zinc-500">Your chats and datasets are private to your account.</p>
      </div>
    </main>
  );
}
