"""Post-process ASR transcript for dental domain.

Fixes:
- FDI tooth numbers: "3,5" → "3.5" (квадрант.зуб notation)
- Common ASR misrecognitions in dental context
"""

import re
import logging

logger = logging.getLogger(__name__)


def postprocess_dental_transcript(text: str) -> str:
    """Apply dental-specific post-processing to ASR transcript.

    Main fix: Whisper writes "зубы 3,5,3,7" when the doctor says
    "зубы три пять, три семь" (meaning teeth 3.5 and 3.7 in FDI notation).

    Returns corrected transcript.
    """
    original = text
    text = _fix_fdi_comma_to_dot(text)
    text = _fix_common_dental_terms(text)

    if text != original:
        logger.info("Transcript post-processed: %d chars changed",
                     sum(a != b for a, b in zip(original, text)))

    return text


def _fix_fdi_comma_to_dot(text: str) -> str:
    """Fix FDI numbers: "3,5" → "3.5" in dental context.

    Rules:
    - Pattern: single digit (1-4), comma, single digit (1-8)
      where first digit is quadrant (1-4) and second is tooth (1-8)
    - Only fix when preceded by dental context words OR when
       multiple such patterns appear in sequence (e.g., "3,5,3,7")

    Examples:
      "зубы 3,5,3,7"       → "зубы 3.5, 3.7"
      "зубах 1,7,1,6,2,5"  → "зубах 1.7, 1.6, 2.5"
      "зубы 2,8,3,8"       → "зубы 2.8, 3.8"
      "22 января 1926"      → "22 января 1926" (не трогать)
      "через 3,5 часа"      → нужен контекст зубов
    """
    # Dental context words that precede FDI numbers
    # зуб covers: зуб, зуба, зубе, зубов, зубы, зубах, зубами
    dental_context = (
        r'(?:зуб[аеовыёих]*|'
        r'позици[иях]+|'
        r'област[иях]+|'
        r'имплантаци[иях]+|'
        r'реставраци[иях]+|'
        r'удалени[еяюийм]+|'
        r'коронк[иау]+|'
        r'мост[аоуе]*|'
        r'виниры?|'
        r'вкладк[иау]*)'
    )

    # Pattern: dental_context_word + space + sequence of "digit,digit" pairs
    # e.g., "зубы 3,5,3,7" or "зубах 1,7,1,6,2,5,2,7"
    def replace_fdi_sequence(match):
        prefix = match.group(1)  # dental context word
        numbers = match.group(2)  # "3,5,3,7" or "1,7"

        # Split into pairs: "3,5,3,7" → ["3,5", "3,7"]
        # Pattern: quadrant(1-4),tooth(1-8)
        fixed_parts = []
        remaining = numbers
        while remaining:
            pair_match = re.match(r'([1-4]),([1-8])', remaining)
            if pair_match:
                q, t = pair_match.group(1), pair_match.group(2)
                fixed_parts.append(f"{q}.{t}")
                remaining = remaining[len(pair_match.group(0)):]
                # Skip separator (comma or space) between pairs
                if remaining.startswith(','):
                    remaining = remaining[1:]
                elif remaining.startswith(', '):
                    remaining = remaining[2:]
            else:
                # Not a valid FDI pair — keep as is
                if remaining:
                    fixed_parts.append(remaining)
                break

        return prefix + " " + ", ".join(fixed_parts)

    # Apply: "зубы 3,5,3,7" → "зубы 3.5, 3.7"
    pattern = rf'({dental_context})\s+((?:[1-4],[1-8],?)+)'
    text = re.sub(pattern, replace_fdi_sequence, text, flags=re.IGNORECASE)

    return text


def _fix_common_dental_terms(text: str) -> str:
    """Fix common ASR misrecognitions in dental terminology."""
    replacements = {
        "кореозн": "кариозн",      # "кореозный" → "кариозный"
        "кореоз": "кариоз",        # "кореоз" → "кариоз"
        "пульпид": "пульпит",      # "пульпид" → "пульпит"
        "перидонтит": "периодонтит",
    }

    for wrong, correct in replacements.items():
        text = re.sub(re.escape(wrong), correct, text, flags=re.IGNORECASE)

    return text


# ── FDI conversion utilities ───────────────────────────────────────────


def fdi_dot_to_int(fdi_str: str) -> int:
    """Convert dot notation to integer: "3.5" → 35, "1.7" → 17."""
    if "." in fdi_str:
        parts = fdi_str.split(".")
        return int(parts[0]) * 10 + int(parts[1])
    return int(fdi_str)


def fdi_int_to_dot(fdi_int: int) -> str:
    """Convert integer to dot notation: 35 → "3.5", 17 → "1.7"."""
    quadrant = fdi_int // 10
    tooth = fdi_int % 10
    return f"{quadrant}.{tooth}"
