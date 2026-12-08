"""
Wiggleworm Hub — Terminal UI Application
Launch: python tui.py  (or ww-hub-ui)
"""
import asyncio
from datetime import datetime

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, ScrollableContainer
from textual.widgets import (
    Header, Footer, Static, Tree, DataTable, Button, Input, RichLog,
    Label, Rule,
)
from textual.timer import Timer
from rich.text import Text
from rich.table import Table
from rich.panel import Panel

import hub_client

# ─── Sidebar ───────────────────────────────────────────────────

class Sidebar(Vertical):
    """Navigation sidebar with department/service tree."""

    def compose(self) -> ComposeResult:
        yield Static("[b cyan]DASHBOARD[/]", id="nav-dash", classes="nav-item nav-active")
        yield Rule()
        yield Tree("Services", id="nav-tree")

    async def on_mount(self) -> None:
        tree = self.query_one("#nav-tree", Tree)
        tree.show_root = False
        tree.guide_depth = 2

        svcs = await hub_client.services()
        depts = await hub_client.departments()

        # Group by department
        by_dept = {}
        for s in svcs:
            d = s.get("department", "other")
            by_dept.setdefault(d, []).append(s)

        for dept_id, dept in depts.items():
            branch = tree.root.add(f"[bold]{dept['short_name']}[/]", expand=True)
            for svc in by_dept.get(dept_id, []):
                branch.add_leaf(f"[cyan]{svc['icon']:4s}[/] {svc['name']}", data=svc["id"])

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        if event.node.data:
            self.app.switch_panel(event.node.data)

    def on_click(self, event) -> None:
        # Click on DASHBOARD label
        target = self.query_one("#nav-dash", Static)
        if target == event.widget or (hasattr(event, '_forwarded') and event._forwarded):
            self.app.switch_panel("dashboard")


# ─── Dashboard View ────────────────────────────────────────────

class DashboardView(ScrollableContainer):
    """Main dashboard with service status cards."""

    async def refresh_data(self) -> None:
        data = await hub_client.overview()
        self.query("*").remove()

        up = data.get("up", 0)
        total = data.get("total", 0)
        color = "green" if up == total else ("yellow" if up >= total - 1 else "red")

        await self.mount(Static(
            f"[bold {color}]SERVICES: {up}/{total} UP[/]  "
            f"[dim]{datetime.utcnow().strftime('%H:%M UTC')}[/]",
            classes="section-header",
        ))
        await self.mount(Rule())

        for svc in data.get("services", []):
            h = svc.get("health", {})
            status = h.get("status", "?")
            sc = "green" if status == "up" else "red"
            summary = svc.get("summary", {})
            detail = self._format_summary(svc["id"], summary)

            card_text = (
                f"[bold cyan]{svc.get('icon', '?'):4s}[/] "
                f"[bold]{svc['name']}[/] "
                f"[dim]:{svc['port']}[/]  "
                f"[{sc}]{status.upper()}[/]\n"
                f"     {detail}"
            )
            card = Static(card_text, classes="service-card")
            card.svc_id = svc["id"]
            await self.mount(card)

        # Pending approvals
        approvals = await hub_client.proxy_get("approval_hub", "queue")
        if approvals and approvals.get("count", 0) > 0:
            await self.mount(Rule())
            await self.mount(Static(
                f"[bold yellow]PENDING APPROVALS ({approvals['count']})[/]",
                classes="section-header",
            ))
            for p in approvals.get("proposals", [])[:5]:
                await self.mount(Static(
                    f"  [blue]{p.get('entity', '?'):12s}[/] "
                    f"[bold]{p.get('bot_name', '?')}[/] "
                    f"[dim]{p.get('output_type', '')}[/] "
                    f"[yellow]pending[/]",
                ))

    def _format_summary(self, svc_id, summary):
        if svc_id == "trading_bot":
            ov = summary.get("/overview")
            if ov:
                return f"[dim]mode=[/]{ov.get('mode','?')} [dim]positions=[/]{ov.get('total_open_positions', 0)}"
        if svc_id == "approval_hub":
            q = summary.get("/queue")
            if q:
                return f"[dim]pending=[/]{q.get('count', 0)}"
        if svc_id == "book_editor":
            p = summary.get("/projects")
            if p:
                # Could be {"projects": [...]} or just [...]
                proj_list = p.get("projects") if isinstance(p, dict) else p
                if isinstance(proj_list, list):
                    return f"[dim]projects=[/]{len(proj_list)}"
        return "[dim]-[/]"

    def on_click(self, event) -> None:
        widget = event.widget
        if hasattr(widget, "svc_id"):
            self.app.switch_panel(widget.svc_id)


# ─── Trading Panel ─────────────────────────────────────────────

class TradingPanel(ScrollableContainer):

    async def refresh_data(self) -> None:
        self.query("*").remove()

        overview = await hub_client.proxy_get("trading_bot", "overview")
        positions = await hub_client.proxy_get("trading_bot", "positions")
        pnl = await hub_client.proxy_get("trading_bot", "pnl")

        if not overview:
            await self.mount(Static("[red]Trading bot unreachable[/]"))
            return

        mode = overview.get("mode", "?").upper()
        await self.mount(Static(
            f"[bold cyan]TRADING BOT[/]  [green]{mode} MODE[/]  [dim]AUTONOMOUS[/]",
            classes="section-header",
        ))
        await self.mount(Rule())

        # Side-by-side: Scalper | Longterm
        scalper = overview.get("scalper", {})
        longterm = overview.get("longterm", {})

        left = (
            f"[bold cyan]SCALPER[/]\n"
            f"  Paper Pos:  {scalper.get('paper_positions', 0)}\n"
            f"  Paper Bal:  ${scalper.get('paper_balance', 0):.2f}\n"
            f"  Live Pos:   {scalper.get('live_positions', 0)}\n"
            f"  Live Bal:   ${scalper.get('live_balance', 0):.2f}"
        )
        right = (
            f"[bold cyan]LONGTERM[/]\n"
            f"  Paper Pos:  {longterm.get('paper_positions', 0)}\n"
            f"  Paper Bal:  ${longterm.get('paper_balance', 0):.2f}\n"
            f"  Live Pos:   {longterm.get('live_positions', 0)}\n"
            f"  Live Bal:   ${longterm.get('live_balance', 0):.2f}"
        )
        await self.mount(Horizontal(
            Static(left, classes="side-pane"),
            Static(right, classes="side-pane"),
            classes="side-by-side",
        ))

        # Positions table
        if positions and positions.get("positions"):
            await self.mount(Rule())
            await self.mount(Static("[bold cyan]OPEN POSITIONS[/]", classes="section-header"))

            table = DataTable(id="pos-table")
            await self.mount(table)
            table.add_columns("ID", "Fund", "Mode", "Dir", "Capital", "Entry", "PnL")
            for p in positions["positions"]:
                pnl_val = p.get("unrealized_pnl", 0) or 0
                pnl_style = "green" if pnl_val >= 0 else "red"
                table.add_row(
                    str(p.get("id", "")[:8]),
                    str(p.get("fund", "")),
                    str(p.get("mode", "")),
                    str(p.get("direction", "")),
                    f"${p.get('capital', 0):.2f}",
                    f"${p.get('entry_price', 0):.2f}",
                    Text(f"${pnl_val:.2f}", style=pnl_style),
                )

        # P&L
        if pnl:
            await self.mount(Rule())
            await self.mount(Static("[bold cyan]P&L SUMMARY[/]", classes="section-header"))
            wr = pnl.get("win_rate_pct", 0) or 0
            tr = pnl.get("total_realized", 0) or 0
            rc = "green" if tr >= 0 else "red"
            await self.mount(Static(
                f"  Realized: [{rc}]${tr:.2f}[/]  "
                f"Trades: {pnl.get('total_trades', 0)}  "
                f"Win Rate: {wr:.1f}%"
            ))


# ─── Approvals Panel ──────────────────────────────────────────

class ApprovalsPanel(ScrollableContainer):

    async def refresh_data(self) -> None:
        self.query("*").remove()

        queue = await hub_client.proxy_get("approval_hub", "queue")
        audit = await hub_client.proxy_get("approval_hub", "audit?limit=30")

        await self.mount(Static(
            f"[bold cyan]APPROVAL HUB[/]  [dim]SUPERVISED[/]",
            classes="section-header",
        ))
        await self.mount(Rule())

        count = (queue or {}).get("count", 0)
        await self.mount(Static(f"[bold yellow]PENDING QUEUE ({count})[/]", classes="section-header"))

        if queue and queue.get("proposals"):
            for p in queue["proposals"]:
                pid = p.get("id", "?")[:8]
                entity = p.get("entity", "?")
                bot = p.get("bot_name", "?")
                otype = p.get("output_type", "")
                draft = (p.get("draft_content") or "")[:200]

                await self.mount(Static(
                    f"\n  [blue]{entity}[/] [bold]{bot}[/] [dim]{otype}[/] [yellow]pending[/]\n"
                    f"  [dim]{draft}[/]",
                    classes="approval-card",
                ))

                # Action buttons
                row = Horizontal(classes="btn-row")
                approve_btn = Button("APPROVE", variant="success", id=f"approve-{p['id']}")
                reject_btn = Button("REJECT", variant="error", id=f"reject-{p['id']}")
                revise_btn = Button("REVISE", variant="warning", id=f"revise-{p['id']}")
                await self.mount(row)
                await row.mount(approve_btn, reject_btn, revise_btn)
        else:
            await self.mount(Static("  [dim]No pending proposals[/]"))

        # Audit log
        if audit and audit.get("events"):
            await self.mount(Rule())
            await self.mount(Static("[bold cyan]AUDIT LOG[/]", classes="section-header"))
            table = DataTable(id="audit-table")
            await self.mount(table)
            table.add_columns("Time", "Event", "Proposal", "Actor")
            for e in audit["events"][:20]:
                evt = e.get("event_type", "")
                ec = {"approved": "green", "rejected": "red", "revision_requested": "yellow"}.get(evt, "white")
                table.add_row(
                    str(e.get("timestamp", ""))[:19],
                    Text(evt, style=ec),
                    str(e.get("proposal_id", ""))[:8],
                    str(e.get("actor", "")),
                )

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id or ""
        for action_type in ("approve", "reject", "revise"):
            if btn_id.startswith(f"{action_type}-"):
                proposal_id = btn_id[len(action_type) + 1:]
                await hub_client.proxy_post(
                    "approval_hub",
                    f"proposal/{proposal_id}/{action_type}",
                    {"reviewed_by": "jonathan", "comment": None},
                )
                self.notify(f"{action_type.upper()} done", severity="information")
                await self.refresh_data()
                return


# ─── Generic Service Panel ─────────────────────────────────────

class GenericPanel(ScrollableContainer):

    def __init__(self, svc_id: str, svc_name: str, **kwargs):
        super().__init__(**kwargs)
        self.svc_id = svc_id
        self.svc_name = svc_name

    async def refresh_data(self) -> None:
        self.query("*").remove()

        health = await hub_client.proxy_get(self.svc_id, "health")
        await self.mount(Static(
            f"[bold cyan]{self.svc_name.upper()}[/]  [dim]SUPERVISED[/]",
            classes="section-header",
        ))
        await self.mount(Rule())

        if not health:
            await self.mount(Static(f"[red]{self.svc_name} unreachable[/]"))
            return

        await self.mount(Static(f"  Status: [green]{health.get('status', '?')}[/]"))

        # Service-specific data
        if self.svc_id == "financial_reporting":
            entities = health.get("entities", [])
            if entities:
                await self.mount(Static(f"  Entities: {', '.join(entities)}"))

        elif self.svc_id == "orchestrator":
            runs = await hub_client.proxy_get("orchestrator", "runs?limit=10")
            if runs and runs.get("runs"):
                await self.mount(Rule())
                await self.mount(Static("[bold cyan]RECENT RUNS[/]", classes="section-header"))
                table = DataTable()
                await self.mount(table)
                table.add_columns("ID", "Workflow", "Status", "Started")
                for r in runs["runs"]:
                    sc = {"completed": "green", "running": "blue", "failed": "red"}.get(r.get("status", ""), "white")
                    table.add_row(
                        str(r.get("id", ""))[:8],
                        str(r.get("workflow_name", r.get("workflow_id", ""))),
                        Text(str(r.get("status", "")), style=sc),
                        str(r.get("started_at", ""))[:19],
                    )

        elif self.svc_id == "content_pipeline":
            content = await hub_client.proxy_get("content_pipeline", "content?limit=10")
            if content and content.get("content"):
                await self.mount(Rule())
                await self.mount(Static("[bold cyan]CONTENT[/]", classes="section-header"))
                table = DataTable()
                await self.mount(table)
                table.add_columns("Title", "Type", "Entity", "Status")
                for c in content["content"]:
                    sc = {"published": "green", "approved": "blue", "pending_approval": "yellow"}.get(c.get("status", ""), "white")
                    table.add_row(
                        str(c.get("title", c.get("id", "")))[:30],
                        str(c.get("content_type", "")),
                        str(c.get("entity", "")),
                        Text(str(c.get("status", "")), style=sc),
                    )

        elif self.svc_id == "ai_audit":
            audits = await hub_client.proxy_get("ai_audit", "audits?limit=10")
            if audits and audits.get("audits"):
                await self.mount(Rule())
                await self.mount(Static("[bold cyan]AUDITS[/]", classes="section-header"))
                table = DataTable()
                await self.mount(table)
                table.add_columns("ID", "Target", "Risk", "Status")
                for a in audits["audits"]:
                    rc = {"critical": "red", "high": "red", "medium": "yellow", "low": "green"}.get(a.get("risk_level", ""), "white")
                    table.add_row(
                        str(a.get("id", ""))[:8],
                        str(a.get("target", a.get("target_type", ""))),
                        Text(str(a.get("risk_level", "-")), style=rc),
                        str(a.get("status", "")),
                    )

        elif self.svc_id == "book_editor":
            projects = await hub_client.proxy_get("book_editor", "projects")
            if projects:
                proj_list = projects.get("projects") if isinstance(projects, dict) else projects
                if isinstance(proj_list, list) and proj_list:
                    await self.mount(Rule())
                    await self.mount(Static("[bold cyan]PROJECTS[/]", classes="section-header"))
                    for proj in proj_list:
                        await self.mount(Static(
                            f"  [bold]{proj.get('name', proj.get('id', '?'))}[/] "
                            f"[dim]{proj.get('status', '')}[/]"
                        ))

        # Embedded approvals for this service
        approvals = await hub_client.proxy_get("approval_hub", "queue")
        if approvals and approvals.get("proposals"):
            bot_names = {
                "financial_reporting": ["financial", "finance"],
                "book_editor": ["book", "editor"],
                "orchestrator": ["orchestrator"],
                "content_pipeline": ["content"],
                "ai_audit": ["audit"],
            }
            names = bot_names.get(self.svc_id, [])
            filtered = [p for p in approvals["proposals"]
                        if any(n in (p.get("bot_name") or "").lower() for n in names)]
            if filtered:
                await self.mount(Rule())
                await self.mount(Static(
                    f"[bold yellow]PENDING APPROVALS ({len(filtered)})[/]",
                    classes="section-header",
                ))
                for p in filtered:
                    await self.mount(Static(
                        f"  [blue]{p.get('entity', '?')}[/] "
                        f"[bold]{p.get('bot_name', '?')}[/] "
                        f"[yellow]pending[/]"
                    ))


# ─── Main App ──────────────────────────────────────────────────

class HubApp(App):
    """Wiggleworm Hub — Terminal UI."""

    TITLE = "WIGGLEWORM HUB"
    CSS = """
    Screen {
        background: #0a0a0a;
    }
    #sidebar {
        width: 28;
        background: #0f0f1a;
        border-right: solid #3a3a5c;
        padding: 1;
    }
    #sidebar .nav-item {
        padding: 0 1;
        margin-bottom: 1;
    }
    #sidebar Tree {
        background: #0f0f1a;
    }
    #main-area {
        background: #0a0a0a;
    }
    .section-header {
        margin-bottom: 1;
    }
    .service-card {
        background: #1a1a2e;
        border: solid #3a3a5c;
        padding: 0 1;
        margin: 0 0 1 0;
    }
    .side-by-side {
        height: auto;
        margin-bottom: 1;
    }
    .side-pane {
        background: #1a1a2e;
        border: solid #3a3a5c;
        padding: 1;
        width: 1fr;
        margin: 0 1 0 0;
    }
    .approval-card {
        background: #1a1a2e;
        border-left: thick yellow;
        padding: 0 1;
        margin: 0 0 1 0;
    }
    .btn-row {
        height: 3;
        margin: 0 0 1 2;
    }
    .btn-row Button {
        margin-right: 1;
    }
    Rule {
        margin: 1 0;
        color: #3a3a5c;
    }
    DataTable {
        background: #1a1a2e;
        margin: 0 0 1 0;
        height: auto;
        max-height: 20;
    }
    Header {
        background: #1a1a2e;
        color: #4488ff;
    }
    Footer {
        background: #1a1a2e;
    }
    #claude-bar {
        height: 3;
        background: #1a1a2e;
        border-top: solid #aa44ff;
        padding: 0 1;
    }
    #claude-bar Input {
        background: #12121f;
        border: solid #3a3a5c;
        width: 1fr;
    }
    #claude-bar Label {
        width: 3;
        color: #aa44ff;
        padding-top: 1;
    }
    #status-bar {
        dock: top;
        height: 1;
        background: #1a1a2e;
        padding: 0 1;
    }
    """

    BINDINGS = [
        Binding("d", "switch_to_dashboard", "Dashboard"),
        Binding("r", "refresh", "Refresh"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self):
        super().__init__()
        self._current_panel = None
        self._refresh_timer: Timer | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("", id="status-bar")
        with Horizontal():
            yield Sidebar(id="sidebar")
            yield ScrollableContainer(id="main-area")
        with Horizontal(id="claude-bar"):
            yield Label(">")
            yield Input(placeholder="Ask Claude...", id="claude-input")
        yield Footer()

    async def on_mount(self) -> None:
        await self._show_dashboard()
        self._refresh_timer = self.set_interval(30, self._auto_refresh)
        await self._update_status_bar()

    async def _update_status_bar(self) -> None:
        data = await hub_client.health()
        up = data.get("up", 0)
        total = data.get("total", 0)
        color = "green" if up == total else ("yellow" if up >= total - 1 else "red")
        bar = self.query_one("#status-bar", Static)
        bar.update(
            f"[{color}]HEALTH: {up}/{total}[/]  "
            f"[dim]{datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}[/]"
        )

    async def _auto_refresh(self) -> None:
        await self._update_status_bar()
        main = self.query_one("#main-area", ScrollableContainer)
        for child in main.children:
            if hasattr(child, "refresh_data"):
                await child.refresh_data()
                break

    def switch_panel(self, panel_id: str) -> None:
        """Called by sidebar navigation."""
        self.run_worker(self._switch_panel_async(panel_id))

    async def _switch_panel_async(self, panel_id: str) -> None:
        if panel_id == "dashboard":
            await self._show_dashboard()
        elif panel_id == "trading_bot":
            await self._show_trading()
        elif panel_id == "approval_hub":
            await self._show_approvals()
        else:
            # Find service info
            svcs = await hub_client.services()
            svc = next((s for s in svcs if s["id"] == panel_id), None)
            name = svc["name"] if svc else panel_id
            await self._show_generic(panel_id, name)

    async def _clear_main(self) -> None:
        main = self.query_one("#main-area", ScrollableContainer)
        await main.remove_children()
        return main

    async def _show_dashboard(self) -> None:
        main = await self._clear_main()
        view = DashboardView()
        await main.mount(view)
        await view.refresh_data()

    async def _show_trading(self) -> None:
        main = await self._clear_main()
        panel = TradingPanel()
        await main.mount(panel)
        await panel.refresh_data()

    async def _show_approvals(self) -> None:
        main = await self._clear_main()
        panel = ApprovalsPanel()
        await main.mount(panel)
        await panel.refresh_data()

    async def _show_generic(self, svc_id: str, name: str) -> None:
        main = await self._clear_main()
        panel = GenericPanel(svc_id, name)
        await main.mount(panel)
        await panel.refresh_data()

    # ─── Actions ───

    def action_switch_to_dashboard(self) -> None:
        self.switch_panel("dashboard")

    def action_refresh(self) -> None:
        self.run_worker(self._auto_refresh())

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "claude-input":
            msg = event.value.strip()
            if not msg:
                return
            event.input.value = ""
            resp = await hub_client.claude(msg)
            self.notify(resp.get("response", "No response"), title="Claude", severity="information")


if __name__ == "__main__":
    app = HubApp()
    app.run()
