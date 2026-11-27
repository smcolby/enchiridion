"""Split a free-text note into items without breaking quoted text."""

import re

_PROTECTED = re.compile(r"\([^()]*\)|(?<![A-Za-z])'[^']+'(?![A-Za-z])|\"[^\"]+\"")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?\x01])\s+(?=[A-Z])")
_MASK = re.compile(r"\x00(\d+)\x00")


def note_items(text: str | None) -> list[str]:
    """Split a note into one item per sentence.

    Sentence breaks inside parentheses or quotes are ignored, so quoted listing
    text stays whole.

    Parameters
    ----------
    text : str or None
        A record's ``notes`` field.

    Returns
    -------
    list of str
        Sentences in order, empty when there is no note.

    Examples
    --------
    >>> note_items('Listing says "Steps to the sand. Quiet." Crib on request.')
    ['Listing says "Steps to the sand. Quiet."', 'Crib on request.']
    """
    if not text or not text.strip():
        return []
    spans: list[str] = []

    def protect(match: re.Match[str]) -> str:
        span = match.group(0)
        spans.append(span)

        # A quote that ends on sentence punctuation also ends the sentence
        stop = "\x01" if re.search(r"[.!?]['\")]$", span) else ""
        return f"\x00{len(spans) - 1}\x00{stop}"

    masked = _PROTECTED.sub(protect, text.strip())
    items = []
    for part in _SENTENCE_BREAK.split(masked):
        restored = _MASK.sub(lambda match: spans[int(match.group(1))], part)
        restored = restored.replace("\x01", "").strip()
        if restored:
            items.append(restored)
    return items
