"use client";

/** Every page behind the login: sidebar + a scrolling main area. */

import { Sidebar } from "@/components/Sidebar";
import { WorkspaceProvider } from "@/lib/workspace";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <WorkspaceProvider>
      <div className="flex h-dvh overflow-hidden">
        <Sidebar />
        <main className="min-w-0 flex-1 overflow-y-auto">{children}</main>
      </div>
    </WorkspaceProvider>
  );
}
