"""Draw the Washington case-study cover from the published estimates."""

import csv
from pathlib import Path

from figure_style import COLORS, SANS, finish, new_figure
from matplotlib.ticker import PercentFormatter

PORTFOLIO = Path(__file__).resolve().parent
SOURCE = Path("deliverables/demo/estimates.csv")


def main():
    with (PORTFOLIO.parents[1] / SOURCE).open(newline="", encoding="utf-8") as stream:
        rows = [row for row in csv.DictReader(stream) if row["status"] == "publishable"]

    overall = next(row for row in rows if row["table"] == "Overall")
    age_groups = [row for row in rows if row["table"] == "Age group"]
    response_count = int(overall["n"])

    fig, ax = new_figure(
        title=(
            f"An estimated {float(overall['estimate']):.1%} of Washington adults "
            "reported fair or poor health."
        ),
        subtitle=(
            "Weighted percent of noninstitutionalized adults in the 2024 BRFSS "
            f"({response_count:,} valid responses)"
        ),
        title_chars=45,
        subtitle_chars=66,
    )

    labels = ["All adults"] + [row["domain"].replace("-", "–") for row in age_groups]
    positions = [0] + [index + 1.45 for index in range(len(age_groups))]
    for index, (position, row) in enumerate(zip(positions, [overall, *age_groups])):
        estimate, lower, upper = (float(row[key]) for key in ("estimate", "lower", "upper"))
        color = COLORS["main"] if index == 0 else COLORS["dek"]
        ax.errorbar(
            estimate,
            position,
            xerr=[[estimate - lower], [upper - estimate]],
            fmt="o",
            color=color,
            markersize=5.8,
            elinewidth=1.2,
            capsize=3.0,
        )
        ax.annotate(
            f"{estimate:.1%} ({lower:.1%}–{upper:.1%})",
            (upper, position),
            xytext=(9, 0),
            textcoords="offset points",
            va="center",
            color=color,
            fontsize=10.5,
            family=SANS,
            bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.5},
        )

    ax.set_yticks(positions, labels)
    ax.tick_params(axis="y", labelsize=11, colors=COLORS["ink"], pad=10)
    ax.set_ylim(positions[-1] + 0.55, -0.55)
    ax.set_xlim(0.10, 0.25)
    ax.set_xticks([0.10, 0.12, 0.14, 0.16, 0.18, 0.20])
    ax.xaxis.set_major_formatter(PercentFormatter(xmax=1, decimals=0))

    finish(
        fig,
        note="Dots are weighted estimates and lines show 95% confidence intervals.",
        source=SOURCE.as_posix(),
        credit="ByronLi0207/civic-survey-reports",
        path=PORTFOLIO / "cover.png",
    )


if __name__ == "__main__":
    main()
