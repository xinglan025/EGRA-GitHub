import json
import subprocess
from pathlib import Path

import httpx
import pytest


def test_provider_module_is_available():
    from importlib.util import find_spec
    assert find_spec("egra_core.agent_provider") is not None


@pytest.fixture
def api(monkeypatch):
    from egra_core import agent_provider
    for name in ("EGRA_AGENT_MODE", "EGRA_AGENT_MODEL", "DEEPSEEK_API_KEY", "ZAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return agent_provider


KEY = "stub-only-test-key"
MESSAGES = [{"role": "system", "content": "Return JSON.\nUse the case."}, {"role": "user", "content": "Case data."}]


def deepseek(api, monkeypatch):
    monkeypatch.setenv("EGRA_AGENT_MODE", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    return api.get_provider()


def test_explicit_mode_and_credentials(api, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    assert api.get_provider() is None
    monkeypatch.setenv("EGRA_AGENT_MODE", "offline")
    assert api.get_provider() is None
    monkeypatch.setenv("EGRA_AGENT_MODE", "unknown")
    with pytest.raises(api.ProviderConfigError):
        api.get_provider()
    monkeypatch.setenv("EGRA_AGENT_MODE", "deepseek")
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    with pytest.raises(api.ProviderConfigError, match="DEEPSEEK_API_KEY"):
        api.get_provider()


def envelope(content, reason="stop", **fields):
    return {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": reason}], **fields}


def test_deepseek_request_and_per_response_receipt(api, monkeypatch):
    monkeypatch.setenv("EGRA_AGENT_MODEL", "custom-test-model")
    provider = deepseek(api, monkeypatch)
    replies = iter(("one", "two"))
    def post(url, **kw):
        assert url == "https://api.deepseek.com/chat/completions"
        assert kw["headers"]["Authorization"] == "Bearer " + KEY
        assert kw["timeout"].read > 0
        assert kw["json"] == {"model": "custom-test-model", "messages": MESSAGES, "stream": False,
                              "response_format": {"type": "json_object"}, "max_tokens": 4096,
                              "temperature": 0, "top_p": 1.0, "thinking": {"type": "disabled"}}
        return httpx.Response(200, json=envelope('{"value": 2}', id=next(replies), model="served-version",
                                                  usage={"completion_tokens": 6}))
    monkeypatch.setattr(httpx, "post", post)
    first, second = provider.complete(MESSAGES), provider.complete(MESSAGES)
    assert first == {"value": 2} and json.dumps(first) == '{"value": 2}'
    assert first.receipt == {"channel": "deepseek", "requested_model": "custom-test-model",
                             "response_model": "served-version", "response_id": "one",
                             "usage": {"completion_tokens": 6}}
    assert second.receipt["response_id"] == "two"
    assert KEY not in repr(provider)


@pytest.mark.parametrize("skill", ["formulation", "reconciliation"])
def test_glm_and_deepseek_send_identical_skill_messages_and_schema(api, monkeypatch, skill):
    from egra_core.agent_skills import prepare_skill, skill_messages
    from test_agent_skills import reconciliation
    run, event, candidates, _ = reconciliation()
    messages = skill_messages(skill, prepare_skill(skill, run, event, candidates))
    submitted = []
    def post(url, **kwargs):
        request = kwargs["json"]
        submitted.append((url, request))
        assert kwargs["headers"]["Authorization"] == "Bearer " + KEY
        return httpx.Response(200, json=envelope('{"decision":"test"}', id="remote-id", model=request["model"]))
    monkeypatch.setattr(httpx, "post", post)
    deepseek(api, monkeypatch).complete(messages)
    monkeypatch.setenv("EGRA_AGENT_MODE", "glm")
    with pytest.raises(api.ProviderConfigError, match="ZAI_API_KEY"):
        api.get_provider()
    monkeypatch.setenv("ZAI_API_KEY", KEY)
    response = api.get_provider().complete(messages)
    (first_url, first_request), (second_url, second_request) = submitted
    assert first_url == "https://api.deepseek.com/chat/completions"
    assert second_url == "https://api.z.ai/api/paas/v4/chat/completions"
    assert second_request["model"] == "glm-5.3"
    assert first_request["messages"] == messages == second_request["messages"]
    assert "thinking" not in second_request
    assert "temperature" not in second_request and "top_p" not in second_request
    assert second_request["response_format"] == first_request["response_format"]
    assert second_request["max_tokens"] == 4096
    assert response.receipt == {"channel": "glm", "requested_model": "glm-5.3", "response_id": "remote-id",
                                "response_model": "glm-5.3", "usage": {}}


@pytest.mark.parametrize(("content","reason"), [('[]', "stop"), ('{}{}', "stop"), ('', "stop"),
                                                ('{"v":NaN}', "stop"), ('{"v":1,"v":2}', "stop"),
                                                ('{}', "length"), ('{}', "content_filter")])
def test_invalid_assistant_output_is_rejected(api, monkeypatch, content, reason):
    provider = deepseek(api, monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **kw: httpx.Response(200, json=envelope(content, reason, id="r1")))
    with pytest.raises(api.ProviderOutputError) as failure:
        provider.complete(MESSAGES)
    assert failure.value.receipt["response_id"] == "r1"


@pytest.mark.parametrize("reply", [httpx.Response(401, text=KEY), httpx.Response(429, text=KEY),
                                   httpx.Response(200, text=KEY), httpx.Response(200, json={"choices": []}),
                                   httpx.ConnectError(KEY)])
def test_provider_failures_are_safe_and_never_silently_retried(api, monkeypatch, reply):
    provider = deepseek(api, monkeypatch)
    calls = []
    def post(*args, **kwargs):
        calls.append(1)
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(api.ProviderRequestError) as failure:
        provider.complete(MESSAGES)
    assert KEY not in str(failure.value) and len(calls) == 1


def codex_reply(text, extra_items=()):
    events = [{"type": "thread.started", "thread_id": "test-thread"}, {"type": "turn.started"}]
    for item in [*extra_items, {"type": "agent_message", "text": text}]:
        events.append({"type": "item.completed", "item": item})
    events.append({"type": "turn.completed", "usage": {"output_tokens": 9}})
    return "\n".join(json.dumps(event) for event in events)


def test_codex_explicit_single_turn_and_temp_workspace(api, monkeypatch):
    monkeypatch.setenv("EGRA_AGENT_MODE", "codex-cli")
    monkeypatch.setenv("EGRA_AGENT_MODEL", "gpt-test")
    monkeypatch.setenv("CODEX_THREAD_ID", "not-the-new-thread")
    monkeypatch.setattr(api.shutil, "which", lambda name: "/codex")
    def execute(cmd, **kw):
        assert cmd[:2] == ["/codex", "--no-daemon"]
        assert "exec" in cmd and "--ephemeral" in cmd and "--ignore-user-config" in cmd
        assert cmd[cmd.index("--sandbox") + 1] == "read-only"
        assert cmd[cmd.index("--model") + 1] == "gpt-test"
        assert 'model_reasoning_effort="low"' in cmd
        assert kw["input"] == MESSAGES[1]["content"].encode() and "CODEX_THREAD_ID" not in kw["env"]
        assert Path(kw["cwd"]).resolve() != Path.cwd().resolve()
        assert (Path(kw["cwd"]) / "instructions.txt").read_bytes() == MESSAGES[0]["content"].encode()
        return subprocess.CompletedProcess(cmd, 0, codex_reply('{"ok":true}'), "")
    monkeypatch.setattr(subprocess, "run", execute)
    result = api.get_provider().complete(MESSAGES)
    assert result == {"ok": True}
    assert result.receipt["requested_model"] == "gpt-test"
    assert result.receipt["thread_id"] == "test-thread"
    assert result.receipt["usage"] == {"output_tokens": 9}


def test_codex_rejects_tool_actions_and_incomplete_turns(api, monkeypatch):
    monkeypatch.setenv("EGRA_AGENT_MODE", "codex-cli")
    monkeypatch.setattr(api.shutil, "which", lambda name: "/codex")
    two_turns = codex_reply("{}") + "\n" + codex_reply("{}")
    for reply in (codex_reply("{}", [{"type": "command_execution"}]), '{"type":"turn.started"}', two_turns):
        monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess([], 0, reply, ""))
        with pytest.raises(api.ProviderRequestError):
            api.get_provider().complete(MESSAGES)
