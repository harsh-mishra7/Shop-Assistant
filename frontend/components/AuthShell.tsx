import type { ReactNode } from "react";

export function Wordmark({ className }: { className?: string }) {
  return (
    <span className={`inline-flex items-center gap-2 font-semibold tracking-tight text-zinc-900 ${className ?? ""}`}>
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <rect width="24" height="24" rx="6" fill="var(--color-accent)" />
        <path d="M7 8.5h10v6H12l-3 2.5v-2.5H7v-6z" fill="#fff" />
      </svg>
      Shop Assistant
    </span>
  );
}

/** The frame around the log in and register pages. */
export default function AuthShell({ children, wide = false }: { children: ReactNode; wide?: boolean }) {
  return (
    <main className="flex flex-1 flex-col items-center px-4 py-10 sm:py-16">
      <Wordmark className="text-lg" />
      <div className={`mt-8 w-full ${wide ? "max-w-2xl" : "max-w-sm"}`}>{children}</div>
    </main>
  );
}
