"""
appendix_generator.py — Creates appendices from data sources and test results.

Generates structured appendix sections for injection into the output pipeline.
Supports data appendices, test result appendices, source material listings,
and methodology descriptions with parameter tables.
"""
import html
import json
import logging
from pathlib import Path
from typing import Optional

from output.reference_sheet import _load_references, format_citation

logger = logging.getLogger(__name__)


def generate_data_appendix(
    data_entries: list[dict],
    title: str = "Data Appendix",
) -> dict:
    """Format raw data into structured appendix sections.

    Each entry should be a dict with:
        "label": str — descriptive label for this data block
        "source": str — where the data came from
        "data": dict | list | str — the actual data content
        "notes": str — optional explanatory notes

    Args:
        data_entries: List of data entry dicts.
        title: Title for this appendix section.

    Returns:
        dict with:
            "title": appendix title
            "sections": list of formatted section dicts (heading, content, level)
            "entry_count": number of data entries
    """
    sections = []

    for i, entry in enumerate(data_entries, 1):
        label = entry.get("label", f"Data Set {i}")
        source = entry.get("source", "Unknown source")
        data = entry.get("data", {})
        notes = entry.get("notes", "")

        # Format the data content
        if isinstance(data, dict):
            content_lines = [f"**Source:** {source}", ""]
            for key, value in data.items():
                if isinstance(value, (list, dict)):
                    content_lines.append(f"**{key}:**")
                    content_lines.append(f"```\n{json.dumps(value, indent=2)}\n```")
                else:
                    content_lines.append(f"**{key}:** {value}")
        elif isinstance(data, list):
            content_lines = [f"**Source:** {source}", ""]
            if data and isinstance(data[0], dict):
                # Table-like data: extract headers from first row
                headers = list(data[0].keys())
                content_lines.append("| " + " | ".join(headers) + " |")
                content_lines.append("| " + " | ".join("---" for _ in headers) + " |")
                for row in data:
                    content_lines.append(
                        "| " + " | ".join(str(row.get(h, "")) for h in headers) + " |"
                    )
            else:
                for item in data:
                    content_lines.append(f"- {item}")
        else:
            content_lines = [f"**Source:** {source}", "", str(data)]

        if notes:
            content_lines.extend(["", f"*Note:* {notes}"])

        sections.append({
            "heading": f"{label}",
            "level": 3,
            "content": "\n".join(content_lines),
        })

    logger.info("Generated data appendix '%s' with %d entries", title, len(data_entries))

    return {
        "title": title,
        "sections": sections,
        "entry_count": len(data_entries),
    }


def generate_test_appendix(
    test_results: list[dict],
    title: str = "Test Results",
) -> dict:
    """Format test/validation results into structured appendix sections.

    Each test result should be a dict with:
        "name": str — test name
        "methodology": str — how the test was conducted
        "inputs": dict | str — test inputs
        "outputs": dict | str — test outputs
        "status": "pass" | "fail" | "partial" | "skipped"
        "notes": str — optional notes
        "metrics": dict — optional quantitative metrics

    Args:
        test_results: List of test result dicts.
        title: Title for this appendix section.

    Returns:
        dict with:
            "title": appendix title
            "sections": list of formatted section dicts
            "summary": dict with pass/fail/total counts
    """
    sections = []
    pass_count = 0
    fail_count = 0
    partial_count = 0
    skipped_count = 0

    # Summary section
    for result in test_results:
        status = result.get("status", "unknown").lower()
        if status == "pass":
            pass_count += 1
        elif status == "fail":
            fail_count += 1
        elif status == "partial":
            partial_count += 1
        elif status == "skipped":
            skipped_count += 1

    total = len(test_results)
    summary_lines = [
        f"**Total tests:** {total}",
        f"**Passed:** {pass_count}",
        f"**Failed:** {fail_count}",
    ]
    if partial_count:
        summary_lines.append(f"**Partial:** {partial_count}")
    if skipped_count:
        summary_lines.append(f"**Skipped:** {skipped_count}")

    pass_rate = (pass_count / total * 100) if total > 0 else 0
    summary_lines.append(f"**Pass rate:** {pass_rate:.1f}%")

    sections.append({
        "heading": "Summary",
        "level": 3,
        "content": "\n".join(summary_lines),
    })

    # Individual test sections
    for i, result in enumerate(test_results, 1):
        name = result.get("name", f"Test {i}")
        methodology = result.get("methodology", "Not specified")
        inputs = result.get("inputs", {})
        outputs = result.get("outputs", {})
        status = result.get("status", "unknown").upper()
        notes = result.get("notes", "")
        metrics = result.get("metrics", {})

        status_markers = {
            "PASS": "[PASS]",
            "FAIL": "[FAIL]",
            "PARTIAL": "[PARTIAL]",
            "SKIPPED": "[SKIPPED]",
            "UNKNOWN": "[?]",
        }
        status_marker = status_markers.get(status, f"[{status}]")

        content_lines = [
            f"**Status:** {status_marker}",
            "",
            f"**Methodology:** {methodology}",
            "",
            "**Inputs:**",
        ]

        if isinstance(inputs, dict):
            for key, value in inputs.items():
                content_lines.append(f"  - {key}: {value}")
        else:
            content_lines.append(f"  {inputs}")

        content_lines.extend(["", "**Outputs:**"])
        if isinstance(outputs, dict):
            for key, value in outputs.items():
                content_lines.append(f"  - {key}: {value}")
        else:
            content_lines.append(f"  {outputs}")

        if metrics:
            content_lines.extend(["", "**Metrics:**"])
            for key, value in metrics.items():
                content_lines.append(f"  - {key}: {value}")

        if notes:
            content_lines.extend(["", f"*Notes:* {notes}"])

        sections.append({
            "heading": f"{name} {status_marker}",
            "level": 3,
            "content": "\n".join(content_lines),
        })

    summary = {
        "total": total,
        "passed": pass_count,
        "failed": fail_count,
        "partial": partial_count,
        "skipped": skipped_count,
        "pass_rate": pass_rate,
    }

    logger.info(
        "Generated test appendix '%s': %d tests, %.1f%% pass rate",
        title, total, pass_rate,
    )

    return {
        "title": title,
        "sections": sections,
        "summary": summary,
    }


def generate_source_appendix(
    db_path: Path,
    project_id: int,
    title: str = "Source Materials",
) -> dict:
    """List all references with full citation, summary, and reliability score.

    Args:
        db_path: Path to the project's memory.db.
        project_id: Project ID.
        title: Title for this appendix section.

    Returns:
        dict with:
            "title": appendix title
            "sections": list of formatted section dicts
            "reference_count": total number of references
    """
    references = _load_references(db_path, project_id)

    if not references:
        return {
            "title": title,
            "sections": [{
                "heading": "Sources",
                "level": 3,
                "content": "No source materials recorded for this project.",
            }],
            "reference_count": 0,
        }

    # Sort by citation key
    references.sort(key=lambda r: r.get("citation_key", "").lower())

    sections = []

    # Group by type if available
    by_type: dict[str, list[dict]] = {}
    for ref in references:
        ref_type = ref.get("type", "other").capitalize()
        by_type.setdefault(ref_type, []).append(ref)

    for ref_type, refs in sorted(by_type.items()):
        content_lines = []
        for ref in refs:
            key = ref.get("citation_key", "unknown")
            formatted = format_citation(ref, "apa")
            reliability = ref.get("reliability_score")
            summary = ref.get("summary", "")

            content_lines.append(f"**[{key}]** {formatted}")
            if reliability is not None:
                if reliability >= 80:
                    label = "HIGH"
                elif reliability >= 50:
                    label = "MODERATE"
                else:
                    label = "LOW"
                content_lines.append(f"  Reliability: {reliability}/100 ({label})")
            if summary:
                content_lines.append(f"  Summary: {summary}")
            content_lines.append("")

        sections.append({
            "heading": f"{ref_type} Sources ({len(refs)})",
            "level": 3,
            "content": "\n".join(content_lines),
        })

    logger.info(
        "Generated source appendix '%s': %d references across %d types",
        title, len(references), len(by_type),
    )

    return {
        "title": title,
        "sections": sections,
        "reference_count": len(references),
    }


def generate_methodology_appendix(
    methodology_text: str,
    parameters: Optional[dict] = None,
    title: str = "Methodology",
) -> dict:
    """Format methodology description with optional parameter tables.

    Args:
        methodology_text: Full methodology description text.
        parameters: Optional dict of parameter groups. Each key is a group name,
                    each value is a dict of {param_name: param_value} or a list
                    of {"name": str, "value": str, "description": str} dicts.
        title: Title for this appendix section.

    Returns:
        dict with:
            "title": appendix title
            "sections": list of formatted section dicts
    """
    sections = [{
        "heading": "Methodology Description",
        "level": 3,
        "content": methodology_text,
    }]

    if parameters:
        for group_name, params in parameters.items():
            content_lines = []

            if isinstance(params, dict):
                # Simple key-value parameters
                content_lines.append("| Parameter | Value |")
                content_lines.append("| --- | --- |")
                for name, value in params.items():
                    content_lines.append(f"| {name} | {value} |")
            elif isinstance(params, list):
                # Detailed parameter entries with descriptions
                has_description = any(
                    isinstance(p, dict) and "description" in p for p in params
                )
                if has_description:
                    content_lines.append("| Parameter | Value | Description |")
                    content_lines.append("| --- | --- | --- |")
                    for p in params:
                        if isinstance(p, dict):
                            content_lines.append(
                                f"| {p.get('name', '')} | {p.get('value', '')} "
                                f"| {p.get('description', '')} |"
                            )
                else:
                    content_lines.append("| Parameter | Value |")
                    content_lines.append("| --- | --- |")
                    for p in params:
                        if isinstance(p, dict):
                            content_lines.append(
                                f"| {p.get('name', '')} | {p.get('value', '')} |"
                            )
                        else:
                            content_lines.append(f"| {p} | - |")

            sections.append({
                "heading": group_name,
                "level": 3,
                "content": "\n".join(content_lines),
            })

    logger.info(
        "Generated methodology appendix '%s' with %d parameter groups",
        title, len(parameters) if parameters else 0,
    )

    return {
        "title": title,
        "sections": sections,
    }


def compile_appendices(appendix_sections: list[dict]) -> list[dict]:
    """Combine multiple appendix sections into a single ordered list.

    Each appendix is lettered (Appendix A, B, C...) and its internal sections
    are numbered within. The combined list is suitable for direct injection
    into the output pipeline's content_sections.

    Args:
        appendix_sections: List of appendix dicts, each with "title" and "sections" keys.

    Returns:
        List of content_section dicts (heading, level, content) ready for the output pipeline.
    """
    combined = []
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"

    for i, appendix in enumerate(appendix_sections):
        letter = letters[i] if i < len(letters) else f"A{i - 25}"
        title = appendix.get("title", f"Appendix {letter}")

        # Appendix header
        combined.append({
            "heading": f"Appendix {letter}: {title}",
            "level": 2,
            "content": "",
        })

        # Sub-sections
        for section in appendix.get("sections", []):
            combined.append({
                "heading": section.get("heading", ""),
                "level": max(section.get("level", 3), 3),  # At least level 3 under appendix
                "content": section.get("content", ""),
            })

    logger.info("Compiled %d appendices into %d total sections", len(appendix_sections), len(combined))

    return combined
