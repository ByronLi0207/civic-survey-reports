"""Build the two-page client handoff brief from a Washington demo bundle."""

import argparse
import csv
import json
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


TITLE = "Civic Survey Reports"
NAVY = colors.HexColor("#122F42")
TEAL = colors.HexColor("#006F67")
SLATE = colors.HexColor("#425968")
LINE = colors.HexColor("#D5E5E6")


def build(bundle: Path, output: Path) -> None:
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    if manifest["inputs"].get("geography") != "Washington State" or manifest["inputs"].get("year") != 2024:
        raise ValueError("The handoff brief expects the 2024 Washington demo bundle")
    with (bundle / "estimates.csv").open(newline="", encoding="utf-8") as stream:
        overall = next(csv.DictReader(stream))
    if overall["table"] != "Overall" or overall["status"] != "publishable":
        raise ValueError("The handoff brief requires a publishable overall row")
    counts = manifest["cell_counts"]
    total = sum(counts.values())
    held = total - counts.get("publishable", 0)

    styles = {
        "kicker": ParagraphStyle("Kicker", fontName="Helvetica-Bold", fontSize=10, leading=13, textColor=TEAL),
        "title": ParagraphStyle("Title", fontName="Helvetica-Bold", fontSize=30, leading=34, textColor=NAVY, spaceAfter=14),
        "h2": ParagraphStyle("Heading", fontName="Helvetica-Bold", fontSize=13, leading=16, textColor=NAVY, spaceBefore=16, spaceAfter=5),
        "text": ParagraphStyle("Body", fontName="Helvetica", fontSize=11, leading=16, textColor=SLATE, spaceAfter=8),
        "metric": ParagraphStyle("Metric", fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=TEAL),
        "caption": ParagraphStyle("Caption", fontName="Helvetica", fontSize=9, leading=12, textColor=SLATE),
    }

    def para(value: str, name: str = "text") -> Paragraph:
        return Paragraph(value, styles[name])

    def page(canvas, doc) -> None:
        canvas.setFillColor(TEAL)
        canvas.rect(0, 786, 612, 6, fill=1, stroke=0)
        canvas.setStrokeColor(LINE)
        canvas.line(54, 52, 558, 52)
        canvas.setFillColor(SLATE)
        canvas.setFont("Helvetica", 9)
        canvas.drawString(54, 36, "Civic Survey Reports  /  Client handoff")
        canvas.drawRightString(558, 36, f"{doc.page} / 2")
        canvas.setTitle("Executive delivery brief - 2024 Washington case study")
        canvas.setAuthor(TITLE)

    estimate = float(overall["estimate"])
    lower, upper = (float(overall[field]) for field in ("lower", "upper"))
    metrics = Table(
        [[
            [para(f"{estimate:.1%}", "metric"), para(f"Fair or poor health<br/>{lower:.1%} to {upper:.1%} at 95%", "caption")],
            [para(f"{int(overall['n']):,}", "metric"), para("Valid health responses", "caption")],
            [para(f"{held}/{total}", "metric"), para("Table cells withheld", "caption")],
        ]],
        colWidths=[168] * 3,
    )
    metrics.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#EFF7F6")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 14),
        ("TOPPADDING", (0, 0), (-1, -1), 14),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
    ]))

    story = [
        para("EXECUTIVE DELIVERY BRIEF", "kicker"), Spacer(1, 8),
        para("What the survey can report", "title"),
        para("2024 Washington BRFSS case study"),
        metrics,
        para("Result", "h2"),
        para(
            f"The Census population estimates enter the calculation as fixed targets. The project calibrated "
            f"{manifest['design']['respondents']:,} survey records to Census age and sex counts, "
            f"with a maximum relative calibration error of {manifest['calibration']['max_relative_error']:.2e}. "
            f"The headline margin of error was {100 * float(overall['margin_of_error']):.2f} percentage points."
        ),
        para("What the team receives", "h2"),
        para(
            "The board brief contains the statewide estimate and an age-group interval chart. "
            "The PDF and Excel reports supply detailed cross-tabulations, valid response counts, "
            "design-based uncertainty, and reasons for withholding cells. The Excel calibration sheet "
            "shows matching controls alongside the starting totals."
        ),
        para("What the analyst can rerun", "h2"),
        para(
            "The included workflow starts with respondent records and population controls. One command "
            "creates the reporting bundle, preserving the run settings and input and output checksums "
            "for audit. Quarterly time or cost savings can be measured after establishing a client baseline."
        ),
        PageBreak(),
        para("EXECUTIVE DELIVERY BRIEF", "kicker"), Spacer(1, 8),
        para("What to check each wave", "title"),
        para("Release decisions for the analyst and the board"),
        para("01  Confirm the population", "h2"),
        para(
            "The Washington example represents a noninstitutionalized adult telephone sampling frame. "
            "The civilian population controls can include adults in institutions. For a client run, "
            "compare the population definition, target period, and categories with the survey frame."
        ),
        para("02  Preserve the survey design", "h2"),
        para(
            f"The calculation retains strata and sampling units for each domain. The demo applied a documented "
            f"average-variance rule across {manifest['design']['singleton_strata']} single-PSU strata, where "
            "within-stratum variance cannot be estimated directly. Use the survey's supported design policy "
            "and record it with each wave."
        ),
        para("03  Check precision and disclosure", "h2"),
        para(
            "Review all release flags, missing responses and effective sample sizes. The rates and interval "
            "bounds of withheld cells are blank. Follow the organization's disclosure policy before "
            "circulating any results from confidential sources. Subgroup confidence intervals describe "
            "individual estimates. Decisions about subgroup differences need a formal contrast."
        ),
        para("04  Approve and archive", "h2"),
        para(
            "Use the analyst runbook and delivery checklist to confirm inputs, review calibration, read the "
            "board brief at page size and archive the signed-off outputs with their manifest."
        ),
        para("Sources", "h2"),
        para("CDC Behavioral Risk Factor Surveillance System, 2024. U.S. Census Bureau, Vintage 2024 civilian population estimates."),
    ]
    document = SimpleDocTemplate(
        str(output), pagesize=letter, rightMargin=54, leftMargin=54,
        topMargin=54, bottomMargin=65, invariant=1, allowSplitting=0,
    )
    document.build(story, onFirstPage=page, onLaterPages=page)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    build(options.bundle, options.output)
