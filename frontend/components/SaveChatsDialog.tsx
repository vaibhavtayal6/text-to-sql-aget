"use client";

/**
 * "Want to keep your chats?" shown to guests. Creating an account turns the guest
 * session INTO the account (same user id on the server), so nothing has to be copied
 * and nothing is lost; logging in to an existing account moves the chats across.
 */

import { BookmarkCheck, History, LogIn, ShieldCheck, UserPlus } from "lucide-react";
import Link from "next/link";

import { Dialog } from "./ui";

export function SaveChatsDialog({ open, chats, onClose }: { open: boolean; chats: number; onClose: () => void }) {
  return (
    <Dialog open={open} title="Save your chats?" onClose={onClose}>
      <div className="space-y-4">
        <div className="flex items-start gap-3">
          <div className="flex size-10 flex-none items-center justify-center rounded-xl bg-blue-950/70 text-blue-300">
            <BookmarkCheck className="size-5" />
          </div>
          <p className="text-sm leading-relaxed text-zinc-300">
            You&apos;re in <b className="text-zinc-100">guest mode</b>. Your {chats === 1 ? "chat" : "chats"} and
            datasets disappear when you leave. Create a free account to keep them: everything you did here comes with you.
          </p>
        </div>
        <ul className="space-y-1.5 text-sm text-zinc-400">
          <li className="flex items-center gap-2"><History className="size-4 text-zinc-500" /> Find past questions and answers from any device</li>
          <li className="flex items-center gap-2"><ShieldCheck className="size-4 text-zinc-500" /> Your datasets stay private to your account</li>
        </ul>
        <div className="grid grid-cols-2 gap-2 pt-1">
          <Link href="/login?mode=register" onClick={onClose}
            className="inline-flex items-center justify-center gap-2 rounded-lg bg-accent px-3.5 py-2 text-sm font-medium text-white hover:bg-blue-500">
            <UserPlus className="size-4" /> Create account
          </Link>
          <Link href="/login" onClick={onClose}
            className="inline-flex items-center justify-center gap-2 rounded-lg border border-line bg-panel-2 px-3.5 py-2 text-sm text-zinc-200 hover:bg-zinc-700/40">
            <LogIn className="size-4" /> Log in
          </Link>
        </div>
        <button onClick={onClose} className="w-full text-center text-xs text-zinc-500 hover:text-zinc-300">Not now, keep exploring</button>
      </div>
    </Dialog>
  );
}
