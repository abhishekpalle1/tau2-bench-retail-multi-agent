"""Deterministic in-memory index of τ²-bench's retail ``policy.md``.

The policy is split into sections at Markdown headings. ``search`` ranks sections by
IDF-weighted token overlap (heading matches weigh more) and returns them verbatim with
their heading paths, so answers can cite exact rules. No embeddings, no network.
"""

import json
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

DEFAULT_TOP_K = 3
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_WORD_RE = re.compile(r"[a-z0-9]+")
_STEM_LENGTH = 5
_HEADING_WEIGHT = 3.0
# fmt: off
_STOPWORDS = frozenset((
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "has",
    "have", "how", "i", "if", "in", "is", "it", "its", "me", "my", "of", "on", "or", "the",
    "their", "them", "there", "they", "this", "to", "was", "what", "when", "where", "which",
    "who", "will", "with", "you", "your",
))
# fmt: on


def _stems(text: str) -> list[str]:
    return [
        word[:_STEM_LENGTH] for word in _WORD_RE.findall(text.lower()) if word not in _STOPWORDS
    ]


@dataclass(frozen=True, slots=True)
class PolicySection:
    path: tuple[str, ...]
    text: str

    @property
    def title(self) -> str:
        return " > ".join(self.path)


def split_sections(markdown: str) -> tuple[PolicySection, ...]:
    sections: list[PolicySection] = []
    stack: list[tuple[int, str]] = []
    lines: list[str] = []

    def flush() -> None:
        body = "\n".join(lines).strip()
        if stack and body:
            sections.append(PolicySection(tuple(title for _, title in stack), body))

    for line in markdown.splitlines():
        match = _HEADING_RE.match(line)
        if match is None:
            lines.append(line)
            continue
        flush()
        lines = []
        level = len(match.group(1))
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, match.group(2)))
    flush()
    return tuple(sections)


class PolicyIndex:
    def __init__(self, sections: Sequence[PolicySection]) -> None:
        self.sections = tuple(sections)
        self._body = [Counter(_stems(section.text)) for section in self.sections]
        self._heading = [set(_stems(" ".join(section.path))) for section in self.sections]
        total = len(self.sections)
        frequency: Counter[str] = Counter()
        for body, heading in zip(self._body, self._heading, strict=True):
            frequency.update(set(body) | heading)
        self._idf = {stem: math.log(1 + total / count) for stem, count in frequency.items()}

    @classmethod
    def from_markdown(cls, markdown: str) -> "PolicyIndex":
        return cls(split_sections(markdown))

    def search(self, query: str, top_k: int = DEFAULT_TOP_K) -> list[PolicySection]:
        terms = set(_stems(query))
        scored: list[tuple[float, int]] = []
        for position, (body, heading) in enumerate(zip(self._body, self._heading, strict=True)):
            score = sum(
                self._idf.get(term, 0.0)
                * ((_HEADING_WEIGHT if term in heading else 0.0) + math.log1p(body[term]))
                for term in terms
            )
            if score > 0:
                scored.append((score, position))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [self.sections[position] for _, position in scored[:top_k]]

    def search_json(self, query: str, top_k: int = DEFAULT_TOP_K) -> str:
        return render_results(self.search(query, top_k))


def render_results(results: Sequence[PolicySection]) -> str:
    return json.dumps(
        {
            "results": [{"section": result.title, "text": result.text} for result in results],
            "note": None if results else "No matching policy section. Do not guess a rule.",
        }
    )
