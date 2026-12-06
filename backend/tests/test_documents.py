"""Uploads, search, and policy values suggested from documents (with a scripted model)."""

import io
import json

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from tests.conftest import Chat, login, register


def make_pdf(*pages: str) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    for page in pages:
        y = 800
        for line in page.split("\n"):
            pdf.drawString(50, y, line)
            y -= 18
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


RETURNS = make_pdf(
    "Returns policy\nItems can be returned within 7 days of delivery for a full refund.\n"
    "We accept returns for damaged items, wrong items and size or fit problems.",
    "Refunds above Rs 5000 are reviewed by our support manager before they are issued.\n"
    "Orders can be cancelled any time before they ship.",
)
SHIPPING = make_pdf(
    "Shipping guide\nDelivery to metro cities takes 2 to 4 working days.\n"
    "Remote pin codes can take up to 9 working days. We ship with BlueDart."
)


def upload(client, name: str, content: bytes):
    return client.post("/api/store/documents", files={"file": (name, content, "application/pdf")})


def test_upload_rules(client, stores):
    store = register(client)
    login(client, store)
    assert upload(client, "returns.pdf", RETURNS).json()["pageCount"] == 2
    assert upload(client, "notes.pdf", b"just some text").json()["error"]["code"] == "not_pdf"
    assert upload(client, "fake.pdf", b"%PDF-1.4 garbage").json()["error"]["code"] == "not_pdf"
    assert upload(client, "scan.pdf", make_pdf("", "")).json()["error"]["code"] == "scanned_pdf"
    assert (
        upload(
            client, "long.pdf", make_pdf(*["A page of readable text for the test."] * 51)
        ).json()["error"]["code"]
        == "too_many_pages"
    )
    assert (
        upload(client, "big.pdf", b"%PDF-" + b"0" * (5 * 1024 * 1024)).json()["error"]["code"]
        == "too_large"
    )
    for n in range(9):
        assert upload(client, f"doc{n}.pdf", SHIPPING).status_code == 201
    assert upload(client, "eleventh.pdf", SHIPPING).json()["error"]["code"] == "too_many_documents"
    listed = client.get("/api/store/documents").json()
    assert len(listed["documents"]) == 10 and listed["limits"]["maxDocuments"] == 10
    first = listed["documents"][0]["id"]
    assert client.get(f"/api/store/documents/{first}/file").content == RETURNS
    assert client.delete(f"/api/store/documents/{first}").status_code == 204
    assert len(client.get("/api/store/documents").json()["documents"]) == 9


def test_search_is_per_store_and_needs_no_verification(client, stores, fake_model):
    a = register(client, site="https://a.example", api="http://store-a.test/api")
    b = register(client, site="https://b.example", api="http://store-b.test/api")
    login(client, a)
    upload(client, "shipping-guide.pdf", SHIPPING)
    for store, finds in ((a, True), (b, False)):
        chat = Chat(client, store)  # not verified
        fake_model.say([("search_documents", {"query": "delivery time metro cities"})], "answer")
        chat.send("how long does delivery take?")
        result = fake_model.tool_results()[-1]
        assert (
            "[shipping-guide.pdf, page 1]" in result and "2 to 4 working days" in result
        ) is finds
        assert result.startswith("Nothing found") is not finds
    login(client, a)
    doc = client.get("/api/store/documents").json()["documents"][0]["id"]
    login(client, b)
    assert client.delete(f"/api/store/documents/{doc}").status_code == 404
    assert client.get(f"/api/store/documents/{doc}/file").status_code == 404


def answer(**found) -> str:
    names = [
        "refund_enabled",
        "refund_window_days",
        "refund_approval_above",
        "refund_reasons",
        "cancel_enabled",
        "address_change_enabled",
        "undelivered_handoff_days",
    ]
    return json.dumps({name: found.get(name, {"found": False}) for name in names})


def test_suggestions_are_checked_before_they_reach_the_form(client, stores, fake_model):
    store = register(client, activate=False)
    login(client, store)
    upload(client, "returns.pdf", RETURNS)
    fake_model.say(
        answer(
            refund_window_days={
                "found": True,
                "value": 7,
                "page": 1,
                "quote": "Items can be returned within 7 days\nof delivery for a full refund.",
            },
            # right sentence, wrong page number: kept, with the page it is really on
            refund_approval_above={
                "found": True,
                "value": 5000,
                "page": 1,
                "quote": "Refunds above Rs 5000 are reviewed by our support manager",
            },
            # a sentence that is not in the document: thrown away
            undelivered_handoff_days={
                "found": True,
                "value": 10,
                "page": 2,
                "quote": "Parcels not delivered within 10 days are treated as lost.",
            },
            # a real sentence but a value outside the rules: thrown away
            refund_reasons={
                "found": True,
                "value": ["damaged", "regret"],
                "page": 1,
                "quote": "We accept returns for damaged items, wrong items and size or fit problems.",
            },
            cancel_enabled={
                "found": True,
                "value": True,
                "page": 2,
                "quote": "Orders can be cancelled any time before they ship.",
            },
        )
    )
    fields = client.post("/api/store/policy/suggest").json()["suggestions"]["fields"]
    assert fields["refund.windowDays"] == {
        "status": "found",
        "value": 7,
        "page": 1,
        "documentName": "returns.pdf",
        "quote": "Items can be returned within 7 days of delivery for a full refund.",
    }
    assert fields["refund.approvalAbove"]["page"] == 2
    assert fields["undelivered.handoffAfterDaysShipped"] == {"status": "not_found"}
    assert fields["refund.reasons"] == {"status": "not_found"}
    assert fields["cancel.enabled"]["value"] is True
    assert (
        fake_model.calls[-1]["json_schema"]
        and "=== Page 2 ===" in fake_model.calls[-1]["contents"][0]["parts"][0]["text"]
    )

    # A suggestion is not the policy: the store is still in setup with no policy.
    before = client.get("/api/store").json()
    assert (
        before["status"] == "setup"
        and before["policy"] is None
        and before["suggestions"]["fields"] == fields
    )

    from tests.conftest import POLICY

    confirmed = client.put(
        "/api/store/policy", json={**POLICY, "refund": {**POLICY["refund"], "approvalAbove": 3000}}
    ).json()
    sources = confirmed["store"]["policySources"]
    assert (
        sources["refund.windowDays"]["origin"] == "document"
        and sources["refund.windowDays"]["page"] == 1
    )
    assert sources["refund.approvalAbove"]["origin"] == "corrected"
    assert sources["refund.reasons"] == {"origin": "manual"}
    assert confirmed["store"]["status"] == "active" and confirmed["identitySecret"]


def test_two_documents_that_disagree(client, stores, fake_model):
    store = register(client, activate=False)
    login(client, store)
    upload(client, "returns.pdf", RETURNS)
    upload(
        client,
        "faq.pdf",
        make_pdf(
            "Frequently asked questions about orders and returns\nYou may send items back up to 30 days after they arrive.\nContact us by chat for anything else."
        ),
    )
    fake_model.say(
        answer(
            refund_window_days={
                "found": True,
                "value": 7,
                "page": 1,
                "quote": "Items can be returned within 7 days of delivery",
            }
        ),
        answer(
            refund_window_days={
                "found": True,
                "value": 30,
                "page": 1,
                "quote": "You may send items back up to 30 days after they arrive.",
            }
        ),
    )
    field = client.post("/api/store/policy/suggest").json()["suggestions"]["fields"][
        "refund.windowDays"
    ]
    assert field["status"] == "conflict" and [o["value"] for o in field["options"]] == [7, 30]
    assert {o["documentName"] for o in field["options"]} == {"returns.pdf", "faq.pdf"}


def test_suggest_when_the_model_is_unavailable_or_there_are_no_documents(
    client, stores, fake_model, monkeypatch
):
    from app.agent.model import ModelUnavailable
    from app.documents import policy_extraction

    monkeypatch.setattr(policy_extraction.time, "sleep", lambda _: None)
    store = register(client)
    login(client, store)
    empty = client.post("/api/store/policy/suggest").json()["suggestions"]
    assert "No documents" in empty["note"] and all(
        f == {"status": "not_found"} for f in empty["fields"].values()
    )
    upload(client, "returns.pdf", RETURNS)
    fake_model.say(ModelUnavailable("429"), ModelUnavailable("429"))
    busy = client.post("/api/store/policy/suggest").json()["suggestions"]
    assert "could not be read" in busy["note"] and all(
        f == {"status": "not_found"} for f in busy["fields"].values()
    )
    assert (
        client.get("/api/store").json()["policy"] is not None
    )  # the confirmed policy is untouched
