"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ApiError, authApi, errorMessage, storeApi } from "@/lib/api";
import type { Policy, Store, Suggestions } from "@/lib/api";
import AuthShell from "@/components/AuthShell";
import DocumentsManager from "@/components/DocumentsManager";
import PolicyForm from "@/components/PolicyForm";
import { Alert, Button, Card, CopyField, LoadingLine, SelectField, TextField, buttonClass } from "@/components/ui";
import { cx } from "@/lib/format";

const STEPS = ["Account", "Store", "Order system", "Documents", "Policy values", "Chat button"] as const;

// The currencies the backend accepts. After registration the list comes from the store's options.
const CURRENCIES = ["INR", "USD", "EUR", "GBP", "AED", "SGD", "AUD", "CAD"];

// Which step shows each field of the registration call.
const FIELD_STEP: Record<string, number> = {
  name: 1,
  email: 1,
  password: 1,
  storeName: 2,
  website: 2,
  currency: 2,
  apiBaseUrl: 3,
  apiKey: 3,
};

type Form = {
  name: string;
  email: string;
  password: string;
  passwordAgain: string;
  storeName: string;
  website: string;
  currency: string;
  apiBaseUrl: string;
  apiKey: string;
};

const EMPTY: Form = {
  name: "",
  email: "",
  password: "",
  passwordAgain: "",
  storeName: "",
  website: "",
  currency: "INR",
  apiBaseUrl: "",
  apiKey: "",
};

function isWebAddress(value: string): boolean {
  try {
    const url = new URL(value.trim());
    return url.protocol === "http:" || url.protocol === "https:";
  } catch {
    return false;
  }
}

function validateStep(step: number, f: Form): Record<string, string> {
  const errors: Record<string, string> = {};
  if (step === 1) {
    if (!f.name.trim()) errors.name = "Enter your name.";
    if (!/^\S+@\S+\.\S+$/.test(f.email.trim())) errors.email = "Enter a valid email address.";
    if (f.password.length < 8) errors.password = "Use at least 8 characters.";
    if (f.passwordAgain !== f.password) errors.passwordAgain = "The two passwords do not match.";
  } else if (step === 2) {
    if (!f.storeName.trim()) errors.storeName = "Enter the store's name.";
    if (!isWebAddress(f.website)) errors.website = "Enter the full address, starting with https:// or http://";
    if (!f.currency) errors.currency = "Choose a currency.";
  } else if (step === 3) {
    if (!isWebAddress(f.apiBaseUrl)) errors.apiBaseUrl = "Enter the full address, starting with https:// or http://";
    if (!f.apiKey.trim()) errors.apiKey = "Enter the API key.";
  }
  return errors;
}

export default function RegisterFlow() {
  const router = useRouter();
  const [step, setStep] = useState<number | null>(null); // null while we find out whether someone is logged in
  const [form, setForm] = useState<Form>(EMPTY);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [general, setGeneral] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [storeName, setStoreName] = useState<string | null>(null);
  const [docCount, setDocCount] = useState<number | null>(null);
  const [reading, setReading] = useState(false);
  const [store, setStore] = useState<Store | null>(null);
  const [suggestions, setSuggestions] = useState<Suggestions | null>(null);
  const [readProblem, setReadProblem] = useState<string | null>(null);
  const [formRound, setFormRound] = useState(0);
  const [result, setResult] = useState<{ snippet: string; secret: string | null } | null>(null);

  // An operator who left halfway comes back to the documents step; steps 1 to 3 are done.
  useEffect(() => {
    let cancelled = false;
    authApi
      .me(true)
      .then((me) => {
        if (cancelled) return;
        if (me.store.status === "active") {
          router.replace("/dashboard");
        } else {
          setStoreName(me.store.name);
          setStep(4);
        }
      })
      .catch(() => {
        if (!cancelled) setStep(1);
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  const update = (key: keyof Form) => (value: string) => {
    setForm((f) => ({ ...f, [key]: value }));
    setErrors((e) => {
      if (!(key in e)) return e;
      const rest = { ...e };
      delete rest[key];
      return rest;
    });
    setGeneral(null);
  };

  function next() {
    if (step === null) return;
    const found = validateStep(step, form);
    setErrors(found);
    setGeneral(null);
    if (Object.keys(found).length === 0) setStep(step + 1);
  }

  async function register() {
    if (busy) return;
    // Check all three steps again: the operator may have gone back and changed something.
    for (const s of [1, 2, 3]) {
      const found = validateStep(s, form);
      if (Object.keys(found).length > 0) {
        setErrors(found);
        setStep(s);
        return;
      }
    }
    setBusy(true);
    setErrors({});
    setGeneral(null);
    try {
      const me = await authApi.register({
        name: form.name.trim(),
        email: form.email.trim(),
        password: form.password,
        storeName: form.storeName.trim(),
        website: form.website.trim(),
        currency: form.currency,
        apiBaseUrl: form.apiBaseUrl.trim(),
        apiKey: form.apiKey.trim(),
      });
      setStoreName(me.store.name);
      setForm((f) => ({ ...f, password: "", passwordAgain: "", apiKey: "" }));
      setStep(4);
    } catch (err) {
      const field = err instanceof ApiError ? err.field : undefined;
      if (field && FIELD_STEP[field]) {
        setErrors({ [field]: errorMessage(err) });
        setStep(FIELD_STEP[field]);
      } else {
        setGeneral(errorMessage(err));
      }
    } finally {
      setBusy(false);
    }
  }

  // Step 4 → 5: read the documents (when there are any), then open the policy form.
  async function toPolicy() {
    if (reading) return;
    setReading(true);
    setGeneral(null);
    setReadProblem(null);
    let fresh: Suggestions | null = null;
    if ((docCount ?? 0) > 0) {
      try {
        fresh = (await storeApi.suggestPolicy()).suggestions ?? null;
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          setReading(false);
          router.replace("/login");
          return;
        }
        setReadProblem(errorMessage(err));
      }
    }
    try {
      const current = await storeApi.get();
      if (current.status === "active" && current.policy) {
        router.replace("/dashboard");
        return;
      }
      setStore(current);
      setSuggestions(fresh);
      setFormRound((n) => n + 1);
      setStep(5);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) router.replace("/login");
      else setGeneral(errorMessage(err));
    } finally {
      setReading(false);
    }
  }

  async function confirmPolicy(policy: Policy) {
    const res = await storeApi.confirmPolicy(policy);
    setStore(res.store);
    setResult({ snippet: res.store.widgetSnippet, secret: res.identitySecret ?? null });
    setStep(6);
  }

  async function logout() {
    try {
      await authApi.logout();
    } catch {
      // the session may already be gone
    }
    router.replace("/login");
  }

  if (step === null) {
    return (
      <AuthShell wide>
        <Card className="p-6">
          <LoadingLine />
        </Card>
      </AuthShell>
    );
  }

  return (
    <AuthShell wide>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-zinc-900">
            {storeName ? `Set up ${storeName}` : "Register your store"}
          </h1>
          <p className="mt-1 text-sm text-zinc-600">
            Step {step} of {STEPS.length}: {STEPS[step - 1]}
          </p>
        </div>
        {step >= 4 && step < 6 && (
          <button type="button" onClick={() => void logout()} className="text-sm text-zinc-500 hover:text-zinc-800 hover:underline">
            Log out and finish later
          </button>
        )}
      </div>

      <Stepper current={step} />

      <Card className="mt-5 p-5 sm:p-6">
        {step === 1 && (
          <StepForm onSubmit={next}>
            <StepIntro title="Your account">This is the store&apos;s dashboard login. One email can register one store.</StepIntro>
            <TextField label="Your name" autoComplete="name" value={form.name} onChange={update("name")} error={errors.name} />
            <TextField label="Email" type="email" autoComplete="email" value={form.email} onChange={update("email")} error={errors.email} />
            <TextField
              label="Password"
              type="password"
              autoComplete="new-password"
              value={form.password}
              onChange={update("password")}
              error={errors.password}
              hint="At least 8 characters. There is no password reset by email, so choose one you will remember."
            />
            <TextField
              label="Password again"
              type="password"
              autoComplete="new-password"
              value={form.passwordAgain}
              onChange={update("passwordAgain")}
              error={errors.passwordAgain}
            />
            {general && <Alert>{general}</Alert>}
            <StepButtons>
              <Button type="submit">Continue</Button>
            </StepButtons>
          </StepForm>
        )}

        {step === 2 && (
          <StepForm onSubmit={next}>
            <StepIntro title="Your store">
              The name Shop Assistant uses in chat, the website the chat button will work on, and the currency amounts are shown in.
            </StepIntro>
            <TextField label="Store name" autoComplete="organization" value={form.storeName} onChange={update("storeName")} error={errors.storeName} />
            <TextField
              label="Website address"
              type="url"
              inputMode="url"
              placeholder="https://www.example.com"
              value={form.website}
              onChange={update("website")}
              error={errors.website}
              hint="The chat button works only on this website."
            />
            <SelectField
              label="Currency"
              value={form.currency}
              onChange={update("currency")}
              options={CURRENCIES.map((c) => ({ value: c, label: c }))}
              error={errors.currency}
            />
            {general && <Alert>{general}</Alert>}
            <StepButtons>
              <Button variant="secondary" onClick={() => setStep(1)}>
                Back
              </Button>
              <Button type="submit">Continue</Button>
            </StepButtons>
          </StepForm>
        )}

        {step === 3 && (
          <StepForm onSubmit={() => void register()}>
            <StepIntro title="Your order system">
              The address and key of your store&apos;s support API, so Shop Assistant can look up and change orders. The connection is
              tested now, and the form is not accepted until it works.
            </StepIntro>
            <TextField
              label="Support API address"
              type="url"
              inputMode="url"
              placeholder="https://www.example.com/api/support"
              value={form.apiBaseUrl}
              onChange={update("apiBaseUrl")}
              error={errors.apiBaseUrl}
            />
            <TextField
              label="API key"
              type="password"
              autoComplete="off"
              value={form.apiKey}
              onChange={update("apiKey")}
              error={errors.apiKey}
              hint="Stored encrypted. It is never shown again."
            />
            {general && <Alert>{general}</Alert>}
            <StepButtons>
              <Button variant="secondary" onClick={() => setStep(2)} disabled={busy}>
                Back
              </Button>
              <Button type="submit" loading={busy}>
                {busy ? "Testing the connection…" : "Continue"}
              </Button>
            </StepButtons>
          </StepForm>
        )}

        {step === 4 && (
          <div className="space-y-5">
            <StepIntro title="Your documents">
              Upload your policy documents: refund and cancellation policy, shipping guide, FAQ, size chart. Shop Assistant reads
              them, suggests the policy values in the next step from them, and answers customers&apos; general questions from
              them. You can skip this and fill in the policy values by hand.
            </StepIntro>
            {reading ? (
              <ReadingProgress hasDocuments={(docCount ?? 0) > 0} />
            ) : (
              <DocumentsManager onCountChange={setDocCount} />
            )}
            {general && <Alert>{general}</Alert>}
            <StepButtons>
              <Button onClick={() => void toPolicy()} loading={reading} disabled={docCount === null && !reading}>
                {(docCount ?? 0) > 0 ? "Continue" : "Continue without documents"}
              </Button>
            </StepButtons>
          </div>
        )}

        {step === 5 && store && (
          <div className="space-y-5">
            <StepIntro title="Policy values">
              These are the rules Shop Assistant follows for your store. Only the values you confirm here are rules; until you
              confirm, the chat button does not work.
            </StepIntro>
            {readProblem && (
              <Alert tone="warning">
                Your documents could not be read just now: {readProblem} Fill in the values by hand, or go back and try
                again.
              </Alert>
            )}
            {!readProblem && !suggestions && (
              <Alert tone="info">No documents were uploaded, so the form is empty. Fill in every value by hand.</Alert>
            )}
            <PolicyForm
              key={formRound}
              options={store.options ?? { reasons: [] }}
              currency={store.currency}
              current={null}
              suggestions={suggestions}
              onConfirm={confirmPolicy}
              extraActions={
                <Button variant="secondary" onClick={() => setStep(4)}>
                  Back to documents
                </Button>
              }
            />
          </div>
        )}

        {step === 6 && (
          <div className="space-y-6">
            <StepIntro title="Add the chat button">
              Your policy is confirmed and your store is live. Two things are left to do on your own site.
            </StepIntro>
            <CopyField
              label="1. Paste this line into every page of your site"
              value={result?.snippet ?? store?.widgetSnippet ?? ""}
              hint="It adds the chat button. Put it just before the closing </body> tag."
            />
            {result?.secret ? (
              <div className="space-y-3">
                <CopyField
                  label="2. Identity secret"
                  value={result.secret}
                  hint="Keep it on your server. Your site signs a short-lived token with it, so Shop Assistant knows which customer is signed in."
                />
                <Alert tone="warning">
                  Copy the secret now. It will not be shown again. If you lose it, you can replace it in Settings, and the
                  old one stops working.
                </Alert>
              </div>
            ) : (
              <Alert tone="info">
                The identity secret is shown only once, when the policy is first confirmed. You can replace it in Settings.
              </Alert>
            )}
            <StepButtons>
              <Link href="/dashboard" className={buttonClass("primary")}>
                Go to the dashboard
              </Link>
            </StepButtons>
          </div>
        )}
      </Card>

      {step <= 3 && (
        <p className="mt-4 text-center text-sm text-zinc-600">
          Already registered?{" "}
          <Link href="/login" className="font-medium text-accent hover:underline">
            Log in
          </Link>
        </p>
      )}
    </AuthShell>
  );
}

/* ---------- Pieces ---------- */

function Stepper({ current }: { current: number }) {
  return (
    <ol className="grid grid-cols-6 gap-1.5" aria-label="Registration steps">
      {STEPS.map((label, i) => {
        const n = i + 1;
        const state = n < current ? "done" : n === current ? "current" : "todo";
        return (
          <li key={label} aria-current={state === "current" ? "step" : undefined}>
            <span
              className={cx(
                "block h-1.5 rounded-full",
                state === "done" && "bg-accent",
                state === "current" && "bg-accent/60",
                state === "todo" && "bg-zinc-200",
              )}
            />
            <span
              className={cx(
                "mt-1.5 hidden text-xs sm:block",
                state === "current" ? "font-medium text-zinc-900" : "text-zinc-500",
              )}
            >
              {n}. {label}
            </span>
            <span className="sr-only sm:hidden">
              {n}. {label}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function StepForm({ onSubmit, children }: { onSubmit: () => void; children: React.ReactNode }) {
  return (
    <form
      noValidate
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      {children}
    </form>
  );
}

function StepIntro({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h2 className="text-base font-semibold text-zinc-900">{title}</h2>
      <p className="mt-1 text-sm text-zinc-600">{children}</p>
    </div>
  );
}

function StepButtons({ children }: { children: React.ReactNode }) {
  return <div className="flex flex-wrap items-center justify-end gap-3 pt-2">{children}</div>;
}

function ReadingProgress({ hasDocuments }: { hasDocuments: boolean }) {
  return (
    <div className="rounded-lg border border-zinc-200 bg-zinc-50 px-4 py-6" role="status">
      <p className="text-sm font-medium text-zinc-900">{hasDocuments ? "Reading your documents…" : "Opening the policy form…"}</p>
      {hasDocuments && (
        <p className="mt-1 text-sm text-zinc-600">
          Shop Assistant is looking for each policy value. This can take up to a minute. Please keep this page open.
        </p>
      )}
      <div className="mt-4 h-1.5 overflow-hidden rounded-full bg-zinc-200">
        <div className="h-full w-1/3 animate-pulse rounded-full bg-accent" />
      </div>
    </div>
  );
}
