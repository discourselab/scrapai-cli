"""Field processors for custom extraction.

Processors transform extracted values (strip whitespace, cast types, apply regex, etc.).
Each processor is a pure function registered in the PROCESSORS dict.
"""

import html
import re
import logging
from typing import Any, List, Dict, Optional
from datetime import datetime
from bs4 import BeautifulSoup
from dateutil import parser as dateutil_parser

try:
    import dateparser as _dateparser
except ImportError:
    _dateparser = None

logger = logging.getLogger(__name__)


def strip_processor(value: Any, **kwargs) -> Any:
    """Remove leading/trailing whitespace from string values."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return [v.strip() if isinstance(v, str) else v for v in value]
    return value


def replace_processor(value: Any, old: str, new: str, **kwargs) -> Any:
    """Replace substring in string values.

    Args:
        value: Input value
        old: Substring to replace
        new: Replacement string
    """
    if isinstance(value, str):
        return value.replace(old, new)
    if isinstance(value, list):
        return [v.replace(old, new) if isinstance(v, str) else v for v in value]
    return value


def regex_processor(value: Any, pattern: str, group: int = 1, **kwargs) -> Any:
    """Extract substring using regex pattern.

    Args:
        value: Input value
        pattern: Regex pattern to match
        group: Capture group to extract (default: 1)
    """
    if not isinstance(value, str):
        return value

    try:
        match = re.search(pattern, value)
        if match:
            return match.group(group)
    except (re.error, IndexError) as e:
        logger.warning(f"Regex processor failed: {e}")

    return value


def cast_processor(value: Any, to: str, **kwargs) -> Any:
    """Cast value to specified type.

    Args:
        value: Input value
        to: Target type ("int", "float", "bool", "str")

    Returns None if casting fails.
    """
    if value is None or value == "":
        return None

    try:
        if to == "int":
            return int(value)
        elif to == "float":
            return float(value)
        elif to == "bool":
            if isinstance(value, str):
                return value.lower() in ("true", "1", "yes", "on")
            return bool(value)
        elif to == "str":
            return str(value)
        else:
            logger.warning(f"Unknown cast type: {to}")
            return value
    except (ValueError, TypeError) as e:
        logger.warning(f"Cast to {to} failed for value '{value}': {e}")
        return None


def join_processor(value: Any, separator: str = " ", **kwargs) -> Any:
    """Join list values into a string.

    Args:
        value: Input value (must be list)
        separator: String to join with (default: " ")
    """
    if isinstance(value, list):
        # Convert all items to strings first
        str_values = [str(v) for v in value if v is not None]
        return separator.join(str_values)
    return value


def default_processor(value: Any, default: Any, **kwargs) -> Any:
    """Return default value if input is None or empty.

    Args:
        value: Input value
        default: Value to return if input is None/empty
    """
    if value is None or value == "" or value == []:
        return default
    return value


def lowercase_processor(value: Any, **kwargs) -> Any:
    """Convert string values to lowercase."""
    if isinstance(value, str):
        return value.lower()
    if isinstance(value, list):
        return [v.lower() if isinstance(v, str) else v for v in value]
    return value


def parse_datetime_processor(
    value: Any,
    format: Optional[str] = None,
    languages: Optional[List[str]] = None,
    **kwargs,
) -> Any:
    """Parse datetime string into datetime object.

    Resolution order:
      1. If `format` is given, use strptime (explicit wins).
      2. Else try dateparser (handles relative dates, 200+ languages, fuzzy text).
      3. Else fall back to dateutil.

    Args:
        value: Input datetime string
        format: Optional strptime format string
        languages: Optional language hints for dateparser (e.g. ["en", "de"])

    Returns datetime object or None if parsing fails.
    """
    if not isinstance(value, str) or not value:
        return None

    value = value.strip()
    if not value:
        return None

    if format:
        try:
            return datetime.strptime(value, format)
        except (ValueError, TypeError) as e:
            logger.warning(
                f"Failed to parse datetime '{value}' with format '{format}': {e}"
            )
            return None

    if _dateparser is not None:
        try:
            # DATE_ORDER="MDY" matches dateutil's default interpretation of
            # ambiguous numeric dates (e.g. "01/02/2024" -> Jan 2), so adopting
            # dateparser does not silently change dates parsed by existing
            # spiders. Pass explicit `format` to override per-spider when needed.
            parsed = _dateparser.parse(
                value, languages=languages, settings={"DATE_ORDER": "MDY"}
            )
            if parsed is not None:
                return parsed
        except Exception as e:
            logger.debug(
                f"dateparser failed on '{value}': {e}; falling back to dateutil"
            )

    try:
        return dateutil_parser.parse(value)
    except (ValueError, TypeError, dateutil_parser.ParserError) as e:
        logger.warning(f"Failed to parse datetime '{value}': {e}")
        return None


# Elements that start a new line when HTML is flattened to text.
_BLOCK_TAGS = (
    "p div li ul ol dl dt dd tr table blockquote pre section article header "
    "footer figure figcaption h1 h2 h3 h4 h5 h6 hr"
).split()


def html_to_text_processor(value: Any, **kwargs) -> Any:
    """Strip HTML tags and decode entities (e.g. WordPress `content.rendered`).

    Block elements and <br> become line breaks; runs of whitespace within a
    line collapse to one space and empty lines are dropped.
    """
    if isinstance(value, list):
        return [html_to_text_processor(v) for v in value]
    if not isinstance(value, str):
        return value
    if "<" in value:
        soup = BeautifulSoup(value, "lxml")
        for tag in soup(["script", "style", "noscript", "template"]):
            tag.decompose()
        for br in soup.find_all("br"):
            br.replace_with("\n")
        for tag in soup.find_all(_BLOCK_TAGS):
            tag.insert_before("\n")
            tag.insert_after("\n")
        for cell in soup.find_all(["td", "th"]):  # a table row stays one line
            cell.insert_before(" ")
            cell.insert_after(" ")
        text = soup.get_text()
    else:
        text = html.unescape(value)
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


# Registry of all processors
PROCESSORS: Dict[str, callable] = {
    "strip": strip_processor,
    "replace": replace_processor,
    "regex": regex_processor,
    "cast": cast_processor,
    "join": join_processor,
    "default": default_processor,
    "lowercase": lowercase_processor,
    "parse_datetime": parse_datetime_processor,
    "html_to_text": html_to_text_processor,
}


def apply_processors(value: Any, processor_configs: List[Dict[str, Any]]) -> Any:
    """Apply a chain of processors to a value.

    Args:
        value: Input value
        processor_configs: List of processor configs (e.g., [{"type": "strip"}, {"type": "cast", "to": "int"}])

    Returns:
        Transformed value after applying all processors in sequence.
    """
    result = value

    for config in processor_configs:
        processor_type = config.get("type")
        if not processor_type:
            logger.warning("Processor config missing 'type' field")
            continue

        processor_func = PROCESSORS.get(processor_type)
        if not processor_func:
            logger.warning(f"Unknown processor type: {processor_type}")
            continue

        # Pass all config params to processor (except 'type')
        params = {k: v for k, v in config.items() if k != "type"}
        result = processor_func(result, **params)

    return result
