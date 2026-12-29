"""One figure: when power is expensive, and when it is used."""
from math import nan
from pathlib import Path
from statistics import mean

from .analysis import Hour
from .config import Config, Contract

SEASON_COLORS = {"winter": "#257de0", "summer": "#f47230"}
INK, MUTED, GRID = "#191919", "#666666", "#e4e4e4"


def save_chart(hours: list[Hour], cfg: Config, contract: Contract, path: Path, note: str = "") -> None:
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    fig, (top, bottom) = plt.subplots(2, 1, figsize=(8, 6), sharex=True, height_ratios=[3, 2], layout="constrained")
    fig.suptitle(f"Price and consumption by hour of day{note}", x=0.02, ha="left", color=INK, fontsize=13)

    for season, color in SEASON_COLORS.items():
        prices = [[cfg.unit_price(h.spot, h.local, contract) for h in hours
                   if h.local.hour == clock and cfg.season(h.local) == season] for clock in range(24)]
        if any(prices):  # nan leaves a clock hour without data blank
            top.plot(range(24), [mean(p) if p else nan for p in prices], color=color, lw=2, marker="o", ms=4, label=season)
    top.legend(frameon=False, labelcolor=INK, loc="lower right", bbox_to_anchor=(1, 1), ncols=2, borderaxespad=0)
    top.set_title(f"Average price incl. VAT, DKK/kWh ({contract.name})", loc="left", color=MUTED, fontsize=10)

    usage = [[h.kwh for h in hours if h.local.hour == clock] for clock in range(24)]
    bottom.bar(range(24), [mean(u) if u else nan for u in usage], width=0.7, color=MUTED)
    bottom.set_title("Average consumption, kWh per hour", loc="left", color=MUTED, fontsize=10)
    bottom.set_xlabel("Hour of day, Danish local time", color=MUTED)
    bottom.set_xticks(range(0, 24, 3))

    for ax in (top, bottom):
        ax.set_ylim(bottom=min(0, ax.get_ylim()[0]))
        ax.grid(axis="y", color=GRID, lw=1)
        ax.set_axisbelow(True)
        ax.tick_params(colors=MUTED, length=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(GRID)
    fig.savefig(path, dpi=130, metadata={"Software": None})
    plt.close(fig)
