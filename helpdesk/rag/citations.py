"""Validate inline source references in plain-text policy answers."""

import re

from helpdesk.contracts import Chunk

CITATION = re.compile(r"\[([a-z0-9-]+#[0-9]+)\]")
# A dot between digits belongs to a number such as 3.360.000.
# Include the line and paragraph separators recognized by str.splitlines().
BOUNDARY = re.compile(r"[!?…。！？\n-\r\x1c-\x1e\x85\u2028\u2029]+|(?<!\d)\.|\.(?!\d)")


def citation_ids(text: str) -> list[str]:
    """Return distinct citation IDs in the order they appear."""
    return list(dict.fromkeys(CITATION.findall(text)))


def check_citations(text: str, chunks: list[Chunk]) -> list[str]:
    """Report uncited sentences, malformed references and unavailable sources."""
    allowed = {chunk.id for chunk in chunks}
    errors = []
    sentences = [part.strip() for part in BOUNDARY.split(text) if part.strip()]
    if not sentences:
        return ["The answer is empty."]

    for number, sentence in enumerate(sentences, start=1):
        references = citation_ids(sentence)
        content = CITATION.sub("", sentence)
        if "[" in content or "]" in content:
            errors.append(f"Sentence {number} has a malformed citation.")
        elif not references:
            errors.append(f"Sentence {number} needs a citation.")
        elif not any(char.isalnum() for char in content):
            errors.append(f"Sentence {number} contains only citations.")
        elif not allowed.issuperset(references):
            errors.append(f"Sentence {number} cites an unavailable source.")
    return errors
