"""
Scientific Pre-Processor — Convert Plain Text to Proper Scientific Formatting
==============================================================================
The AI writes formulas and symbols in plain text:
    "phi = (1+√5)/2", "R² = 0.934", "c_4D = 1.625c", "10^120"

This module detects these patterns and converts them to the markup format
that scientific_format.py can render into proper DOCX (with real
superscripts/subscripts) and HTML (with <sup>/<sub> tags).

Conversion pipeline:
    AI plain text → scientific_preprocessor → scientific_format → DOCX/HTML

Patterns detected:
    - Greek letter names: phi, alpha, psi, omega, etc. → \\phi, \\alpha...
    - Superscripts: R², c³, 10^120, x^2, etc. → ^{2}, ^{120}
    - Subscripts: c_4D, T_melt, F_5, H_2O, etc. → _{4D}, _{melt}
    - Common formulas: E=mc², V−E+F=2, etc.
    - Scientific notation: 1.7×10⁸, 10^-34, etc.
    - Degree symbols: 70.53°, 120°
"""

import logging
import re

logger = logging.getLogger(__name__)

# ══════════════════════════════════════════════════════════════════════════════
# GREEK LETTER DETECTION
# ══════════════════════════════════════════════════════════════════════════════

# Only match standalone Greek letter names (not inside words)
# e.g., "phi governs" → "\\phi governs", but "telephone" → unchanged
GREEK_WORDS = {
    "alpha", "beta", "gamma", "delta", "epsilon", "theta", "lambda",
    "mu", "pi", "sigma", "omega", "psi", "phi", "rho", "tau", "eta",
    "kappa", "nu", "xi", "zeta",
    # Uppercase
    "Delta", "Sigma", "Omega", "Pi", "Gamma", "Lambda", "Phi", "Psi",
}

# Words that contain Greek names but aren't Greek letters
GREEK_FALSE_POSITIVES = {
    "philosophy", "philanthropic", "alpha-", "alphabet", "deltas",
    "sigma-", "pipeline", "municipal", "multiple", "ethernet",
    "epitome", "episode", "epidemic", "telephone", "pious",
    "pinnacle", "pianist", "pirate", "pioneer", "opinion",
    "rhoades", "taurus", "plateau", "metaphysics",
}

_GREEK_PATTERN = re.compile(
    r'\b(' + '|'.join(re.escape(g) for g in sorted(GREEK_WORDS, key=len, reverse=True)) + r')\b'
)


def _replace_greek(text: str) -> str:
    """Replace standalone Greek letter names with \\name markup."""
    def _check(m):
        word = m.group(1)
        # Check surrounding context for false positives
        start = max(0, m.start() - 5)
        end = min(len(text), m.end() + 10)
        context = text[start:end].lower()

        for fp in GREEK_FALSE_POSITIVES:
            if fp in context:
                return word  # Don't replace

        return f"\\{word}"

    return _GREEK_PATTERN.sub(_check, text)


# ══════════════════════════════════════════════════════════════════════════════
# SUPERSCRIPT / SUBSCRIPT DETECTION
# ══════════════════════════════════════════════════════════════════════════════

# Unicode superscript chars that should become proper formatting
_UNICODE_SUPER_MAP = {
    "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6",
    "⁷": "7", "⁸": "8", "⁹": "9", "⁰": "0", "¹": "1",
    "⁺": "+", "⁻": "-", "ⁿ": "n",
}

_UNICODE_SUB_MAP = {
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4",
    "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
    "₊": "+", "₋": "-",
}

# Patterns for explicit caret/underscore notation: x^2, x^{2n}, c_4D, T_{melt}
_CARET_SUPER = re.compile(r'(\w)\^(\{[^}]+\}|\w+)')
_UNDERSCORE_SUB = re.compile(r'(\w)_(\{[^}]+\}|[A-Za-z0-9]+)')

# Pattern for scientific notation: 10^120, 10^-34, 10^{120}
_SCI_NOTATION = re.compile(r'(\d+)\^([+-]?\d+)')

# Common formulas with Unicode superscripts: R², E=mc², N²
_UNICODE_SUPER_PATTERN = re.compile(r'([A-Za-z])([²³⁴⁵⁶⁷⁸⁹⁰¹⁺⁻ⁿ]+)')

# Common formulas with Unicode subscripts
_UNICODE_SUB_PATTERN = re.compile(r'([A-Za-z])([₀₁₂₃₄₅₆₇₈₉₊₋]+)')


def _normalize_superscripts(text: str) -> str:
    """Convert various superscript notations to ^{content} markup."""
    # Unicode superscripts → ^{n}
    def _replace_unicode_super(m):
        base = m.group(1)
        chars = m.group(2)
        converted = "".join(_UNICODE_SUPER_MAP.get(c, c) for c in chars)
        return f"{base}^{{{converted}}}"

    text = _UNICODE_SUPER_PATTERN.sub(_replace_unicode_super, text)

    # Scientific notation: 10^120 → 10^{120}
    def _replace_sci(m):
        base = m.group(1)
        exp = m.group(2)
        return f"{base}^{{{exp}}}"

    text = _SCI_NOTATION.sub(_replace_sci, text)

    # Caret notation without braces: x^2 → x^{2} (but skip ^{already})
    def _replace_caret(m):
        base = m.group(1)
        content = m.group(2)
        if content.startswith("{"):
            return m.group(0)  # Already in braces
        return f"{base}^{{{content}}}"

    text = _CARET_SUPER.sub(_replace_caret, text)

    return text


def _normalize_subscripts(text: str) -> str:
    """Convert various subscript notations to _{content} markup."""
    # Unicode subscripts → _{n}
    def _replace_unicode_sub(m):
        base = m.group(1)
        chars = m.group(2)
        converted = "".join(_UNICODE_SUB_MAP.get(c, c) for c in chars)
        return f"{base}_{{{converted}}}"

    text = _UNICODE_SUB_PATTERN.sub(_replace_unicode_sub, text)

    # Common scientific subscript patterns (only specific known patterns
    # to avoid breaking normal text with underscores)
    known_subscripts = [
        (r'\bc_(\d[A-Z])\b', r'c_{\1}'),       # c_4D, c_2D, c_3D
        (r'\bF_(\d+)\b', r'F_{\1}'),            # F_5, F_6
        (r'\bT_(melt|max|min|c)\b', r'T_{\1}'), # T_melt, T_max
        (r'\bE_(coh|kin|pot)\b', r'E_{\1}'),     # E_coh, E_kin
        (r'\bN_(\d+)\b', r'N_{\1}'),             # N_3, N_2
        (r'\bC_(\d+)\b', r'C_{\1}'),             # C_60
        (r'\br_(base|max)\b', r'r_{\1}'),        # r_base, r_max
        (r'\bk_(eff|B)\b', r'k_{\1}'),           # k_eff, k_B
        (r'\bI_(max)\b', r'I_{\1}'),             # I_max
        (r'\bH_(\d)O\b', r'H_{\1}O'),            # H_2O
        (r'\bCO_(\d)\b', r'CO_{\1}'),            # CO_2
        (r'\bAu_?(\d+)\b', r'Au_{\1}'),          # Au55, Au_55
        (r'\bFe_?(\d+)\b', r'Fe_{\1}'),          # Fe clusters
        (r'\bΩ_(k)\b', r'Ω_{\1}'),               # Ω_k
    ]

    for pattern, replacement in known_subscripts:
        text = re.sub(pattern, replacement, text)

    return text


# ══════════════════════════════════════════════════════════════════════════════
# COMMON FORMULA PATTERNS
# ══════════════════════════════════════════════════════════════════════════════

def _normalize_common_formulas(text: str) -> str:
    """Detect and format common scientific formulas."""
    # Degree symbol normalization
    text = re.sub(r'(\d+\.?\d*)\s*degrees?\b', r'\1°', text)

    # Plus-minus: +/- or ± normalization
    text = re.sub(r'\+/-', '±', text)

    # Multiplication sign in scientific context: 1.7 x 10, 2 × 3
    text = re.sub(r'(\d)\s*[xX]\s*(10\^)', r'\1×\2', text)

    # R-squared formatting
    text = re.sub(r'R\^2\b', 'R^{2}', text)
    text = re.sub(r'R²\b', 'R^{2}', text)  # Already handled above but belt-and-suspenders

    return text


# ══════════════════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════

def preprocess_scientific(text: str, enable_greek: bool = True,
                          enable_super: bool = True,
                          enable_sub: bool = True,
                          enable_formulas: bool = True) -> str:
    """Full scientific pre-processing pipeline.

    Converts plain-text scientific notation to markup format that
    scientific_format.py can render into DOCX and HTML.

    Args:
        text: Raw text from AI writer
        enable_greek: Convert Greek letter names to \\name markup
        enable_super: Normalize superscript notation to ^{content}
        enable_sub: Normalize subscript notation to _{content}
        enable_formulas: Detect and format common formulas

    Returns:
        Text with scientific markup applied
    """
    if enable_formulas:
        text = _normalize_common_formulas(text)
    if enable_super:
        text = _normalize_superscripts(text)
    if enable_sub:
        text = _normalize_subscripts(text)
    if enable_greek:
        text = _replace_greek(text)

    return text
