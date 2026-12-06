"""The shape of a store's policy values, and the rules every value must pass.
The same rules check the Settings form and the values a model suggests from documents."""

from pydantic import BaseModel, ConfigDict, Field, field_validator

REFUND_REASONS = {
    "damaged": "Arrived damaged",
    "wrong_item": "Wrong item",
    "size_issue": "Size or fit issue",
    "other": "Something else",
}
CURRENCIES = ["INR", "USD", "EUR", "GBP", "AED", "SGD", "AUD", "CAD"]
ACTION_STATUSES = ["pending"]

# The values an operator fills in, by dotted path. Everything else in the policy has a fixed default.
FIELD_KEYS = [
    "refund.enabled",
    "refund.windowDays",
    "refund.approvalAbove",
    "refund.reasons",
    "cancel.enabled",
    "addressChange.enabled",
    "undelivered.handoffAfterDaysShipped",
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RefundPolicy(_Strict):
    enabled: bool
    windowDays: int = Field(ge=1, le=365)
    approvalAbove: int = Field(ge=0, le=100_000_000)
    reasons: list[str] = Field(min_length=1)

    @field_validator("reasons")
    @classmethod
    def known_reasons(cls, reasons: list[str]) -> list[str]:
        if any(r not in REFUND_REASONS for r in reasons) or len(set(reasons)) != len(reasons):
            raise ValueError("reasons must come from the fixed list")
        return [r for r in REFUND_REASONS if r in reasons]


class StatusPolicy(_Strict):
    enabled: bool
    allowedStatuses: list[str] = Field(default_factory=lambda: list(ACTION_STATUSES))

    @field_validator("allowedStatuses")
    @classmethod
    def known_statuses(cls, statuses: list[str]) -> list[str]:
        if not statuses or any(s not in ACTION_STATUSES for s in statuses):
            raise ValueError("allowedStatuses must be ['pending']")
        return statuses


class UndeliveredPolicy(_Strict):
    handoffAfterDaysShipped: int = Field(ge=1, le=90)


class Policy(_Strict):
    refund: RefundPolicy
    cancel: StatusPolicy
    addressChange: StatusPolicy
    undelivered: UndeliveredPolicy


def get_field(policy: dict, key: str):
    section, name = key.split(".")
    return policy[section][name]


def valid_field_value(key: str, value) -> bool:
    """Is this a legal value for one field? Used on suggestions, before a whole policy exists."""
    if key.endswith(".enabled"):
        return isinstance(value, bool)
    if key == "refund.reasons":
        return (
            isinstance(value, list)
            and len(value) > 0
            and len(set(value)) == len(value)
            and all(isinstance(r, str) and r in REFUND_REASONS for r in value)
        )
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    low, high = {
        "refund.windowDays": (1, 365),
        "refund.approvalAbove": (0, 100_000_000),
        "undelivered.handoffAfterDaysShipped": (1, 90),
    }[key]
    return low <= value <= high
