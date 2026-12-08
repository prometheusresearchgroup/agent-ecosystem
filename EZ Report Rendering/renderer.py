"""
Report rendering engine.
Combines Jinja2 templates + WeasyPrint PDF + chart generation.
"""
import os
from datetime import date, datetime
from pathlib import Path
from typing import Optional

import httpx
from jinja2 import Environment, FileSystemLoader

from charts import (
    pnl_bar_chart, cash_flow_chart, ecosystem_bar_chart, equity_curve_chart
)

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"
OUTPUTS_DIR = Path(__file__).parent / "outputs"
OUTPUTS_DIR.mkdir(exist_ok=True)

FINANCIAL_API = os.getenv("FINANCIAL_API_URL", "http://localhost:8091")
FINANCIAL_TOKEN = os.getenv("FINANCIAL_BEARER_TOKEN", "")

ENTITY_DISPLAY = {
    "wiggleworm": "Wiggleworm Media LLC",
    "dengjen": "DengJen Entertainment",
    "lizard_brain": "Lizard Brain",
    "basement_productions": "Basement Productions",
    "market_app": "Market App / Trading Bot",
}


def _jinja_env() -> Environment:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))

    def currency(value):
        try:
            v = float(value)
            sign = "-" if v < 0 else ""
            return f"{sign}${abs(v):,.2f}"
        except (TypeError, ValueError):
            return "$0.00"

    def pct(value):
        try:
            return f"{float(value):.1f}%"
        except (TypeError, ValueError):
            return "0.0%"

    env.filters["currency"] = currency
    env.filters["pct"] = pct
    return env


def _css_path() -> str:
    return str(STATIC_DIR / "style.css")


def _api_get(path: str, params: dict = None) -> dict:
    headers = {}
    if FINANCIAL_TOKEN:
        headers["Authorization"] = f"Bearer {FINANCIAL_TOKEN}"
    resp = httpx.get(f"{FINANCIAL_API}{path}", params=params or {}, headers=headers, timeout=30)
    resp.raise_for_status()
    return resp.json()


def _html_to_pdf(html: str, output_path: Path) -> Path:
    """Render HTML to PDF using WeasyPrint."""
    try:
        from weasyprint import HTML
        HTML(string=html, base_url=str(TEMPLATES_DIR)).write_pdf(str(output_path))
    except ImportError:
        # Fallback: write HTML file if WeasyPrint not installed
        html_path = output_path.with_suffix(".html")
        html_path.write_text(html)
        return html_path
    return output_path


def render_pnl(
    entity: str,
    from_date: date,
    to_date: date,
    method: str = "accrual",
    fmt: str = "html",
) -> tuple[str, Optional[Path]]:
    """Render P&L report. Returns (html_string, pdf_path_or_None)."""
    data = _api_get(f"/entity/{entity}/pnl", {
        "from": str(from_date), "to": str(to_date), "method": method
    })

    revenue = data.get("total_revenue", 0)
    expenses = data.get("total_expenses", 0)
    net = data.get("net_income", 0)
    margin = (net / revenue * 100) if revenue else 0.0

    chart_b64 = pnl_bar_chart(revenue, expenses, net, ENTITY_DISPLAY.get(entity, entity), str(from_date))

    env = _jinja_env()
    tmpl = env.get_template("pnl.html")
    html = tmpl.render(
        entity_display=ENTITY_DISPLAY.get(entity, entity),
        period_from=str(from_date),
        period_to=str(to_date),
        method=method,
        revenue=data.get("revenue", {}),
        expenses=data.get("expenses", {}),
        total_revenue=revenue,
        total_expenses=expenses,
        net_income=net,
        margin=margin,
        chart_b64=chart_b64,
        generated_at=datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        css_path=_css_path(),
    )

    if fmt == "pdf":
        pdf_path = OUTPUTS_DIR / f"pnl_{entity}_{from_date}_{to_date}.pdf"
        _html_to_pdf(html, pdf_path)
        return html, pdf_path
    return html, None


def render_balance_sheet(entity: str, as_of: date, fmt: str = "html") -> tuple[str, Optional[Path]]:
    data = _api_get(f"/entity/{entity}/balance_sheet", {"as_of": str(as_of)})

    env = _jinja_env()
    tmpl = env.get_template("balance_sheet.html")
    html = tmpl.render(
        entity_display=ENTITY_DISPLAY.get(entity, entity),
        as_of=str(as_of),
        assets=data.get("assets", {}),
        liabilities=data.get("liabilities", {}),
        equity=data.get("equity", {}),
        total_assets=data.get("total_assets", 0),
        total_liabilities=data.get("total_liabilities", 0),
        total_equity=data.get("total_equity", 0),
        current_period_net_income=data.get("current_period_net_income", 0),
        balanced=data.get("balanced", True),
        generated_at=datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        css_path=_css_path(),
    )

    if fmt == "pdf":
        pdf_path = OUTPUTS_DIR / f"balance_sheet_{entity}_{as_of}.pdf"
        _html_to_pdf(html, pdf_path)
        return html, pdf_path
    return html, None


def render_cash_flow(entity: str, from_date: date, to_date: date, fmt: str = "html") -> tuple[str, Optional[Path]]:
    data = _api_get(f"/entity/{entity}/cash_flow", {"from": str(from_date), "to": str(to_date)})

    inflows = data.get("cash_inflows", {})
    outflows = data.get("cash_outflows", {})
    chart_b64 = cash_flow_chart(inflows, outflows, f"{from_date} – {to_date}")

    env = _jinja_env()
    tmpl = env.get_template("cash_flow.html")
    html = tmpl.render(
        entity_display=ENTITY_DISPLAY.get(entity, entity),
        period_from=str(from_date),
        period_to=str(to_date),
        cash_inflows=inflows,
        cash_outflows=outflows,
        total_cash_in=data.get("total_cash_in", 0),
        total_cash_out=data.get("total_cash_out", 0),
        net_cash_flow=data.get("net_cash_flow", 0),
        chart_b64=chart_b64,
        generated_at=datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        css_path=_css_path(),
    )

    if fmt == "pdf":
        pdf_path = OUTPUTS_DIR / f"cash_flow_{entity}_{from_date}_{to_date}.pdf"
        _html_to_pdf(html, pdf_path)
        return html, pdf_path
    return html, None


def render_tax(entity: str, from_date: date, to_date: date, fmt: str = "html") -> tuple[str, Optional[Path]]:
    data = _api_get(f"/entity/{entity}/tax/summary", {"from": str(from_date), "to": str(to_date)})

    env = _jinja_env()
    tmpl = env.get_template("tax_summary.html")
    html = tmpl.render(
        entity_display=ENTITY_DISPLAY.get(entity, entity),
        period_from=str(from_date),
        period_to=str(to_date),
        gross_income=data.get("gross_income", 0),
        total_deductible_expenses=data.get("total_deductible_expenses", 0),
        taxable_income=data.get("taxable_income", 0),
        crypto_realized_gain_loss=data.get("crypto_realized_gain_loss"),
        income_by_category=data.get("income_by_category", {}),
        expense_by_category=data.get("expense_by_category", {}),
        generated_at=datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        css_path=_css_path(),
    )

    if fmt == "pdf":
        pdf_path = OUTPUTS_DIR / f"tax_{entity}_{from_date}_{to_date}.pdf"
        _html_to_pdf(html, pdf_path)
        return html, pdf_path
    return html, None


def render_revenue_sharing(from_date: date, to_date: date, fmt: str = "html") -> tuple[str, Optional[Path]]:
    data = _api_get("/intercompany/revenue_sharing", {"from": str(from_date), "to": str(to_date)})

    env = _jinja_env()
    tmpl = env.get_template("revenue_sharing.html")
    html = tmpl.render(
        period_from=str(from_date),
        period_to=str(to_date),
        subsidiaries=data.get("subsidiaries", {}),
        total_owed_to_wiggleworm=data.get("total_owed_to_wiggleworm", 0),
        generated_at=datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        css_path=_css_path(),
    )

    if fmt == "pdf":
        pdf_path = OUTPUTS_DIR / f"revenue_sharing_{from_date}_{to_date}.pdf"
        _html_to_pdf(html, pdf_path)
        return html, pdf_path
    return html, None


def render_consolidated(from_date: date, to_date: date, fmt: str = "html") -> tuple[str, Optional[Path]]:
    health = _api_get("/consolidated/health", {"from": str(from_date), "to": str(to_date)})
    pnl = _api_get("/consolidated/pnl", {"from": str(from_date), "to": str(to_date)})

    chart_b64 = ecosystem_bar_chart(health.get("entities", {}), f"{from_date} – {to_date}")

    env = _jinja_env()
    tmpl = env.get_template("consolidated.html")
    html = tmpl.render(
        period_from=str(from_date),
        period_to=str(to_date),
        ecosystem_score=health.get("ecosystem_score", 0),
        total_ecosystem_net=health.get("total_ecosystem_net", 0),
        status=health.get("status", "unknown"),
        flags=health.get("flags", []),
        entities=health.get("entities", {}),
        total_revenue=pnl.get("total_revenue", 0),
        total_expenses=pnl.get("total_expenses", 0),
        chart_b64=chart_b64,
        generated_at=datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        css_path=_css_path(),
    )

    if fmt == "pdf":
        pdf_path = OUTPUTS_DIR / f"consolidated_{from_date}_{to_date}.pdf"
        _html_to_pdf(html, pdf_path)
        return html, pdf_path
    return html, None


def render_trading_performance(from_date: date, to_date: date, fmt: str = "html") -> tuple[str, Optional[Path]]:
    pnl = _api_get("/entity/market_app/pnl", {"from": str(from_date), "to": str(to_date)})

    # Crypto holdings
    try:
        bs = _api_get("/entity/market_app/balance_sheet")
    except Exception:
        bs = {}

    # Market assessment
    try:
        market = _api_get("/market/assessment")
        assessment_text = market.get("assessment", "")
    except Exception:
        assessment_text = ""

    # Equity curve from forecast
    try:
        forecast = _api_get("/entity/market_app/forecast", {"scenario": "base"})
        chart_b64 = equity_curve_chart(forecast.get("projection", []))
    except Exception:
        chart_b64 = ""

    env = _jinja_env()
    tmpl = env.get_template("trading_performance.html")
    html = tmpl.render(
        period_from=str(from_date),
        period_to=str(to_date),
        data=pnl,
        crypto_holdings=[],  # populated from holdings endpoint when available
        market_assessment=assessment_text,
        chart_b64=chart_b64,
        generated_at=datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        css_path=_css_path(),
    )

    if fmt == "pdf":
        pdf_path = OUTPUTS_DIR / f"trading_performance_{from_date}_{to_date}.pdf"
        _html_to_pdf(html, pdf_path)
        return html, pdf_path
    return html, None


def render_master_report(from_date: date, to_date: date, fmt: str = "pdf") -> tuple[str, Optional[Path]]:
    """Render the full monthly master report (all sections combined)."""
    report_month = from_date.strftime("%B %Y")

    # Fetch ecosystem health for cover
    try:
        health = _api_get("/consolidated/health", {"from": str(from_date), "to": str(to_date)})
    except Exception:
        health = {}

    ecosystem_chart = ecosystem_bar_chart(health.get("entities", {}), report_month)

    # Build sections (each rendered inline, stripped of full HTML wrapper)
    ENTITIES = ["wiggleworm", "dengjen", "lizard_brain", "basement_productions", "market_app"]
    sections = []

    # Section 2: Consolidated P&L
    html_cons, _ = render_consolidated(from_date, to_date, fmt="html")
    sections.append({"number": 2, "title": "Consolidated P&L", "html": _strip_html_wrapper(html_cons)})

    # Section 3: Entity P&L Detail
    entity_pnl_html = ""
    for ent in ENTITIES:
        try:
            h, _ = render_pnl(ent, from_date, to_date, fmt="html")
            entity_pnl_html += f"<h2 style='color:var(--ww-blue);margin:20px 0 10px'>{ENTITY_DISPLAY.get(ent, ent)}</h2>"
            entity_pnl_html += _strip_html_wrapper(h)
        except Exception as e:
            entity_pnl_html += f"<p style='color:var(--ww-muted)'>{ent}: {e}</p>"
    sections.append({"number": 3, "title": "Entity P&L Detail", "html": entity_pnl_html})

    # Section 4: Balance Sheets
    bs_html = ""
    as_of = to_date
    for ent in ENTITIES:
        try:
            h, _ = render_balance_sheet(ent, as_of, fmt="html")
            bs_html += f"<h2 style='color:var(--ww-blue);margin:20px 0 10px'>{ENTITY_DISPLAY.get(ent, ent)}</h2>"
            bs_html += _strip_html_wrapper(h)
        except Exception as e:
            bs_html += f"<p style='color:var(--ww-muted)'>{ent}: {e}</p>"
    sections.append({"number": 4, "title": "Balance Sheets", "html": bs_html})

    # Section 5: Cash Flow
    cf_html = ""
    for ent in ENTITIES:
        try:
            h, _ = render_cash_flow(ent, from_date, to_date, fmt="html")
            cf_html += f"<h2 style='color:var(--ww-blue);margin:20px 0 10px'>{ENTITY_DISPLAY.get(ent, ent)}</h2>"
            cf_html += _strip_html_wrapper(h)
        except Exception as e:
            cf_html += f"<p style='color:var(--ww-muted)'>{ent}: {e}</p>"
    sections.append({"number": 5, "title": "Cash Flow Statements", "html": cf_html})

    # Section 6: Revenue Sharing
    try:
        h, _ = render_revenue_sharing(from_date, to_date, fmt="html")
        sections.append({"number": 6, "title": "Inter-Company Revenue Sharing", "html": _strip_html_wrapper(h)})
    except Exception as e:
        sections.append({"number": 6, "title": "Inter-Company Revenue Sharing", "html": f"<p>Error: {e}</p>"})

    # Section 7: Trading Bot Performance
    try:
        h, _ = render_trading_performance(from_date, to_date, fmt="html")
        sections.append({"number": 7, "title": "Trading Bot Performance", "html": _strip_html_wrapper(h)})
    except Exception as e:
        sections.append({"number": 7, "title": "Trading Bot Performance", "html": f"<p>Error: {e}</p>"})

    # Section 8: Forecast
    try:
        forecast = _api_get("/consolidated/forecast", {"scenario": "base"})
        chart_b64 = equity_curve_chart(forecast.get("consolidated_projection", []), "ecosystem")
        forecast_html = f"""
        <h1 class="report-title">8. 12-Month Forecast (Base Case)</h1>
        {'<div class="chart-container"><img src="data:image/png;base64,' + chart_b64 + '"></div>' if chart_b64 else ''}
        <table>
          <thead><tr><th>Month</th><th class="num">Projected Revenue</th><th class="num">Projected Expenses</th><th class="num">Projected Net</th></tr></thead>
          <tbody>
          {''.join(f"<tr><td>{m['month']}</td><td class='num'>${m['projected_revenue']:,.2f}</td><td class='num'>${m['projected_expenses']:,.2f}</td><td class='num {'positive' if m['projected_net'] >= 0 else 'negative'}'>${m['projected_net']:,.2f}</td></tr>" for m in forecast.get("consolidated_projection", []))}
          </tbody>
        </table>"""
        sections.append({"number": 8, "title": "12-Month Forecast", "html": forecast_html})
    except Exception as e:
        sections.append({"number": 8, "title": "12-Month Forecast", "html": f"<p>Error: {e}</p>"})

    env = _jinja_env()
    tmpl = env.get_template("master_report.html")
    html = tmpl.render(
        report_month=report_month,
        period_from=str(from_date),
        period_to=str(to_date),
        health=health,
        ecosystem_chart_b64=ecosystem_chart,
        sections=sections,
        generated_at=datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        css_path=_css_path(),
    )

    if fmt == "pdf":
        pdf_path = OUTPUTS_DIR / f"master_report_{from_date.strftime('%Y_%m')}.pdf"
        _html_to_pdf(html, pdf_path)
        return html, pdf_path
    return html, None


def _strip_html_wrapper(html: str) -> str:
    """Extract content between <body> tags for embedding in master report."""
    import re
    match = re.search(r'<div class="page">(.*?)</div>\s*</body>', html, re.DOTALL)
    if match:
        # Remove header, footer, and approval notice for embedding
        content = match.group(1)
        content = re.sub(r'<div class="report-header">.*?</div>', '', content, flags=re.DOTALL)
        content = re.sub(r'<div class="approval-notice">.*?</div>', '', content, flags=re.DOTALL, count=1)
        content = re.sub(r'<div class="report-footer">.*?</div>', '', content, flags=re.DOTALL)
        return content.strip()
    return html
