from support_ops.observability.attributes import (
    PAYLOAD_ATTRS,
    Attr,
    ResourceAttr,
    SpanName,
    agent_span_name,
    llm_span_name,
    tool_span_name,
)

# Label keys must not look like content, identifiers, money or secrets. Full payloads go
# only through the OpenInference ``input.value`` / ``output.value`` keys.
_FORBIDDEN_KEY_FRAGMENTS = (
    "call_id",
    "customer_id",
    "order_id",
    "item_id",
    "case_ref",
    "action_id",
    "approval_id",
    "amount",
    "idempotency",
    "provider_reference",
    "message",
    "prompt_text",
    "content",
    "query",
    "instruction",
    "response",
    "arguments",
    "raw_arg",
    "result_metadata",
    "url",
    "header",
    "api_key",
    "stack",
)


def test_label_attribute_keys_are_unique_and_never_carry_content() -> None:
    keys = [member.value for member in Attr] + [member.value for member in ResourceAttr]
    assert len(keys) == len(set(keys))
    payload_keys = {member.value for member in PAYLOAD_ATTRS}
    assert payload_keys == {"input.value", "output.value"}
    for key in set(keys) - payload_keys:
        assert not any(fragment in key for fragment in _FORBIDDEN_KEY_FRAGMENTS), key


def test_tool_call_id_is_not_an_exported_key() -> None:
    assert "support.tool.call_id" not in {member.value for member in Attr}


def test_span_names_are_closed_forms() -> None:
    assert agent_span_name("supervisor") == "agent.supervisor"
    assert llm_span_name("catalog_pricing") == "llm.catalog_pricing"
    assert tool_span_name("search_policy") == "tool.search_policy"
    assert tool_span_name(None) == "tool.unknown"
    assert {name.value for name in SpanName} >= {"tau2.turn", "policy.search"}
