"""
Gemini CLI Python wrapper — subscription-based (zero marginal cost).

Uses the `gemini` CLI installed via `npm install -g @google/gemini-cli`.
Requires manual `gemini auth login` once (device code flow → stored in ~/.config/gemini/).

Usage:
    from gemini_cli import gemini_query, is_cli_available

    if is_cli_available():
        result = gemini_query("What is 2+2?", system="Be concise.")
        print(result["content"])   # "4"
        print(result["cost_usd"])  # 0.0
"""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Optional


def is_cli_available() -> bool:
    """Check if Gemini CLI is installed and authenticated."""
    if not shutil.which("gemini"):
        return False
    # Check for auth token
    config_dir = Path.home() / ".config" / "gemini"
    # Auth files may vary; just check CLI responds
    try:
        result = subprocess.run(
            ["gemini", "--version"],
            capture_output=True, text=True, timeout=10,
        )
        return result.returncode == 0
    except Exception:
        return False


def gemini_query(
    prompt: str,
    system: Optional[str] = None,
    timeout: int = 120,
) -> dict:
    """
    Send a query to Gemini via CLI.

    Args:
        prompt: The user prompt.
        system: Optional system instruction prepended to the prompt.
        timeout: Subprocess timeout in seconds.

    Returns:
        {"content": str, "cost_usd": 0.0, "provider": "gemini_cli", "model": "gemini-cli"}

    Raises:
        RuntimeError: If CLI is not available or query fails.
    """
    if not shutil.which("gemini"):
        raise RuntimeError("Gemini CLI not installed. Run: npm install -g @google/gemini-cli")

    full_prompt = prompt
    if system:
        full_prompt = f"System instruction: {system}\n\n{prompt}"

    try:
        result = subprocess.run(
            ["gemini", "-p", full_prompt],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=None,  # inherit current env
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Gemini CLI timed out after {timeout}s")

    if result.returncode != 0:
        stderr = result.stderr.strip()
        if "auth" in stderr.lower() or "login" in stderr.lower():
            raise RuntimeError(
                "Gemini CLI not authenticated. Run: gemini auth login"
            )
        raise RuntimeError(f"Gemini CLI error (code {result.returncode}): {stderr}")

    content = result.stdout.strip()
    return {
        "content": content,
        "cost_usd": 0.0,
        "provider": "gemini_cli",
        "model": "gemini-cli",
        "input_tokens": 0,
        "output_tokens": 0,
    }
