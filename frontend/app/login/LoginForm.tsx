"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ApiError, authApi, errorMessage } from "@/lib/api";
import type { Me } from "@/lib/api";
import AuthShell from "@/components/AuthShell";
import { Alert, Button, Card, TextField } from "@/components/ui";

const destination = (me: Me) => (me.store.status === "setup" ? "/register" : "/dashboard");

export default function LoginForm() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ message: string; field?: string } | null>(null);

  // Already logged in on this browser: go straight in.
  useEffect(() => {
    let cancelled = false;
    authApi
      .me(true)
      .then((me) => {
        if (!cancelled) router.replace(destination(me));
      })
      .catch(() => {
        // not logged in, or the server is not reachable: stay on the form
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  async function submit() {
    if (busy) return;
    if (!email.trim() || !password) {
      setError({ message: "Enter your email and password." });
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const me = await authApi.login(email.trim(), password);
      router.replace(destination(me));
    } catch (err) {
      setError({ message: errorMessage(err), field: err instanceof ApiError ? err.field : undefined });
      setBusy(false);
    }
  }

  const fieldError = (name: string) => (error?.field === name ? error.message : null);
  const general = error && error.field !== "email" && error.field !== "password" ? error.message : null;

  return (
    <AuthShell>
      <Card className="p-6">
        <h1 className="text-lg font-semibold text-zinc-900">Log in</h1>
        <p className="mt-1 text-sm text-zinc-600">Use the email and password you chose when you registered your store.</p>
        <form
          className="mt-5 space-y-4"
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <TextField
            label="Email"
            type="email"
            autoComplete="email"
            value={email}
            onChange={setEmail}
            error={fieldError("email")}
            required
          />
          <TextField
            label="Password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={setPassword}
            error={fieldError("password")}
            required
          />
          {general && <Alert>{general}</Alert>}
          <Button type="submit" loading={busy} className="w-full">
            Log in
          </Button>
        </form>
      </Card>
      <p className="mt-4 text-center text-sm text-zinc-600">
        New store?{" "}
        <Link href="/register" className="font-medium text-accent hover:underline">
          Register
        </Link>
      </p>
      <p className="mt-2 text-center text-xs text-zinc-500">
        There is no password reset by email. The password can be changed only while logged in.
      </p>
    </AuthShell>
  );
}
