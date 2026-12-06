"use client";

import { createContext, useContext, useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ApiError, authApi, errorMessage, setUnauthorizedHandler } from "@/lib/api";
import type { Me } from "@/lib/api";
import { Wordmark } from "@/components/AuthShell";
import { Alert, Button, LoadingLine } from "@/components/ui";
import { cx } from "@/lib/format";

const NAV = [
  { href: "/dashboard/approvals", label: "Approvals" },
  { href: "/dashboard/conversations", label: "Conversations" },
  { href: "/dashboard/activity", label: "Activity log" },
  { href: "/dashboard/settings", label: "Settings" },
];

type DashboardContext = { me: Me; setStoreName: (name: string) => void };

const Ctx = createContext<DashboardContext | null>(null);

/** The logged-in operator and their store. Only for use inside the dashboard. */
export function useDashboard(): DashboardContext {
  const value = useContext(Ctx);
  if (!value) throw new Error("useDashboard must be used inside the dashboard");
  return value;
}

export default function DashboardShell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [loggingOut, setLoggingOut] = useState(false);

  // Any 401 from any dashboard call means the session has ended.
  useEffect(() => {
    setUnauthorizedHandler(() => router.replace("/login"));
    return () => setUnauthorizedHandler(null);
  }, [router]);

  useEffect(() => {
    let cancelled = false;
    authApi
      .me()
      .then((result) => {
        if (cancelled) return;
        if (result.store.status === "setup") {
          router.replace("/register"); // the store is not finished: back to the setup steps
          return;
        }
        setError(null);
        setMe(result);
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) return; // already on the way to /login
        setError(errorMessage(err));
      });
    return () => {
      cancelled = true;
    };
  }, [router, attempt]);

  async function logout() {
    setLoggingOut(true);
    try {
      await authApi.logout();
    } catch {
      // the session may already be gone; go to the log in page either way
    }
    router.replace("/login");
  }

  if (!me) {
    return (
      <main className="flex flex-1 flex-col items-center justify-center gap-4 px-4">
        <Wordmark className="text-lg" />
        {error ? (
          <div className="w-full max-w-sm space-y-3 text-center">
            <Alert>{error}</Alert>
            <Button variant="secondary" onClick={() => setAttempt((n) => n + 1)}>
              Try again
            </Button>
          </div>
        ) : (
          <LoadingLine />
        )}
      </main>
    );
  }

  const setStoreName = (name: string) => setMe((m) => (m ? { ...m, store: { ...m.store, name } } : m));

  return (
    <Ctx.Provider value={{ me, setStoreName }}>
      <div className="flex min-h-full flex-1 flex-col">
        <header className="sticky top-0 z-10 border-b border-zinc-200 bg-white">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3 sm:px-6">
            <Link href="/dashboard" className="rounded">
              <Wordmark />
            </Link>
            <span className="min-w-0 flex-1 truncate text-sm text-zinc-600" title={me.store.name}>
              {me.store.name}
            </span>
            <span className="hidden text-sm text-zinc-500 md:inline" title={me.operator.email}>
              {me.operator.name}
            </span>
            <Button variant="secondary" size="sm" onClick={() => void logout()} loading={loggingOut}>
              Log out
            </Button>
          </div>
          <nav aria-label="Dashboard" className="mx-auto max-w-6xl overflow-x-auto px-2 sm:px-4">
            <ul className="flex gap-1">
              {NAV.map((item) => {
                const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
                return (
                  <li key={item.href}>
                    <Link
                      href={item.href}
                      aria-current={active ? "page" : undefined}
                      className={cx(
                        "block whitespace-nowrap border-b-2 px-3 py-2.5 text-sm font-medium transition-colors",
                        active
                          ? "border-accent text-accent-dark"
                          : "border-transparent text-zinc-600 hover:border-zinc-300 hover:text-zinc-900",
                      )}
                    >
                      {item.label}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </nav>
        </header>
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 sm:py-8">{children}</main>
      </div>
    </Ctx.Provider>
  );
}
