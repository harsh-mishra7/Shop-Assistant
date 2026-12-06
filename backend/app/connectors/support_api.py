"""Adapter for stores that offer the six support calls over HTTP with a bearer key.
Drape's /api/support/v1 is the reference. It does not check ownership or policy; neither does this file."""

import ipaddress
import re
import socket
from datetime import datetime
from urllib.parse import quote, urlparse

import httpx

from app.config import settings
from app.connectors.base import Address, Order, Refund, StoreError, VerifiedCustomer

TIMEOUT_SECONDS = 8
ORDER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")


def check_store_url(url: str) -> str:
    """Returns the cleaned base address, or raises ValueError. Blocks private addresses unless allowed,
    so a registration form cannot be used to make our server call machines on its own network."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Enter the full address, starting with https://")
    if not settings().allow_private_store_urls:
        if parsed.scheme != "https":
            raise ValueError("The address must start with https://")
        try:
            addresses = {info[4][0] for info in socket.getaddrinfo(parsed.hostname, None)}
        except OSError:
            raise ValueError("That address could not be found.")
        if any(not ipaddress.ip_address(a).is_global for a in addresses):
            raise ValueError("That address is not reachable from the internet.")
    return url.strip().rstrip("/")


def _time(value: str | None) -> datetime | None:
    """Parses a time such as "2026-12-03T10:15:00.000Z"."""
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _order(data: dict) -> Order:
    """Converts the store's JSON for one order into our fixed Order shape."""
    return Order(
        id=str(data["id"]),
        customer_id=str(data["customerId"]),
        status=str(data["status"]),
        payment_method=str(data.get("paymentMethod") or ""),
        total=int(data["total"]),
        refunded_amount=int(data.get("refundedAmount") or 0),
        refundable_amount=int(data.get("refundableAmount") or 0),
        placed_at=_time(data.get("placedAt")),
        shipped_at=_time(data.get("shippedAt")),
        delivered_at=_time(data.get("deliveredAt")),
        cancelled_at=_time(data.get("cancelledAt")),
        address=_address(data.get("shippingAddress")),
        items=[_item(item) for item in data.get("items") or []],
        refunds=[_refund(refund) for refund in data.get("refunds") or []],
    )


def _address(data: dict | None) -> Address | None:
    if not data:
        return None
    return Address(
        name=str(data.get("name") or ""),
        phone=str(data.get("phone") or ""),
        line1=str(data.get("line1") or ""),
        city=str(data.get("city") or ""),
        state=str(data.get("state") or ""),
        pincode=str(data.get("pincode") or ""),
    )


def _item(data: dict) -> str:
    """For example "2 x Essential Crew Tee (size L)"."""
    text = f"{data.get('quantity', 1)} x {data.get('name', 'item')}"
    if data.get("size"):
        text += f" (size {data['size']})"
    return text


def _refund(data: dict) -> Refund:
    return Refund(
        amount=int(data["amount"]),
        reason=str(data.get("reason") or ""),
        created_at=_time(data.get("createdAt")),
    )


class SupportApiConnector:
    def __init__(self, base_url: str, api_key: str, client: httpx.Client | None = None):
        self._base = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._client = client or httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False)

    # ---- the six calls

    def verify_customer(self, email: str, order_id: str) -> VerifiedCustomer | None:
        body = self._call("POST", "/verify", json={"email": email, "orderId": order_id})
        if body.get("verified") is not True or body.get("customerId") is None:
            return None
        return VerifiedCustomer(str(body["customerId"]), body.get("name"))

    def list_orders(self, customer_id: str) -> list[Order]:
        path = f"/customers/{quote(customer_id, safe='')}/orders"
        body = self._call_or_none("GET", path)
        if body is None:
            return []
        return [_order(order) for order in body.get("orders", [])]

    def get_order(self, order_id: str) -> Order | None:
        if not ORDER_ID_RE.match(order_id):
            return None
        body = self._call_or_none("GET", f"/orders/{quote(order_id, safe='')}")
        if body is None:
            return None
        return _order(body.get("order", body))

    def refund_order(self, order_id: str, amount: int, reason: str, key: str) -> Order:
        body = self._call(
            "POST",
            f"/orders/{self._path_id(order_id)}/refunds",
            json={"amount": amount, "reason": reason},
            # A retry with the same key returns the first refund instead of making a second.
            headers={"Idempotency-Key": key},
        )
        return _order(body["order"])

    def cancel_order(self, order_id: str) -> Order:
        body = self._call("POST", f"/orders/{self._path_id(order_id)}/cancel", json={})
        return _order(body["order"])

    def update_address(self, order_id: str, address: Address) -> Order:
        body = self._call(
            "PATCH", f"/orders/{self._path_id(order_id)}/address", json=address.__dict__
        )
        return _order(body["order"])

    # ---- how a call is made

    def _call(
        self, method: str, path: str, *, json: dict | None = None, headers: dict | None = None
    ) -> dict:
        """Makes one request and returns the JSON body. Every failure becomes a StoreError
        with a code that is safe to show to the model and to write in the log."""
        try:
            response = self._client.request(
                method,
                self._base + path,
                json=json,
                headers={**self._headers, **(headers or {})},
            )
        except httpx.HTTPError:
            raise StoreError("store_unavailable", "The store's system is not responding.")

        if response.status_code in (401, 403):
            raise StoreError("store_key_rejected", "The store rejected our API key.")
        if response.status_code >= 500:
            raise StoreError("store_unavailable", "The store's system is not responding.")

        try:
            body = response.json()
        except ValueError:
            raise StoreError("store_unavailable", "The store's system gave an unreadable reply.")
        if not isinstance(body, dict):
            raise StoreError("store_unavailable", "The store's system gave an unreadable reply.")

        if response.status_code >= 400:
            # The store's own error, for example {"error": {"code": "already_refunded", ...}}.
            error = body.get("error")
            error = error if isinstance(error, dict) else {}
            code = str(error.get("code") or "store_refused")
            message = str(error.get("message") or "The store refused the request.")
            raise StoreError(code, message[:300], http_status=response.status_code)

        return body

    def _call_or_none(self, method: str, path: str) -> dict | None:
        """Like _call, but "not found" is an answer (None), not an error."""
        try:
            return self._call(method, path)
        except StoreError as error:
            if error.http_status == 404:
                return None
            raise

    @staticmethod
    def _path_id(order_id: str) -> str:
        if not ORDER_ID_RE.match(order_id):
            raise StoreError("order_not_found", "Order not found.")
        return quote(order_id, safe="")
