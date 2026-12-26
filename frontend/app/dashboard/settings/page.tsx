"use client";

import { useEffect, useState } from "react";
import { ApiError, authApi, errorMessage, storeApi } from "@/lib/api";
import type { Policy, Store, Suggestions } from "@/lib/api";
import DocumentsManager from "@/components/DocumentsManager";
import PolicyForm from "@/components/PolicyForm";
import { Alert, Button, ConfirmButton, CopyField, LoadingLine, PageHeader, Section, SelectField, TextField } from "@/components/ui";
import { useDashboard } from "../DashboardShell";

type FormError = { message: string; field?: string } | null;

const toFormError = (err: unknown): FormError => ({
  message: errorMessage(err),
  field: err instanceof ApiError ? err.field : undefined,
});

export default function SettingsPage() {
  const [store, setStore] = useState<Store | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    storeApi
      .get()
      .then((s) => {
        if (cancelled) return;
        setStore(s);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err));
      });
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  return (
    <>
      <PageHeader title="Settings" description="Your store's details, connection, documents and policy values, and your password." />

      {error && !store && (
        <Alert>
          {error}{" "}
          <button type="button" className="font-medium underline" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </Alert>
      )}
      {!store && !error && <LoadingLine>Loading settings…</LoadingLine>}

      {store && (
        <div className="space-y-6">
          <StoreDetails store={store} onSaved={setStore} />
          <Connection store={store} onSaved={setStore} />
          <Section
            id="documents"
            title="Documents"
            description="Shop Assistant answers customers' general questions from these, and can suggest policy values from them."
          >
            <DocumentsManager showReminder />
          </Section>
          <PolicySection store={store} onSaved={setStore} />
          <ChatButton store={store} />
          <PasswordChange />
        </div>
      )}
    </>
  );
}

/* ---------- Store details ---------- */

function StoreDetails({ store, onSaved }: { store: Store; onSaved: (s: Store) => void }) {
  const { setStoreName } = useDashboard();
  const [name, setName] = useState(store.name);
  const [website, setWebsite] = useState(store.website);
  const [currency, setCurrency] = useState(store.currency);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<FormError>(null);
  const [saved, setSaved] = useState(false);

  const currencies = Array.from(new Set([...(store.options?.currencies ?? []), store.currency]));
  const changed = name.trim() !== store.name || website.trim() !== store.website || currency !== store.currency;

  async function save() {
    if (busy) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const updated = await storeApi.update({ name: name.trim(), website: website.trim(), currency });
      onSaved(updated);
      setName(updated.name);
      setWebsite(updated.website);
      setCurrency(updated.currency);
      setStoreName(updated.name);
      setSaved(true);
    } catch (err) {
      setError(toFormError(err));
    } finally {
      setBusy(false);
    }
  }

  const fieldError = (f: string) => (error?.field === f ? error.message : null);
  const known = ["name", "website", "currency"];

  return (
    <Section id="store" title="Store details" description="The name Shop Assistant uses in chat, the website the chat button works on, and the currency amounts are shown in.">
      <form
        noValidate
        className="grid gap-4 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <TextField label="Store name" value={name} onChange={(v) => { setName(v); setSaved(false); }} error={fieldError("name")} />
        <SelectField
          label="Currency"
          value={currency}
          onChange={(v) => { setCurrency(v); setSaved(false); }}
          options={currencies.map((c) => ({ value: c, label: c }))}
          error={fieldError("currency")}
        />
        <div className="sm:col-span-2">
          <TextField
            label="Website address"
            type="url"
            inputMode="url"
            value={website}
            onChange={(v) => { setWebsite(v); setSaved(false); }}
            error={fieldError("website")}
            hint="The chat button works only on this website. Changing it stops the button working on the old address."
          />
        </div>
        <div className="space-y-3 sm:col-span-2">
          {error && !known.includes(error.field ?? "") && <Alert>{error.message}</Alert>}
          {saved && <Alert tone="success">Store details saved.</Alert>}
          <Button type="submit" loading={busy} disabled={!changed || !name.trim() || !website.trim()}>
            Save details
          </Button>
        </div>
      </form>
    </Section>
  );
}

/* ---------- Connection ---------- */

function Connection({ store, onSaved }: { store: Store; onSaved: (s: Store) => void }) {
  const [apiBaseUrl, setApiBaseUrl] = useState(store.apiBaseUrl);
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<FormError>(null);
  const [saved, setSaved] = useState(false);

  async function save() {
    if (busy) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const updated = await storeApi.setConnection(apiBaseUrl.trim(), apiKey.trim());
      onSaved(updated);
      setApiBaseUrl(updated.apiBaseUrl);
      setApiKey("");
      setSaved(true);
    } catch (err) {
      setError(toFormError(err));
    } finally {
      setBusy(false);
    }
  }

  const fieldError = (f: string) => (error?.field === f ? error.message : null);
  const known = ["apiBaseUrl", "apiKey"];

  return (
    <Section
      id="connection"
      title="Connection to your order system"
      description="The address and key of your store's support API. The connection is tested before anything is saved."
    >
      <form
        noValidate
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <TextField
          label="Support API address"
          type="url"
          inputMode="url"
          value={apiBaseUrl}
          onChange={(v) => { setApiBaseUrl(v); setSaved(false); }}
          error={fieldError("apiBaseUrl")}
        />
        <TextField
          label="API key"
          type="password"
          autoComplete="off"
          value={apiKey}
          onChange={(v) => { setApiKey(v); setSaved(false); }}
          error={fieldError("apiKey")}
          hint="The saved key is never shown. Enter the key again to save a change to the connection."
        />
        {error && !known.includes(error.field ?? "") && <Alert>{error.message}</Alert>}
        {saved && <Alert tone="success">The connection works and has been saved.</Alert>}
        <Button type="submit" loading={busy} disabled={!apiBaseUrl.trim() || !apiKey.trim()}>
          {busy ? "Testing the connection…" : "Test and save"}
        </Button>
      </form>
    </Section>
  );
}

/* ---------- Policy values ---------- */

function PolicySection({ store, onSaved }: { store: Store; onSaved: (s: Store) => void }) {
  const [suggestions, setSuggestions] = useState<Suggestions | null>(null);
  const [reading, setReading] = useState(false);
  const [readError, setReadError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [round, setRound] = useState(0);

  async function suggest() {
    if (reading) return;
    setReading(true);
    setReadError(null);
    setSaved(false);
    try {
      const res = await storeApi.suggestPolicy();
      setSuggestions(res.suggestions ?? null);
      if (!res.suggestions) setReadError("No suggestions came back. Check that you have uploaded documents.");
    } catch (err) {
      setReadError(errorMessage(err));
    } finally {
      setReading(false);
    }
  }

  async function confirm(policy: Policy) {
    const res = await storeApi.confirmPolicy(policy);
    onSaved(res.store);
    setSuggestions(null);
    setSaved(true);
    setRound((n) => n + 1); // start the form again from the confirmed values
  }

  return (
    <Section
      id="policy"
      title="Policy values"
      description="The rules Shop Assistant follows for your store. A change applies from the next request onwards."
    >
      <div className="space-y-4">
        {saved && <Alert tone="success">Policy confirmed. It applies from the next request onwards.</Alert>}
        {reading && (
          <Alert tone="info">
            <span className="font-medium">Reading your documents…</span> This can take up to a minute. Your current values
            stay as they are.
          </Alert>
        )}
        {readError && <Alert>{readError}</Alert>}
        <PolicyForm
          key={round}
          options={store.options ?? { reasons: [] }}
          currency={store.currency}
          current={store.policy}
          sources={store.policySources}
          suggestions={suggestions}
          onConfirm={confirm}
          extraActions={
            <>
              <Button variant="secondary" onClick={() => void suggest()} loading={reading}>
                Suggest values from documents
              </Button>
              {suggestions && !reading && (
                <Button variant="ghost" onClick={() => setSuggestions(null)}>
                  Hide suggestions
                </Button>
              )}
            </>
          }
        />
      </div>
    </Section>
  );
}

/* ---------- Chat button ---------- */

function ChatButton({ store }: { store: Store }) {
  const [secret, setSecret] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function replace() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const res = await storeApi.replaceIdentitySecret();
      setSecret(res.identitySecret);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section id="chat-button" title="Chat button" description="The line that adds the chat button to your site, and the secret your site uses to tell Shop Assistant which customer is signed in.">
      <div className="space-y-6">
        <CopyField
          label="Line to paste into every page of your site"
          value={store.widgetSnippet ?? ""}
          hint={`The chat button works only on ${store.website}.`}
        />

        <div>
          <h3 className="text-sm font-medium text-zinc-800">Identity secret</h3>
          <p className="mt-1 text-sm text-zinc-600">
            The secret was shown once, when you first confirmed the policy. If you have lost it or it may have leaked,
            replace it. The old secret stops working at once, so signed-in customers are not recognised until your site
            uses the new one.
          </p>
          <div className="mt-3">
            <ConfirmButton
              label="Replace identity secret"
              confirmLabel="Replace it. The old one stops working"
              loading={busy}
              onConfirm={() => void replace()}
            />
          </div>
          {error && <Alert className="mt-3">{error}</Alert>}
          {secret && (
            <div className="mt-4 space-y-3">
              <CopyField label="New identity secret" value={secret} hint="Keep it on your server. Never put it in a page." />
              <Alert tone="warning">Copy the secret now. It will not be shown again.</Alert>
            </div>
          )}
        </div>
      </div>
    </Section>
  );
}

/* ---------- Password ---------- */

function PasswordChange() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<FormError>(null);
  const [saved, setSaved] = useState(false);

  async function save() {
    if (busy) return;
    setSaved(false);
    if (next.length < 8) {
      setError({ message: "Use at least 8 characters.", field: "newPassword" });
      return;
    }
    if (next !== again) {
      setError({ message: "The two new passwords do not match.", field: "again" });
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await authApi.changePassword(current, next);
      setCurrent("");
      setNext("");
      setAgain("");
      setSaved(true);
    } catch (err) {
      setError(toFormError(err));
    } finally {
      setBusy(false);
    }
  }

  const fieldError = (f: string) => (error?.field === f ? error.message : null);
  const known = ["currentPassword", "newPassword", "again"];

  return (
    <Section
      id="password"
      title="Password"
      description="Changing the password logs you out everywhere else. There is no reset by email, so keep it somewhere safe."
    >
      <form
        noValidate
        className="max-w-sm space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <TextField
          label="Current password"
          type="password"
          autoComplete="current-password"
          value={current}
          onChange={setCurrent}
          error={fieldError("currentPassword")}
        />
        <TextField
          label="New password"
          type="password"
          autoComplete="new-password"
          value={next}
          onChange={setNext}
          error={fieldError("newPassword")}
          hint="At least 8 characters."
        />
        <TextField
          label="New password again"
          type="password"
          autoComplete="new-password"
          value={again}
          onChange={setAgain}
          error={fieldError("again")}
        />
        {error && !known.includes(error.field ?? "") && <Alert>{error.message}</Alert>}
        {saved && <Alert tone="success">Password changed.</Alert>}
        <Button type="submit" loading={busy} disabled={!current || !next || !again}>
          Change password
        </Button>
      </form>
    </Section>
  );
}
