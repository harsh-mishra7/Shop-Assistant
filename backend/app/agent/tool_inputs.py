"""What the model may supply to each tool, and the tool list sent to the model.

Each tool has a strict input shape. Anything outside it (an unknown field, a wrong type)
is rejected before the tool runs. No shape has a customer id or an amount: the model has
no way to supply either.
"""

from pydantic import BaseModel, ConfigDict, Field

from app.policy.values import REFUND_REASONS


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NoInput(ToolInput):
    pass


class VerifyInput(ToolInput):
    email: str = Field(
        min_length=3, max_length=200, description="The account email the customer typed"
    )
    order_number: str = Field(
        min_length=1, max_length=40, description="One order number the customer typed"
    )


class OrderInput(ToolInput):
    order_number: str = Field(min_length=1, max_length=40)


class RefundInput(ToolInput):
    order_number: str = Field(min_length=1, max_length=40)
    reason: str = Field(description="One of: " + ", ".join(REFUND_REASONS))


class AddressInput(ToolInput):
    order_number: str = Field(min_length=1, max_length=40)
    name: str = Field(description="Recipient's full name")
    phone: str
    line1: str = Field(description="Street address")
    city: str
    state: str
    pincode: str = Field(description="Postal code")


class ConfirmInput(ToolInput):
    proposal_id: str = Field(description="The id returned by the propose tool")


class SearchInput(ToolInput):
    query: str = Field(
        min_length=2,
        max_length=200,
        description="What the customer wants to know, as a short phrase in English",
    )


class HandoffInput(ToolInput):
    summary: str = Field(
        min_length=10,
        max_length=600,
        description=(
            "Three short lines: who the customer is, what they want, what has been done so far"
        ),
    )


# name -> (input shape, the description the model reads)
TOOLS: dict[str, tuple[type[ToolInput], str]] = {
    "verify_customer": (
        VerifyInput,
        "Check that an email and an order number belong to the same customer. Use only for "
        "a customer who is not verified yet, after they have given both.",
    ),
    "list_orders": (
        NoInput,
        "List the verified customer's orders, newest first.",
    ),
    "get_order": (
        OrderInput,
        "Look up one order of the verified customer: status, dates, amounts, items, "
        "address, and what is possible for it right now.",
    ),
    "propose_refund": (
        RefundInput,
        "Propose a full refund of an order. Checks the policy. If possible, shows the "
        "customer a confirmation card. Nothing is refunded until the customer confirms.",
    ),
    "propose_cancel": (
        OrderInput,
        "Propose cancelling an order. Checks the policy. If possible, shows the customer a "
        "confirmation card. Nothing is cancelled until the customer confirms.",
    ),
    "propose_address_change": (
        AddressInput,
        "Propose a new delivery address for an order. Checks the address and the policy. "
        "If possible, shows the customer a confirmation card.",
    ),
    "confirm_action": (
        ConfirmInput,
        "Carry out a proposal after the customer has clearly said yes to it in their "
        "latest message. Never call it in the same turn as the propose tool.",
    ),
    "search_documents": (
        SearchInput,
        "Search the store's uploaded documents (shipping, sizes, care, FAQ) for general "
        "questions. Matches by words and by meaning. Returns up to 5 passages with "
        "document name and page. Needs no verification.",
    ),
    "handoff_to_human": (
        HandoffInput,
        "Pass this chat to a person on the store's team. After this you will not reply in "
        "this chat again.",
    ),
}

# Reads may run side by side. They change nothing.
READ_TOOLS = {"list_orders", "get_order", "search_documents"}

# These refuse to run until the customer is verified. search_documents is not here
# because it touches no customer data.
NEEDS_VERIFIED_CUSTOMER = {
    "list_orders",
    "get_order",
    "propose_refund",
    "propose_cancel",
    "propose_address_change",
    "confirm_action",
}


def declarations() -> list[dict]:
    """The tool list in the form the model API takes."""
    result = []
    for name, (input_shape, description) in TOOLS.items():
        schema = input_shape.model_json_schema()
        # Pydantic adds fields the model API does not need.
        schema.pop("title", None)
        schema.pop("additionalProperties", None)
        for property_schema in schema.get("properties", {}).values():
            property_schema.pop("title", None)
        result.append({"name": name, "description": description, "parameters_json_schema": schema})
    return result
