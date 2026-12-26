"""Sets up the Drape test store on a local Shop Assistant, through the same API the registration form uses.

    python -m scripts.demo_drape            register Drape (or log in if it exists) and print the widget values
    python -m scripts.demo_drape --install  also write those values into ../drape-store/.env (a backup is kept)

Needs the backend on :8000, the frontend on :3001 and Drape on :3000. The dashboard login it creates
is printed at the end. This is a convenience for local development; a real store uses /register."""

import shutil
import sys
from pathlib import Path

import httpx

from evals.make_documents import build

FRONTEND = "http://localhost:3001"
DRAPE = "http://localhost:3000"
DRAPE_DIR = Path(__file__).resolve().parents[3] / "drape-store"
EMAIL, PASSWORD = "demo@drape.test", "drape-demo-123"
POLICY = {
    "refund": {
        "enabled": True,
        "windowDays": 7,
        "approvalAbove": 5000,
        "reasons": ["damaged", "wrong_item", "size_issue", "other"],
    },
    "cancel": {"enabled": True, "allowedStatuses": ["pending"]},
    "addressChange": {"enabled": True, "allowedStatuses": ["pending"]},
    "undelivered": {"handoffAfterDaysShipped": 7},
}


def read_env(path: Path) -> dict[str, str]:
    pairs = (
        line.split("=", 1)
        for line in path.read_text().splitlines()
        if "=" in line and not line.startswith("#")
    )
    return {key.strip(): value.strip() for key, value in pairs}


def write_env(path: Path, changes: dict[str, str]) -> None:
    shutil.copy(path, path.with_name(".env.before-agentx"))
    lines, seen = [], set()
    for line in path.read_text().splitlines():
        key = line.split("=", 1)[0].strip()
        if key in changes and not line.startswith("#"):
            lines.append(f"{key}={changes[key]}")
            seen.add(key)
        else:
            lines.append(line)
    lines += [f"{key}={value}" for key, value in changes.items() if key not in seen]
    path.write_text("\n".join(lines) + "\n")


def main() -> None:
    client = httpx.Client(base_url=FRONTEND, timeout=120)
    secret: str | None = None
    if (
        client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).status_code
        != 200
    ):
        key = read_env(DRAPE_DIR / ".env")["SUPPORT_API_KEY"]
        registered = client.post(
            "/api/auth/register",
            json={
                "name": "Drape demo operator",
                "email": EMAIL,
                "password": PASSWORD,
                "storeName": "Drape",
                "website": DRAPE,
                "currency": "INR",
                "apiBaseUrl": f"{DRAPE}/api/support/v1",
                "apiKey": key,
            },
        )
        registered.raise_for_status()
        for path in build():
            client.post(
                "/api/store/documents",
                files={"file": (path.name, path.read_bytes(), "application/pdf")},
            ).raise_for_status()
        confirmed = client.put("/api/store/policy", json=POLICY)
        confirmed.raise_for_status()
        secret = confirmed.json()["identitySecret"]
        print("registered Drape")
    elif "--install" in sys.argv:
        secret = client.post("/api/store/identity-secret").json()[
            "identitySecret"
        ]  # the old one cannot be read back
    store = client.get("/api/store").json()
    print(
        f"store id:      {store['publicId']}\ndashboard:     {FRONTEND}/login   {EMAIL} / {PASSWORD}"
    )
    if "--install" in sys.argv and secret:
        write_env(
            DRAPE_DIR / ".env",
            {
                "NEXT_PUBLIC_SUPPORT_WIDGET_SRC": f"{FRONTEND}/widget.js",
                "NEXT_PUBLIC_SUPPORT_TENANT_ID": store["publicId"],
                "SUPPORT_IDENTITY_SECRET": secret,
            },
        )
        print(
            f"wrote the widget values into {DRAPE_DIR / '.env'} (old file kept as .env.before-agentx). Restart Drape."
        )
    elif secret:
        print(f"identity secret (shown once): {secret}")


if __name__ == "__main__":
    main()
