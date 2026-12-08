"""
Chart generation using Matplotlib.
All charts are returned as base64-encoded PNG strings for embedding in HTML/PDF.
"""
import base64
import io
from typing import Optional

import matplotlib
matplotlib.use("Agg")  # non-interactive backend
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker


def _to_b64(fig) -> str:
    """Convert a matplotlib figure to a base64 PNG string."""
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor="#f0f4f8")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def pnl_bar_chart(
    revenue: float,
    expenses: float,
    net: float,
    entity: str,
    period: str,
) -> str:
    """Horizontal bar chart: Revenue / Expenses / Net."""
    fig, ax = plt.subplots(figsize=(7, 2.5))
    fig.patch.set_facecolor("#f0f4f8")
    ax.set_facecolor("#f0f4f8")

    labels = ["Net Income", "Expenses", "Revenue"]
    values = [net, expenses, revenue]
    colors = [
        "#2a7a4b" if net >= 0 else "#c0392b",
        "#c0392b",
        "#2e7dd1",
    ]

    bars = ax.barh(labels, values, color=colors, height=0.5, edgecolor="white")
    ax.xaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"${x:,.0f}"))
    ax.set_xlabel("USD", fontsize=8, color="#607080")
    ax.set_title(f"{entity} — {period}", fontsize=9, color="#1a3a5c", fontweight="bold")
    ax.tick_params(axis="both", labelsize=8, colors="#1c2a38")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    for bar, val in zip(bars, values):
        ax.text(
            max(val, 0) + abs(max(values)) * 0.01,
            bar.get_y() + bar.get_height() / 2,
            f"${val:,.2f}",
            va="center", fontsize=8, color="#1c2a38",
        )

    plt.tight_layout()
    return _to_b64(fig)


def cash_flow_chart(
    inflows: dict,
    outflows: dict,
    period: str,
) -> str:
    """Stacked bar: cash inflows vs outflows by category."""
    if not inflows and not outflows:
        return ""

    fig, ax = plt.subplots(figsize=(7, 3))
    fig.patch.set_facecolor("#f0f4f8")
    ax.set_facecolor("#f0f4f8")

    categories = sorted(set(list(inflows.keys()) + list(outflows.keys())))
    x = range(len(categories))
    in_vals = [inflows.get(c, 0) for c in categories]
    out_vals = [outflows.get(c, 0) for c in categories]

    width = 0.35
    ax.bar([i - width / 2 for i in x], in_vals, width, label="In", color="#2e7dd1")
    ax.bar([i + width / 2 for i in x], out_vals, width, label="Out", color="#c0392b", alpha=0.8)

    ax.set_xticks(list(x))
    ax.set_xticklabels([c.title() for c in categories], fontsize=8, rotation=20, ha="right")
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda y, _: f"${y:,.0f}"))
    ax.set_title(f"Cash Flow — {period}", fontsize=9, color="#1a3a5c", fontweight="bold")
    ax.legend(fontsize=8)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.tick_params(axis="both", labelsize=8)

    plt.tight_layout()
    return _to_b64(fig)


def ecosystem_bar_chart(entity_data: dict, period: str) -> str:
    """Grouped bar: Revenue and Net Income per entity."""
    if not entity_data:
        return ""

    entities = list(entity_data.keys())
    revenues = [entity_data[e].get("revenue", 0) for e in entities]
    nets = [entity_data[e].get("net", 0) for e in entities]

    x = range(len(entities))
    width = 0.35

    fig, ax = plt.subplots(figsize=(8, 3.5))
    fig.patch.set_facecolor("#f0f4f8")
    ax.set_facecolor("#f0f4f8")

    ax.bar([i - width / 2 for i in x], revenues, width, label="Revenue", color="#2e7dd1")
    net_colors = ["#2a7a4b" if n >= 0 else "#c0392b" for n in nets]
    for i, (xi, net) in enumerate(zip(x, nets)):
        ax.bar(xi + width / 2, net, width, color=net_colors[i])

    # Legend
    import matplotlib.patches as mpatches
    rev_patch = mpatches.Patch(color="#2e7dd1", label="Revenue")
    net_patch = mpatches.Patch(color="#2a7a4b", label="Net Income")
    ax.legend(handles=[rev_patch, net_patch], fontsize=8)

    ax.set_xticks(list(x))
    ax.set_xticklabels(entities, fontsize=8, rotation=15, ha="right")
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda y, _: f"${y:,.0f}"))
    ax.set_title(f"Ecosystem P&L — {period}", fontsize=9, color="#1a3a5c", fontweight="bold")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.tick_params(axis="both", labelsize=8)

    plt.tight_layout()
    return _to_b64(fig)


def equity_curve_chart(months: list[dict], entity: str = "market_app") -> str:
    """Line chart: cumulative net income over projected months."""
    if not months:
        return ""

    labels = [m["month"] for m in months]
    cumulative = []
    running = 0.0
    for m in months:
        running += m.get("projected_net", 0)
        cumulative.append(running)

    fig, ax = plt.subplots(figsize=(8, 3))
    fig.patch.set_facecolor("#f0f4f8")
    ax.set_facecolor("#f0f4f8")

    color = "#2a7a4b" if cumulative[-1] >= 0 else "#c0392b"
    ax.plot(labels, cumulative, color=color, linewidth=2, marker="o", markersize=4)
    ax.fill_between(labels, 0, cumulative,
                    alpha=0.15, color=color)
    ax.axhline(0, color="#607080", linewidth=0.8, linestyle="--")

    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda y, _: f"${y:,.0f}"))
    step = max(1, len(labels) // 6)
    ax.set_xticks(labels[::step])
    ax.set_xticklabels(labels[::step], fontsize=7, rotation=30, ha="right")
    ax.set_title(f"{entity} — Cumulative Net Income Projection", fontsize=9, color="#1a3a5c", fontweight="bold")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.tick_params(axis="both", labelsize=8)

    plt.tight_layout()
    return _to_b64(fig)
