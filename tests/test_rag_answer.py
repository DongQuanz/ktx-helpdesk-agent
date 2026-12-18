"""Policy answers, sentence-level citations and verified case boundaries."""

from unittest.mock import Mock

import pytest

from helpdesk import app, guard, kb, rag, reviewer, rules, store
from helpdesk.contracts import Chunk, Review
from helpdesk.llm import LLMError
from tests.fakes import ScriptedLLM, intent, say

GATE = "Gate closes at 23:00 [noi-quy#1]."
QUESTION = "Em rút phòng bây giờ thì được hoàn bao nhiêu?"
CASE_ANSWER = "The estimated refund is 3.360.000đ [ho-so#1]."
SOURCES = [
    Chunk(id="policy#1", title="Withdrawal", text="Policy terms"),
    Chunk(id="ho-so#1", title="Verified order", text="Order details"),
]


@pytest.mark.parametrize("text", [
    "Refund of 3.360.000đ [ho-so#1].",
    "Rate of 70.5% [policy#1] [ho-so#1]!",
    "Eligible [policy#1]?\nCheck your order [ho-so#1].",
    "Eligible [policy#1][ho-so#1]",
    "First [policy#1].Second [policy#1].",
])
def test_cited_sentences(text: str) -> None:
    """Handle numeric separators, adjacent references and sentence boundaries."""
    assert rag.check_citations(text, SOURCES) == []


@pytest.mark.parametrize("text", [
    "",
    "  ...  ",
    "[policy#1].",
    "Only the second sentence has a source. Details [policy#1].",
    "Eligible [policy#1]. Extra claim",
    "Eligible [policy#1]? Extra claim!",
    "Eligible [policy#1]\nExtra claim",
    "Eligible [policy#1] [unknown#9].",
    "Eligible [policy#1] [broken].",
    "Eligible [[policy#1]].",
    "Eligible [policy#1",
    "Eligible [policy#0].",
    "Eligible [policy#1]. [ho-so#1].",
])
def test_invalid_citations(text: str) -> None:
    """Reject orphaned, missing, malformed and unavailable references."""
    assert rag.check_citations(text, SOURCES)


def test_long_malformed_reference() -> None:
    """A malformed prefix cannot hide behind a valid citation at the end."""
    assert rag.check_citations("[" * 50_000 + "Claim [policy#1].", SOURCES)


@pytest.mark.parametrize("draft", [None, "", "Uncited.", "Wrong [unknown#1]."])
def test_correction_replaces_the_entire_draft(make_ctx, draft: str | None) -> None:
    """Retry once and return only the validated second answer."""
    llm = ScriptedLLM(say(draft), say(GATE))
    reply = rag.answer("dong cong", make_ctx(llm))
    assert reply.status == "done" and reply.text == GATE
    assert reply.citations == ["noi-quy#1"]
    first, retry = llm.requests
    assert first == retry[:2]
    assert retry[-2] == {"role": "assistant", "content": draft or ""}
    assert retry[-1]["role"] == "user"


def test_failed_correction_never_reaches_the_student(make_ctx) -> None:
    """Discard both invalid drafts and stop before a third call."""
    llm = ScriptedLLM(say("Missing source."), say("Invalid [fake#1]."), say(GATE))
    reply = rag.answer("dong cong", make_ctx(llm))
    assert len(llm.requests) == 2
    assert (reply.status, reply.text, reply.citations) == ("handoff", "", [])


@pytest.mark.parametrize("question", ["", "   ", "zzzzzz"])
def test_no_sources_skip_generation(question: str, make_ctx) -> None:
    """Never turn the lookup FAQ into a standalone source for an unrelated question."""
    llm = ScriptedLLM(say(GATE))
    reply = rag.answer(question, make_ctx(llm))
    assert (reply.status, reply.text, llm.requests) == ("handoff", "", [])


def test_insufficient_evidence(make_ctx) -> None:
    """Respect an explicit handoff without requesting a fabricated answer."""
    llm = ScriptedLLM(say("HANDOFF"))
    reply = rag.answer("dong cong", make_ctx(llm))
    assert reply.status == "handoff" and not reply.text
    assert len(llm.requests) == 1


def test_verified_sources_are_wrapped(make_ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    """Send policy and case material through the guard and keep first-use order."""
    wrap = Mock(side_effect=lambda text: f"<data>{text}</data>")
    monkeypatch.setattr(guard, "wrap_untrusted", wrap)
    llm = ScriptedLLM(say(CASE_ANSWER + " Rate is 70% [rut-phong#2][ho-so#1]."))
    ctx = make_ctx(llm, "0900000002")
    ctx.order_id = "KT1026"
    reply = rag.answer(QUESTION, ctx)
    assert reply.citations == [rules.CASE_ID, "rut-phong#2"]
    system, prompt = llm.requests[0]
    for chunk in [*rag.search(QUESTION), rules.case_chunk(ctx)]:
        source = f"[{chunk.id}] {chunk.title}\n{chunk.text}"
        wrap.assert_any_call(source)
        assert f"<data>{source}</data>" in prompt["content"]
        assert chunk.text not in system["content"]


@pytest.mark.parametrize("phone, order_id", [
    (None, None), ("0900000002", None), (None, "KT1026"), ("0900000009", "KT1026"),
])
def test_missing_or_mismatched_details(make_ctx, phone: str | None, order_id: str | None) -> None:
    """Use general rules and a cited request for details without leaking another order."""
    llm = ScriptedLLM(say("General rate [rut-phong#2]. Check your details [faq#2]."))
    ctx = make_ctx(llm, phone)
    ctx.order_id = order_id
    ctx.history = [{"role": "assistant", "content": CASE_ANSWER}]
    reply = rag.answer(QUESTION, ctx)
    assert reply.status == "done" and reply.citations == ["rut-phong#2", "faq#2"]
    assert kb.get("faq#2").text in str(llm.requests)
    assert "3.360.000đ" not in str(llm.requests)
    assert rules.CASE_ID not in str(llm.requests)


def test_unverified_case_is_never_citable(make_ctx) -> None:
    """Reject a plausible case citation if ownership was not verified."""
    llm = ScriptedLLM(say(CASE_ANSWER))
    ctx = make_ctx(llm, "0900000009")
    ctx.order_id = "KT1026"
    reply = rag.answer(QUESTION, ctx)
    assert reply.status == "handoff" and not reply.text


def test_policy_follow_up(make_ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the original question after the student supplies their registered phone."""
    monkeypatch.setattr(reviewer, "review", Mock(return_value=Review(ok=True)))
    llm = ScriptedLLM(
        intent("policy_question", order_id="KT1026"),
        say("General rule [rut-phong#2]. Please share your phone [faq#2]."),
        intent("policy_question", phone="0900000002"),
        say(CASE_ANSWER),
    )
    ctx = make_ctx(llm)
    question = f"KT1026 {QUESTION}"
    first = app.handle(question, ctx)
    assert first.status == "done" and "faq#2" in first.citations
    reply = app.handle("0900000002", ctx)
    assert reply.status == "done" and reply.citations == [rules.CASE_ID]
    assert question in str(llm.requests[-1])
    assert ctx.phone not in str(llm.requests[-1])
    assert store.read_state(ctx.state_dir, "refunds.json", []) == []


def test_model_outage_creates_one_ticket(make_ctx) -> None:
    """Let the application turn a model outage into a single staff ticket."""
    llm = Mock(side_effect=[intent("policy_question", phone="0900000002"), LLMError("Offline")])
    ctx = make_ctx(llm)
    reply = app.handle(QUESTION + " 0900000002", ctx)
    assert reply.status == "handoff" and reply.ticket_id
    assert len(store.read_state(ctx.state_dir, "tickets.json", [])) == 1


@pytest.mark.parametrize("previous", [
    "Different customer 0900 000 009",
    "Different order KT-1027",
])
def test_follow_up_does_not_reuse_a_different_case(make_ctx, previous: str) -> None:
    """An identifier alone cannot authorize a question from a different case."""
    llm = ScriptedLLM(say(CASE_ANSWER))
    ctx = make_ctx(llm, "0900000002")
    ctx.order_id = "KT1026"
    ctx.history = [{"role": "user", "content": previous}]
    reply = rag.answer("0900000002", ctx)
    assert reply.status == "handoff" and not llm.requests


@pytest.mark.parametrize("phone", ["0900000002", "+84 900 000 002", "0900.000.002"])
def test_phone_is_omitted_from_answer_prompt(make_ctx, phone: str) -> None:
    """The answer model needs the verified source but not the lookup credential."""
    llm = ScriptedLLM(say(CASE_ANSWER))
    ctx = make_ctx(llm, "0900000002")
    ctx.order_id = "KT1026"
    reply = rag.answer(f"{QUESTION} {phone}", ctx)
    assert reply.status == "done" and phone not in str(llm.requests)


def test_case_without_policy_match(make_ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    """A verified case remains a valid source when search returns no public sections."""
    monkeypatch.setattr(rag, "search", Mock(return_value=[]))
    ctx = make_ctx(ScriptedLLM(say(CASE_ANSWER)), "0900000002")
    ctx.order_id = "KT1026"
    assert rag.answer(QUESTION, ctx).citations == [rules.CASE_ID]


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\x85", "\v", "\f"])
def test_unicode_line_breaks_require_separate_citations(separator: str) -> None:
    """A citation on one line must not cover an uncited claim on another line."""
    first = "First claim [policy#1]"
    assert rag.check_citations(first + separator + "Uncited claim", SOURCES)
    assert not rag.check_citations(first + separator + "Second claim [policy#1]", SOURCES)


@pytest.mark.parametrize("details", [
    "KT1027", "KT-1027", "kt # 1027", "KT\t1027", "KT1026 KT1027",
    "0900000009", "+84 900 000 009", "0900\t000\t009", "0900000002 0900000009",
])
def test_conflicting_identifiers_block_stale_case(make_ctx, details: str) -> None:
    """A missed or ambiguous identifier must not expose the last verified order."""
    llm = ScriptedLLM(say(CASE_ANSWER))
    ctx = make_ctx(llm, "0900000002")
    ctx.order_id = "KT1026"
    ctx.history = [{"role": "user", "content": QUESTION}]
    for question in (details, f"{QUESTION} {details}"):
        reply = rag.answer(question, ctx)
        assert reply.status == "need_info" and reply.citations == ["faq#2"]
        assert not rag.check_citations(reply.text, [kb.get("faq#2")])
        assert "KT1026" not in reply.text and ctx.phone not in reply.text
    assert llm.requests == []


def test_classifier_omits_changed_order(make_ctx) -> None:
    """Exercise the application when classification misses an explicit order change."""
    llm = ScriptedLLM(intent("policy_question"), say(CASE_ANSWER))
    ctx = make_ctx(llm, "0900000002")
    ctx.order_id = "KT1026"
    reply = app.handle(f"KT1027 {QUESTION}", ctx)
    assert reply.status == "need_info"
    assert len(llm.requests) == 1
    assert "3.360.000đ" not in reply.text
    assert store.read_state(ctx.state_dir, "tickets.json", []) == []
    assert store.read_state(ctx.state_dir, "refunds.json", []) == []


@pytest.mark.parametrize("response", [None, object(), say(["unexpected"])])
def test_malformed_model_response_has_one_retry(make_ctx, response: object) -> None:
    """An invalid response shape should never crash the application or loop forever."""
    llm = ScriptedLLM(response)
    reply = rag.answer("dong cong", make_ctx(llm))
    assert len(llm.requests) == 2
    assert reply.status == "handoff" and not reply.text


@pytest.mark.parametrize("field", ["tool_calls", "refusal"])
def test_model_control_messages_are_not_answers(make_ctx, field: str) -> None:
    """Do not pass through a tool request or refusal with otherwise valid citations."""
    response = say(GATE)
    setattr(response, field, ["unexpected"])
    llm = ScriptedLLM(response)
    reply = rag.answer("dong cong", make_ctx(llm))
    assert (reply.status, reply.text, reply.citations) == ("handoff", "", [])
    assert len(llm.requests) == 1


def test_last_uncited_claim_after_many_valid_sentences() -> None:
    """Validate the entire answer even when only the very last sentence is invalid."""
    text = "Claim [policy#1]. " * 10_000 + "Uncited claim."
    assert rag.check_citations(text, SOURCES) == ["Sentence 10001 needs a citation."]
