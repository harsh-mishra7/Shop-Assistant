# Shop Assistant frontend

The Next.js half of Shop Assistant: the register, log in and dashboard pages, the chat page shown inside the widget iframe (`/widget`), and the loader script stores paste into their site (`public/widget.js`).

It holds no business logic and no secrets. Every `/api/*` request is forwarded to the FastAPI backend, so the browser only ever talks to this origin.

## Run

```bash
npm install
npm run dev        # http://localhost:3001
```

The backend must be running for anything to load. By default it is expected at `http://localhost:8000`; set `BACKEND_URL` to change that:

```bash
BACKEND_URL=http://localhost:8000 npm run dev
```

Other commands:

```bash
npm run build      # production build
npm start          # serve the build on port 3001
npm run lint
```

`BACKEND_URL` is read when the server starts (and at build time for the forwarding rule), so set it for `npm run build` as well as `npm start`.

## Where things are

| Path | Contents |
|---|---|
| `next.config.ts` | Forwards `/api/*` to the backend (120 s timeout); `frame-ancestors 'none'` for every page except `/widget` |
| `proxy.ts` | For `/widget`: asks the backend for the store and allows framing only by that store's website |
| `lib/api.ts` | Typed helpers for every backend call |
| `lib/chat-session.ts` | Which conversation this browser is in (kept in `localStorage` under `agentx:<publicId>`) |
| `app/register`, `app/login` | Registration in six steps, log in |
| `app/dashboard` | Approvals, Conversations, Activity log, Settings |
| `app/widget` | The chat page shown in the iframe |
| `components/PolicyForm.tsx` | The policy values form, shared by registration and Settings |
| `public/widget.js` | The loader: chat button, iframe panel, identity token hand-over |

## Trying the widget with the Drape test store

In the Drape store's `.env` set `NEXT_PUBLIC_SUPPORT_WIDGET_SRC=http://localhost:3001/widget.js`, `NEXT_PUBLIC_SUPPORT_TENANT_ID` to the store's public id (it is in the line shown in Settings → Chat button), and `SUPPORT_IDENTITY_SECRET` to the identity secret shown at the end of registration.
