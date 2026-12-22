"""Lexical index over τ²'s ``policy.md``: verbatim sections with their heading path."""

import json

from support_ops.tau2.data import load_retail_policy
from support_ops.tau2.policy_index import PolicyIndex, split_sections


def test_sections_carry_their_heading_path_and_verbatim_text() -> None:
    sections = split_sections("# Root\nintro\n## A\nalpha\n### B\nbeta\n## C\ngamma\n")

    assert [(s.title, s.text) for s in sections] == [
        ("Root", "intro"),
        ("Root > A", "alpha"),
        ("Root > A > B", "beta"),
        ("Root > C", "gamma"),
    ]


def test_cancellation_question_retrieves_the_cancel_section_verbatim() -> None:
    policy = load_retail_policy()
    index = PolicyIndex.from_markdown(policy)

    top = index.search("Can I cancel my pending order?")[0]

    assert top.title == "Retail agent policy > Cancel pending order"
    assert top.text in policy


def test_exchange_and_payment_questions_hit_their_sections() -> None:
    index = PolicyIndex.from_markdown(load_retail_policy())

    assert index.search("exchange a delivered item")[0].path[-1] == "Exchange delivered order"
    assert index.search("modify payment method gift card")[0].path[-1] == "Modify payment"


def test_no_match_returns_an_explicit_do_not_guess_note() -> None:
    payload = json.loads(PolicyIndex.from_markdown(load_retail_policy()).search_json("zzqx"))

    assert payload["results"] == []
    assert "Do not guess" in payload["note"]
