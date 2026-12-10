from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output" / "pdf" / "content-sprint-portfolio.pdf"
SOURCE_URL = (
    "https://balancebodyblueprint.blogspot.com/2026/11/"
    "morning-vs-evening-workouts-finding.html"
)

INK = colors.HexColor("#172B3A")
GREEN = colors.HexColor("#16735B")
PALE = colors.HexColor("#EEF6F2")
GOLD = colors.HexColor("#D4A74F")
MUTED = colors.HexColor("#5C6B73")
RULE = colors.HexColor("#D9E3DF")


class PortfolioDoc(BaseDocTemplate):
    def __init__(self, filename):
        super().__init__(
            str(filename),
            pagesize=letter,
            leftMargin=0.72 * inch,
            rightMargin=0.72 * inch,
            topMargin=0.68 * inch,
            bottomMargin=0.62 * inch,
            title="Content Sprint - Service and Sample",
            author="Bobby Ezugwu",
        )
        frame = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="main")
        self.addPageTemplates(PageTemplate(id="portfolio", frames=frame, onPage=self.draw_footer))

    def draw_footer(self, canvas, doc):
        canvas.saveState()
        width, _ = letter
        canvas.setStrokeColor(RULE)
        canvas.setLineWidth(0.6)
        canvas.line(0.72 * inch, 0.48 * inch, width - 0.72 * inch, 0.48 * inch)
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(0.72 * inch, 0.31 * inch, "CONTENT SPRINT  |  BOBBY EZUGWU")
        canvas.drawRightString(width - 0.72 * inch, 0.31 * inch, f"{doc.page} / 2")
        canvas.restoreState()


def build():
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        name="Kicker", parent=styles["Normal"], fontName="Helvetica-Bold",
        fontSize=8, leading=11, textColor=GREEN, spaceAfter=8, tracking=1.0,
    ))
    styles.add(ParagraphStyle(
        name="Hero", parent=styles["Title"], fontName="Helvetica-Bold",
        fontSize=25, leading=30, textColor=INK, alignment=TA_LEFT, spaceAfter=9,
    ))
    styles.add(ParagraphStyle(
        name="Deck", parent=styles["BodyText"], fontName="Helvetica",
        fontSize=11, leading=16, textColor=MUTED, spaceAfter=15,
    ))
    styles.add(ParagraphStyle(
        name="Section", parent=styles["Heading2"], fontName="Helvetica-Bold",
        fontSize=13, leading=17, textColor=INK, spaceBefore=9, spaceAfter=7,
    ))
    styles.add(ParagraphStyle(
        name="Body", parent=styles["BodyText"], fontName="Helvetica",
        fontSize=9.5, leading=14, textColor=INK, spaceAfter=5,
    ))
    styles.add(ParagraphStyle(
        name="Small", parent=styles["BodyText"], fontName="Helvetica",
        fontSize=8, leading=11, textColor=MUTED, spaceAfter=4,
    ))
    styles.add(ParagraphStyle(
        name="Price", parent=styles["BodyText"], fontName="Helvetica-Bold",
        fontSize=19, leading=23, textColor=GREEN, alignment=TA_CENTER,
    ))
    styles.add(ParagraphStyle(
        name="CountSmall", parent=styles["BodyText"], fontName="Helvetica-Bold",
        fontSize=12, leading=15, textColor=GREEN, alignment=TA_CENTER,
    ))
    styles.add(ParagraphStyle(
        name="CenterSmall", parent=styles["Small"], alignment=TA_CENTER,
        textColor=INK,
    ))
    styles.add(ParagraphStyle(
        name="SlideLabel", parent=styles["Small"], fontName="Helvetica-Bold",
        fontSize=8, leading=10, textColor=GREEN,
    ))
    styles.add(ParagraphStyle(
        name="SampleTitle", parent=styles["Heading1"], fontName="Helvetica-Bold",
        fontSize=21, leading=26, textColor=INK, spaceAfter=8,
    ))
    styles.add(ParagraphStyle(
        name="Script", parent=styles["BodyText"], fontName="Helvetica",
        fontSize=10, leading=15, textColor=INK, leftIndent=10, rightIndent=8,
        borderColor=RULE, borderWidth=0.7, borderPadding=10, spaceAfter=8,
    ))
    story = []

    story.append(Paragraph("CONTENT SPRINT  /  EDUCATIONAL CONTENT TO INSTAGRAM", styles["Kicker"]))
    story.append(Paragraph("Turn your existing articles into a month of useful Instagram content.", styles["Hero"]))
    story.append(Paragraph(
        "A focused content pack for coaches, educators, consultants, and small brands "
        "that already share useful ideas online.", styles["Deck"]
    ))

    price = Table([
        [Paragraph("US$229", styles["Price"]),
         Paragraph("5 working days<br/><font color='#5C6B73'>after source material and payment</font>", styles["CenterSmall"]),
         Paragraph("1 revision<br/><font color='#5C6B73'>included</font>", styles["CenterSmall"])],
    ], colWidths=[1.8 * inch, 2.55 * inch, 1.75 * inch], rowHeights=[0.68 * inch])
    price.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PALE),
        ("BOX", (0, 0), (-1, -1), 0.7, RULE),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, RULE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(price)
    story.append(Spacer(1, 10))
    story.append(Paragraph("What you receive", styles["Section"]))
    deliverables = [
        [Paragraph("12", styles["Price"]), Paragraph("Short Reel scripts with hooks, voiceover, and on-screen text", styles["Body"])],
        [Paragraph("12", styles["Price"]), Paragraph("Matching captions with a small, relevant hashtag set", styles["Body"])],
        [Paragraph("4", styles["Price"]), Paragraph("Slide-by-slide carousel outlines", styles["Body"])],
        [Paragraph("4 weeks", styles["CountSmall"]), Paragraph("Posting calendar with source links", styles["Body"])],
    ]
    items = Table(deliverables, colWidths=[1.15 * inch, 4.95 * inch], rowHeights=[0.43 * inch] * 4)
    items.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), PALE),
        ("BOX", (0, 0), (-1, -1), 0.6, RULE),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, RULE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (0, -1), "CENTER"),
        ("LEFTPADDING", (1, 0), (1, -1), 12),
        ("RIGHTPADDING", (1, 0), (1, -1), 12),
    ]))
    story.append(items)
    story.append(Paragraph("Simple process", styles["Section"]))
    story.append(Paragraph(
        "1. Share up to four public articles or educational pages, your Instagram handle, "
        "and the audience you want to reach.<br/>"
        "2. Agree on the payment method and scope before work begins.<br/>"
        "3. Receive the complete pack within five working days and use the included revision.",
        styles["Body"]
    ))
    story.append(Paragraph(
        "You record and publish the content. Filming, account access, and posting are not included. "
        "Scripts stay close to their sources; health or outcome claims are not expanded. "
        "No reach or sales results are promised.", styles["Small"]
    ))
    story.append(Spacer(1, 4))
    contact = Table([
        [Paragraph("Want to see the format first?", styles["Section"])],
        [Paragraph("Ask for one free Reel script and caption from a page you choose. "
                   "Email your page link, Instagram handle, and target audience to "
                   "<link href='mailto:ebubechiezugwu@gmail.com' color='#16735B'>"
                   "ebubechiezugwu@gmail.com</link>.", styles["Body"])],
    ], colWidths=[6.1 * inch])
    contact.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), PALE),
        ("BOX", (0, 0), (-1, -1), 0.7, RULE),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    story.append(contact)

    story.append(PageBreak())
    story.append(Paragraph("PORTFOLIO SAMPLE  /  ONE ARTICLE TO ONE REEL", styles["Kicker"]))
    story.append(Paragraph("Morning or evening?", styles["SampleTitle"]))
    story.append(Paragraph(
        "A content adaptation from a public Balance Body Blueprint article. "
        "This is a format example, not a client testimonial or performance claim.", styles["Deck"]
    ))
    story.append(Paragraph("Reel script", styles["Section"]))
    story.append(Paragraph(
        "<b>Hook / on-screen text:</b> Morning or evening? Pick a time that fits your real day.<br/><br/>"
        "<b>Voiceover:</b> The best time to work out depends on your daily rhythm, schedule, "
        "and when you feel most alert. If mornings fit better, set out what you need the night before. "
        "If evenings suit you, leave time to wind down before bed. Start with the time that works with your life.<br/><br/>"
        "<b>Close:</b> Save this while planning your week.", styles["Script"]
    ))
    story.append(Spacer(1, 7))
    story.append(Paragraph("On-screen beats", styles["Section"]))
    story.append(Paragraph(
        "1. Morning or evening?<br/>"
        "2. Check your schedule and when you feel alert.<br/>"
        "3. Choose a time you can fit into your day.", styles["Body"]
    ))
    story.append(Spacer(1, 6))
    story.append(Paragraph("Caption", styles["Section"]))
    story.append(Paragraph(
        "There isn't one workout time that fits every schedule. Look at your daily routine and "
        "choose a slot that feels manageable for you. Save this while planning the week ahead.",
        styles["Script"]
    ))
    story.append(Spacer(1, 7))
    story.append(Paragraph("Source and editorial note", styles["Section"]))
    story.append(Paragraph(
        f"Adapted from <link href='{SOURCE_URL}' color='#16735B'>"
        "Morning vs Evening Workouts: Finding Your Best Fit</link>. The sample keeps the article's "
        "main idea, links back to the source, and leaves out physiological claims so the short script "
        "stays focused and easy to verify.", styles["Small"]
    ))
    story.append(Spacer(1, 5))
    story.append(Paragraph("Carousel outline", styles["Section"]))
    carousel_rows = [
        [Paragraph("SLIDE 1", styles["SlideLabel"]), Paragraph("<b>Morning or evening?</b> Choose a workout time that can fit your usual schedule.", styles["Small"])],
        [Paragraph("SLIDE 2", styles["SlideLabel"]), Paragraph("<b>If mornings work for you:</b> Set out what you'll need the night before.", styles["Small"])],
        [Paragraph("SLIDE 3", styles["SlideLabel"]), Paragraph("<b>If evenings suit you:</b> Leave time to wind down before bed.", styles["Small"])],
        [Paragraph("SLIDE 4", styles["SlideLabel"]), Paragraph("<b>Pick your workable slot.</b> Save this while planning your week.", styles["Small"])],
    ]
    carousel = Table(carousel_rows, colWidths=[0.88 * inch, 5.22 * inch])
    carousel.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), PALE),
        ("BOX", (0, 0), (-1, -1), 0.6, RULE),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, RULE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(carousel)

    PortfolioDoc(OUTPUT).build(story)
    print(OUTPUT)


if __name__ == "__main__":
    build()
