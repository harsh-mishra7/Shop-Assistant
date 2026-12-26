"""The one interface the rest of Shop Assistant uses to reach a store, and the order shape it returns."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


class StoreError(Exception):
    """The store refused or could not be reached.

    `code` is safe to show to the model and to write in the log.
    `http_status` is the store's HTTP status when it answered, or None when it did not.
    """

    def __init__(self, code: str, message: str, http_status: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


@dataclass(frozen=True)
class Address:
    name: str
    phone: str
    line1: str
    city: str
    state: str
    pincode: str

    def one_line(self) -> str:
        return f"{self.name}, {self.line1}, {self.city}, {self.state} {self.pincode}, phone {self.phone}"


@dataclass(frozen=True)
class Refund:
    amount: int
    reason: str
    created_at: datetime | None


@dataclass(frozen=True)
class Order:
    id: str
    customer_id: str
    status: str  # pending | shipped | delivered | cancelled | refunded
    payment_method: str
    total: int
    refunded_amount: int
    refundable_amount: int
    placed_at: datetime | None
    shipped_at: datetime | None
    delivered_at: datetime | None
    cancelled_at: datetime | None
    address: Address | None
    items: list[str] = field(default_factory=list)
    refunds: list[Refund] = field(default_factory=list)


@dataclass(frozen=True)
class VerifiedCustomer:
    customer_id: str
    name: str | None


class StoreConnector(Protocol):
    def verify_customer(self, email: str, order_id: str) -> VerifiedCustomer | None: ...
    def list_orders(self, customer_id: str) -> list[Order]: ...
    def get_order(self, order_id: str) -> Order | None: ...
    def refund_order(self, order_id: str, amount: int, reason: str, key: str) -> Order: ...
    def cancel_order(self, order_id: str) -> Order: ...
    def update_address(self, order_id: str, address: Address) -> Order: ...
