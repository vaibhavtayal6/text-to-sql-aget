"use client";

/**
 * "Get started": straight into the app, no sign-up wall. With no session yet, the
 * backend creates a guest session first; the user can save their chats later.
 */

import { ArrowRight, Loader2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { cx } from "@/components/ui";
import { api } from "@/lib/api";

export function GetStarted({ loggedIn, label = "Get started", className }: { loggedIn: boolean; label?: string; className?: string }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const start = async () => {
    setBusy(true);
    setError("");
    try {
      if (!loggedIn) await api.guest();
      router.push("/app");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong.");
      setBusy(false);
    }
  };

  return (
    <div className={className}>
      <button onClick={start} disabled={busy}
        className={cx("inline-flex items-center justify-center gap-2 rounded-full bg-blue-600 px-8 py-3 text-[15px] font-medium text-white",
          "shadow-lg shadow-blue-600/25 transition hover:bg-blue-500 disabled:opacity-70")}>
        {busy ? <Loader2 className="size-4 animate-spin" /> : null}
        {loggedIn ? "Open the app" : label}
        {!busy && <ArrowRight className="size-4" />}
      </button>
      {error && <p className="mt-2 text-sm text-red-600">{error}</p>}
    </div>
  );
}
