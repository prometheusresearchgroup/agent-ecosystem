"""
routers/output.py — Export and publish endpoints.

Handles DOCX export, export history, and publishing to entity folders
with optional handoff to the Content Pipeline (port 8098).
"""
import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, BackgroundTasks
from pydantic import BaseModel, Field

from db.session import get_master_conn, get_project_conn, PROJECTS_DIR

logger = logging.getLogger("we.routers.output")

router = APIRouter()

# Entity output directories — where published content lands
try:
    from config import ENTITY_PATHS, get_output_dir
except ImportError:
    ENTITY_PATHS = {
        "wiggleworm": {"root": Path("/root/rhetroiluso/Wiggle Worm Media/Wiggle Worm Media")},
        "dengjen": {"root": Path("/root/rhetroiluso/Wiggle Worm Media/DengJen")},
        "lizard_brain": {"root": Path("/root/rhetroiluso/Wiggle Worm Media/Lizard Brain")},
        "basement_productions": {"root": Path("/root/rhetroiluso/Wiggle Worm Media/Basement Productions")},
        "project_prometheus": {"root": Path("/root/rhetroiluso/project_prometheus")},
    }

    def get_output_dir(entity: str, project_type: str, project_slug: str) -> Path:
        cfg = ENTITY_PATHS.get(entity)
        if not cfg:
            raise ValueError(f"Unknown entity: {entity}")
        return Path(cfg["root"]) / "published" / project_type / project_slug


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_project(project_id: int) -> dict:
    """Fetch project from master DB or raise 404."""
    conn = get_master_conn()
    row = conn.execute(
        "SELECT * FROM projects WHERE id = ?", (project_id,)
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(404, f"Project {project_id} not found")
    return dict(row)


# ── Models ────────────────────────────────────────────────────────────────────

class ExportRequest(BaseModel):
    title: Optional[str] = Field(None, description="Override title for the export")
    style: str = Field("article", description="Output style: article or research")
    include_references: bool = Field(True, description="Include bibliography")


class PublishRequest(BaseModel):
    subfolder: Optional[str] = Field(
        None,
        description="Subfolder under entity path (e.g., 'reports/2026')",
    )
    submit_to_content_pipeline: bool = Field(
        False,
        description="Also submit to Content Pipeline (port 8098) for publication",
    )
    content_pipeline_tags: list[str] = Field(
        default_factory=list,
        description="Tags for Content Pipeline submission",
    )


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/projects/{project_id}/output/export")
def export_project(
    project_id: int,
    body: ExportRequest,
    background_tasks: BackgroundTasks,
):
    """Export the current project state as a DOCX file.

    Generates a Word document from the project's sections and stores it
    in the project's exports/ directory.
    """
    project = _get_project(project_id)
    slug = project["slug"]
    pconn = get_project_conn(slug)
    now = _now()

    # Gather sections
    sections = pconn.execute(
        "SELECT heading, level, content FROM sections ORDER BY order_index"
    ).fetchall()

    if not sections:
        pconn.close()
        raise HTTPException(
            400,
            "No sections to export. Write some content first.",
        )

    # Gather references if requested
    references = []
    if body.include_references:
        ref_rows = pconn.execute(
            "SELECT * FROM references_ ORDER BY citation_key"
        ).fetchall()
        references = [dict(r) for r in ref_rows]

    # Build content sections list
    content_sections = []
    for s in sections:
        content_sections.append({
            "heading": s["heading"],
            "level": s["level"] or 2,
            "content": s["content"] or "",
        })

    title = body.title or project["name"]
    stage = project.get("pipeline_stage", "unknown")

    # Generate DOCX
    try:
        from docx import Document
        from docx.shared import Pt
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        doc = Document()

        # Title
        p = doc.add_heading(title, level=0)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER

        # Metadata
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(
            f"Entity: {project['entity']}  |  "
            f"Type: {project['project_type']}  |  "
            f"Stage: {stage}"
        )
        run.font.size = Pt(10)

        doc.add_paragraph()  # spacer

        # Sections
        total_words = 0
        for cs in content_sections:
            if cs["heading"]:
                doc.add_heading(cs["heading"], level=min(cs["level"], 4))
            if cs["content"]:
                doc.add_paragraph(cs["content"])
                total_words += len(cs["content"].split())

        # References
        if references:
            doc.add_heading("References", level=1)
            for ref in references:
                authors = json.loads(ref.get("authors_json", "[]"))
                author_str = ", ".join(authors) if authors else "Unknown"
                year = ref.get("year", "n.d.")
                ref_title = ref.get("title", "Untitled")
                url = ref.get("url", "")
                line = f"{author_str} ({year}). {ref_title}."
                if url:
                    line += f" {url}"
                doc.add_paragraph(line)

        # Save
        export_dir = PROJECTS_DIR / slug / "exports"
        export_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        filename = f"{slug}_{stage}_{timestamp}.docx"
        export_path = export_dir / filename
        doc.save(str(export_path))

        # Record in project DB
        pconn.execute(
            """INSERT INTO exports (stage, format, file_path, metadata_json, created_at)
               VALUES (?, 'docx', ?, ?, ?)""",
            (
                stage,
                str(export_path),
                json.dumps({
                    "title": title,
                    "style": body.style,
                    "sections": len(content_sections),
                    "references": len(references),
                    "word_count": total_words,
                }),
                now,
            ),
        )
        pconn.commit()
        pconn.close()

        logger.info(
            "Exported project %d (%s) stage=%s -> %s (%d words)",
            project_id, slug, stage, export_path, total_words,
        )

        return {
            "project_id": project_id,
            "export_path": str(export_path),
            "filename": filename,
            "stage": stage,
            "sections": len(content_sections),
            "references": len(references),
            "word_count": total_words,
            "created_at": now,
        }

    except ImportError:
        pconn.close()
        raise HTTPException(
            500,
            "python-docx is not installed. Install it with: pip install python-docx",
        )
    except Exception as e:
        pconn.close()
        logger.error("Export failed for project %d: %s", project_id, e)
        raise HTTPException(500, f"Export failed: {e}")


@router.get("/projects/{project_id}/output/exports")
def list_exports(project_id: int):
    """List all stage exports for a project."""
    project = _get_project(project_id)
    pconn = get_project_conn(project["slug"])

    rows = pconn.execute(
        "SELECT * FROM exports ORDER BY created_at DESC"
    ).fetchall()
    pconn.close()

    exports = []
    for r in rows:
        export = dict(r)
        # Parse metadata
        try:
            export["metadata"] = json.loads(export.pop("metadata_json", "{}"))
        except (json.JSONDecodeError, TypeError):
            export["metadata"] = {}
        # Check if file still exists
        export["file_exists"] = Path(export.get("file_path", "")).exists()
        exports.append(export)

    return {
        "project_id": project_id,
        "total": len(exports),
        "exports": exports,
    }


@router.post("/projects/{project_id}/output/publish")
def publish_project(
    project_id: int,
    body: PublishRequest,
    background_tasks: BackgroundTasks,
):
    """Publish final output to the entity folder.

    Copies the most recent export to the entity's output directory and
    optionally submits to the Content Pipeline (port 8098).
    """
    project = _get_project(project_id)
    slug = project["slug"]
    entity = project["entity"]

    if entity not in ENTITY_PATHS:
        raise HTTPException(
            400,
            f"Unknown entity '{entity}'. Cannot determine publish destination.",
        )

    # Find the most recent export
    pconn = get_project_conn(slug)
    latest = pconn.execute(
        "SELECT * FROM exports ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    pconn.close()

    if not latest:
        raise HTTPException(
            400,
            "No exports found. Export the project first via "
            f"POST /projects/{project_id}/output/export",
        )

    source_path = Path(latest["file_path"])
    if not source_path.exists():
        raise HTTPException(
            404,
            f"Export file not found at {source_path}. Re-export first.",
        )

    # Determine destination using config-aware path resolution
    if body.subfolder:
        entity_cfg = ENTITY_PATHS[entity]
        entity_root = Path(entity_cfg["root"]) if isinstance(entity_cfg, dict) else entity_cfg
        dest_dir = entity_root / body.subfolder
    else:
        dest_dir = get_output_dir(entity, project["project_type"], slug)

    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / source_path.name

    # Copy file
    shutil.copy2(source_path, dest_path)
    logger.info(
        "Published project %d (%s) to %s",
        project_id, slug, dest_path,
    )

    result = {
        "project_id": project_id,
        "source": str(source_path),
        "destination": str(dest_path),
        "entity": entity,
        "published_at": _now(),
    }

    # Optionally submit to Content Pipeline
    if body.submit_to_content_pipeline:
        background_tasks.add_task(
            _submit_to_content_pipeline,
            project, str(dest_path), body.content_pipeline_tags,
        )
        result["content_pipeline_submitted"] = True

    return result


def _submit_to_content_pipeline(
    project: dict,
    file_path: str,
    tags: list[str],
):
    """Background task: submit published content to Content Pipeline (8098)."""
    try:
        import requests
        resp = requests.post(
            "http://localhost:8098/content",
            json={
                "title": project["name"],
                "entity": project["entity"],
                "content_type": project["project_type"],
                "source_service": "writing_engine",
                "file_path": file_path,
                "tags": tags,
                "metadata": {
                    "project_id": project["id"],
                    "slug": project["slug"],
                },
            },
            timeout=10,
        )
        if resp.ok:
            logger.info(
                "Submitted project %d to Content Pipeline: %s",
                project["id"], resp.json(),
            )
        else:
            logger.warning(
                "Content Pipeline rejected project %d: %s %s",
                project["id"], resp.status_code, resp.text[:200],
            )
    except Exception as e:
        logger.warning(
            "Failed to submit project %d to Content Pipeline: %s",
            project["id"], e,
        )
