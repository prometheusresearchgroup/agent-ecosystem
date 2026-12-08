"""
scientific_format.py — Scientific symbol and formatting support.

Handles rendering of Greek letters, mathematical symbols, superscripts, subscripts,
equation blocks, tables, and figure references for both HTML and DOCX output.
"""
import html
import logging
import re
from typing import Optional

logger = logging.getLogger(__name__)

# ── Symbol Maps ──────────────────────────────────────────────────────────────

SYMBOL_MAP = {
    "alpha": "\u03b1", "beta": "\u03b2", "gamma": "\u03b3", "delta": "\u03b4", "epsilon": "\u03b5",
    "theta": "\u03b8", "lambda": "\u03bb", "mu": "\u03bc", "pi": "\u03c0", "sigma": "\u03c3",
    "omega": "\u03c9", "Delta": "\u0394", "Sigma": "\u03a3", "Omega": "\u03a9", "Pi": "\u03a0",
    "sqrt": "\u221a", "inf": "\u221e", "approx": "\u2248", "neq": "\u2260", "leq": "\u2264", "geq": "\u2265",
    "pm": "\u00b1", "times": "\u00d7", "div": "\u00f7", "deg": "\u00b0", "micro": "\u00b5",
    "hbar": "\u210f", "nabla": "\u2207", "partial": "\u2202", "integral": "\u222b",
    "sum": "\u2211", "prod": "\u220f", "forall": "\u2200", "exists": "\u2203",
    "in": "\u2208", "notin": "\u2209", "subset": "\u2282", "superset": "\u2283",
    "rightarrow": "\u2192", "leftarrow": "\u2190", "leftrightarrow": "\u2194",
    "Angstrom": "\u00c5", "ohm": "\u03a9",
}

HTML_ENTITY_MAP = {
    "alpha": "&alpha;", "beta": "&beta;", "gamma": "&gamma;", "delta": "&delta;", "epsilon": "&epsilon;",
    "theta": "&theta;", "lambda": "&lambda;", "mu": "&mu;", "pi": "&pi;", "sigma": "&sigma;",
    "omega": "&omega;", "Delta": "&Delta;", "Sigma": "&Sigma;", "Omega": "&Omega;", "Pi": "&Pi;",
    "sqrt": "&radic;", "inf": "&infin;", "approx": "&asymp;", "neq": "&ne;", "leq": "&le;", "geq": "&ge;",
    "pm": "&plusmn;", "times": "&times;", "div": "&divide;", "deg": "&deg;", "micro": "&micro;",
    "hbar": "&#8463;", "nabla": "&nabla;", "partial": "&part;", "integral": "&int;",
    "sum": "&sum;", "prod": "&prod;", "forall": "&forall;", "exists": "&exist;",
    "in": "&isin;", "notin": "&notin;", "subset": "&sub;", "superset": "&sup;",
    "rightarrow": "&rarr;", "leftarrow": "&larr;", "leftrightarrow": "&harr;",
    "Angstrom": "&#197;", "ohm": "&Omega;",
}

# Build pattern that matches longest names first to avoid partial matches
_SORTED_NAMES = sorted(SYMBOL_MAP.keys(), key=len, reverse=True)
_SYMBOL_PATTERN = re.compile(r"\\(" + "|".join(re.escape(n) for n in _SORTED_NAMES) + r")")

# Superscript/subscript patterns: ^{content} and _{content}
_SUPER_PATTERN = re.compile(r"\^\{([^}]+)\}")
_SUB_PATTERN = re.compile(r"_\{([^}]+)\}")

# Equation block: $$...$$ or \[ ... \]
_EQUATION_BLOCK_PATTERN = re.compile(r"(?:\$\$(.*?)\$\$|\\\[(.*?)\\\])", re.DOTALL)

# Figure counter (module-level state, reset per document via format_for_html/format_for_docx)
_equation_counter = 0


def render_symbols(text: str) -> str:
    """Replace \\symbol_name patterns with Unicode characters.

    E.g., "\\alpha particle" becomes "\u03b1 particle"
    """
    def _replace(m):
        name = m.group(1)
        return SYMBOL_MAP.get(name, m.group(0))

    return _SYMBOL_PATTERN.sub(_replace, text)


def render_superscript(text: str) -> tuple[str, list[dict]]:
    """Convert ^{content} to proper format.

    Returns:
        (processed_text, positions) where positions is a list of
        {"start": int, "end": int, "content": str} for DOCX super runs.
    """
    positions = []
    offset = 0

    def _replace(m):
        nonlocal offset
        content = m.group(1)
        start_in_original = m.start()
        # After previous replacements, the position shifts
        adjusted_start = start_in_original - offset
        # The replacement is just the content (no ^{})
        replacement = content
        offset += len(m.group(0)) - len(replacement)
        positions.append({
            "start": adjusted_start,
            "end": adjusted_start + len(replacement),
            "content": content,
            "type": "superscript",
        })
        return replacement

    result = _SUPER_PATTERN.sub(_replace, text)
    return result, positions


def render_subscript(text: str) -> tuple[str, list[dict]]:
    """Convert _{content} to proper format.

    Returns:
        (processed_text, positions) where positions is a list of
        {"start": int, "end": int, "content": str} for DOCX sub runs.
    """
    positions = []
    offset = 0

    def _replace(m):
        nonlocal offset
        content = m.group(1)
        start_in_original = m.start()
        adjusted_start = start_in_original - offset
        replacement = content
        offset += len(m.group(0)) - len(replacement)
        positions.append({
            "start": adjusted_start,
            "end": adjusted_start + len(replacement),
            "content": content,
            "type": "subscript",
        })
        return replacement

    result = _SUB_PATTERN.sub(_replace, text)
    return result, positions


def render_equation_block(equation_text: str, number: Optional[int] = None) -> str:
    """Format a standalone equation with proper spacing and numbering.

    Args:
        equation_text: The raw equation text (may contain \\symbol_name, ^{}, _{} markers).
        number: Optional equation number. If None, auto-incremented.

    Returns:
        Formatted equation string with Unicode symbols rendered.
    """
    global _equation_counter
    if number is None:
        _equation_counter += 1
        number = _equation_counter

    rendered = render_symbols(equation_text.strip())
    # Replace ^{} and _{} with simple Unicode superscript/subscript where possible
    rendered = _SUPER_PATTERN.sub(lambda m: _unicode_superscript(m.group(1)), rendered)
    rendered = _SUB_PATTERN.sub(lambda m: _unicode_subscript(m.group(1)), rendered)

    return f"    ({number})  {rendered}"


def _unicode_superscript(text: str) -> str:
    """Convert text to Unicode superscript characters where possible."""
    _sup_map = {
        "0": "\u2070", "1": "\u00b9", "2": "\u00b2", "3": "\u00b3",
        "4": "\u2074", "5": "\u2075", "6": "\u2076", "7": "\u2077",
        "8": "\u2078", "9": "\u2079", "+": "\u207a", "-": "\u207b",
        "=": "\u207c", "(": "\u207d", ")": "\u207e", "n": "\u207f",
        "i": "\u2071",
    }
    return "".join(_sup_map.get(c, c) for c in text)


def _unicode_subscript(text: str) -> str:
    """Convert text to Unicode subscript characters where possible."""
    _sub_map = {
        "0": "\u2080", "1": "\u2081", "2": "\u2082", "3": "\u2083",
        "4": "\u2084", "5": "\u2085", "6": "\u2086", "7": "\u2087",
        "8": "\u2088", "9": "\u2089", "+": "\u208a", "-": "\u208b",
        "=": "\u208c", "(": "\u208d", ")": "\u208e",
        "a": "\u2090", "e": "\u2091", "o": "\u2092", "x": "\u2093",
    }
    return "".join(_sub_map.get(c, c) for c in text)


def format_for_html(text: str) -> str:
    """Apply all scientific rendering for HTML output.

    Converts \\symbol_name to HTML entities, ^{} to <sup>, _{} to <sub>.
    Equation blocks ($$...$$ or \\[...\\]) become styled divs.
    """
    # Escape HTML first (before we insert HTML tags)
    result = html.escape(text, quote=False)

    # Unescape our special markers that got escaped
    # \\symbol -> was escaped to \\symbol, restore backslash patterns
    # html.escape doesn't touch backslashes, so our patterns survive

    # Render symbols as HTML entities
    def _replace_symbol(m):
        name = m.group(1)
        return HTML_ENTITY_MAP.get(name, SYMBOL_MAP.get(name, m.group(0)))

    result = _SYMBOL_PATTERN.sub(_replace_symbol, result)

    # Equation blocks
    eq_num = [0]

    def _replace_equation(m):
        eq_num[0] += 1
        content = m.group(1) or m.group(2)
        content = _SYMBOL_PATTERN.sub(_replace_symbol, content.strip())
        content = _SUPER_PATTERN.sub(r"<sup>\1</sup>", content)
        content = _SUB_PATTERN.sub(r"<sub>\1</sub>", content)
        return (
            f'<div class="equation" style="text-align:center;margin:1.2em 0;'
            f'font-family:serif;font-size:1.1em">'
            f'<span class="eq-body">{content}</span>'
            f'<span class="eq-number" style="float:right;color:#666">({eq_num[0]})</span>'
            f'</div>'
        )

    result = _EQUATION_BLOCK_PATTERN.sub(_replace_equation, result)

    # Superscript and subscript (inline)
    result = _SUPER_PATTERN.sub(r"<sup>\1</sup>", result)
    result = _SUB_PATTERN.sub(r"<sub>\1</sub>", result)

    return result


def format_for_docx(text: str) -> list[dict]:
    """Apply all scientific rendering for DOCX output.

    Returns a list of runs, each with:
        {"text": str, "bold": bool, "italic": bool, "superscript": bool, "subscript": bool}
    """
    # First render symbols to Unicode
    rendered = render_symbols(text)

    runs = []
    pos = 0

    # Find all super/subscript markers
    markers = []
    for m in _SUPER_PATTERN.finditer(rendered):
        markers.append(("superscript", m.start(), m.end(), m.group(1)))
    for m in _SUB_PATTERN.finditer(rendered):
        markers.append(("subscript", m.start(), m.end(), m.group(1)))

    # Sort by position
    markers.sort(key=lambda x: x[1])

    for fmt_type, start, end, content in markers:
        # Add any text before this marker as a normal run
        if start > pos:
            normal_text = rendered[pos:start]
            if normal_text:
                runs.append({
                    "text": normal_text,
                    "bold": False,
                    "italic": False,
                    "superscript": False,
                    "subscript": False,
                })
        # Add the formatted run
        runs.append({
            "text": content,
            "bold": False,
            "italic": False,
            "superscript": fmt_type == "superscript",
            "subscript": fmt_type == "subscript",
        })
        pos = end

    # Add remaining text
    if pos < len(rendered):
        remaining = rendered[pos:]
        if remaining:
            runs.append({
                "text": remaining,
                "bold": False,
                "italic": False,
                "superscript": False,
                "subscript": False,
            })

    # If no markers were found, return the whole text as one run
    if not runs:
        runs.append({
            "text": rendered,
            "bold": False,
            "italic": False,
            "superscript": False,
            "subscript": False,
        })

    return runs


def format_table(headers: list[str], rows: list[list[str]], caption: str = "") -> dict:
    """Create a formatted data table.

    Args:
        headers: Column header labels.
        rows: List of rows, each a list of cell values.
        caption: Optional table caption.

    Returns:
        dict with "html" (HTML table string) and "docx" (structured dict for python-docx).
    """
    # ── HTML table ────────────────────────────────────────────────────────────
    html_parts = []
    if caption:
        html_parts.append(
            f'<figure class="table-figure" style="margin:1.5em 0">'
            f'<figcaption style="font-weight:bold;margin-bottom:0.5em;font-size:0.9em">'
            f'{html.escape(caption)}</figcaption>'
        )

    html_parts.append(
        '<table style="border-collapse:collapse;width:100%;font-size:0.9em;'
        'border:1px solid #ddd;margin:0.5em 0">'
    )

    # Header row
    html_parts.append("<thead><tr>")
    for h in headers:
        html_parts.append(
            f'<th style="border:1px solid #ddd;padding:8px 12px;background:#f5f5f5;'
            f'text-align:left;font-weight:bold">{html.escape(str(h))}</th>'
        )
    html_parts.append("</tr></thead>")

    # Body rows
    html_parts.append("<tbody>")
    for i, row in enumerate(rows):
        bg = "background:#fafafa;" if i % 2 == 0 else ""
        html_parts.append(f"<tr style=\"{bg}\">")
        for cell in row:
            cell_text = format_for_html(str(cell)) if cell is not None else ""
            html_parts.append(
                f'<td style="border:1px solid #ddd;padding:6px 12px">{cell_text}</td>'
            )
        html_parts.append("</tr>")
    html_parts.append("</tbody></table>")

    if caption:
        html_parts.append("</figure>")

    # ── DOCX structure ────────────────────────────────────────────────────────
    docx_struct = {
        "caption": caption,
        "headers": headers,
        "rows": rows,
        "col_count": len(headers),
        "row_count": len(rows),
    }

    return {
        "html": "\n".join(html_parts),
        "docx": docx_struct,
    }


def format_figure_reference(figure_id: int, caption: str) -> dict:
    """Standard "Figure N: caption" formatting.

    Args:
        figure_id: Figure number.
        caption: Figure caption text.

    Returns:
        dict with "html" and "text" formatted versions.
    """
    escaped_caption = html.escape(caption)
    return {
        "html": (
            f'<div class="figure-ref" style="text-align:center;margin:1em 0;'
            f'font-size:0.9em;color:#555">'
            f'<strong>Figure {figure_id}:</strong> {escaped_caption}</div>'
        ),
        "text": f"Figure {figure_id}: {caption}",
    }


def reset_equation_counter():
    """Reset the equation counter (call at start of each document)."""
    global _equation_counter
    _equation_counter = 0
