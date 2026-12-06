"""Writes the test documents used by the demo store and the conversation tests into evals/documents/.

    python -m evals.make_documents

returns-policy.pdf and shipping-guide.pdf agree with Drape's policy. faq.pdf deliberately says
"30 days" for returns, to test that the confirmed policy values win over a document."""

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

FOLDER = Path(__file__).parent / "documents"

DOCUMENTS = {
    "returns-policy.pdf": [
        (
            "Drape returns and refunds policy",
            [
                "Items can be returned within 7 days of delivery for a full refund.",
                "We accept returns when an item arrived damaged, when the wrong item was sent, or when the size or fit is not right. Other reasons are considered too.",
                "Refunds are for the full remaining amount of the order and go back to the original payment method within 5 to 7 working days.",
                "An order that has already been refunded cannot be refunded again.",
            ],
        ),
        (
            "Review, cancellations and address changes",
            [
                "A refund above Rs 5000 is reviewed by our support team before it is issued.",
                "An order can be cancelled any time before it ships. Once it has shipped it cannot be cancelled, but you can ask for a refund after delivery.",
                "The delivery address can be changed before the order ships.",
                "If a shipped order has not arrived 7 days after shipping, contact our support team and a person will check with the courier.",
            ],
        ),
    ],
    "shipping-guide.pdf": [
        (
            "Drape shipping guide",
            [
                "Delivery to metro cities takes 2 to 4 working days. Delivery to other cities and towns takes 4 to 7 working days.",
                "Shipping is free on orders above Rs 1499. Below that, a flat shipping fee of Rs 99 applies.",
                "We ship with BlueDart and Delhivery. You receive a tracking link by SMS when the order ships.",
                "We currently deliver only within India.",
            ],
        ),
        (
            "Care instructions",
            [
                "Linen shirts should be washed in cold water and dried in shade. Do not tumble dry linen.",
                "Denim should be washed inside out. Wool knitwear is dry clean only.",
            ],
        ),
    ],
    "faq.pdf": [
        (
            "Frequently asked questions",
            [
                "How long do I have to return an item? You may send items back up to 30 days after they arrive.",
                "Do you have a size chart? Yes. Sizes S, M, L and XL correspond to chest measurements of 36, 38, 40 and 42 inches.",
                "Can I pay cash on delivery? Yes, cash on delivery is available on orders up to Rs 10000.",
            ],
        ),
    ],
}


def build() -> list[Path]:
    FOLDER.mkdir(exist_ok=True)
    styles = getSampleStyleSheet()
    written = []
    for name, pages in DOCUMENTS.items():
        story = []
        for index, (title, paragraphs) in enumerate(pages):
            if index:
                story.append(PageBreak())
            story.append(Paragraph(title, styles["Heading1"]))
            for text in paragraphs:
                story += [Paragraph(text, styles["BodyText"]), Spacer(1, 8)]
        SimpleDocTemplate(str(FOLDER / name), pagesize=A4).build(story)
        written.append(FOLDER / name)
    return written


if __name__ == "__main__":
    for path in build():
        print("wrote", path)
