"""The state of one agent turn (one customer message)."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID

from app.connectors.base import StoreConnector
from app.policy.values import Policy


@dataclass
class Turn:
    """Everything a tool may touch while answering one customer message.

    The loop builds it from rows our server already trusts. The model supplies none of it:
    the tenant and the customer always come from here, never from a tool's input.
    """

    tenant: dict
    conversation: dict
    policy: Policy
    connector: StoreConnector

    # Changed by the tools as the turn goes on.
    proposals_made: int = 0
    new_action_id: UUID | None = None
    handed_off: bool = False

    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def tenant_id(self) -> int:
        return self.tenant["id"]

    @property
    def currency(self) -> str:
        return self.tenant["currency"]

    @property
    def customer_id(self) -> str | None:
        """The verified customer, or None if nobody is verified yet."""
        return self.conversation["customer_id"]

    @property
    def verified_customer_id(self) -> str:
        """The verified customer, for tools that only run once someone is verified."""
        customer_id = self.customer_id
        if customer_id is None:
            raise RuntimeError("this tool needs a verified customer")
        return customer_id
