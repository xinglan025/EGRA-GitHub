"""Explicit text-only model transports for the synthetic requirement workflow."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import httpx


class ProviderError(RuntimeError):
    def __init__(self, message, receipt=None):
        super().__init__(message)
        self.receipt = receipt or {}


class ProviderConfigError(ProviderError):
    """The explicitly selected provider is unavailable or misconfigured."""


class ProviderRequestError(ProviderError):
    """The transport or provider failed to deliver a complete model response."""


class ProviderOutputError(ProviderError):
    """A model responded but its answer is unusable as a JSON object."""


class Completion(dict):
    """An ordinary JSON payload with transport metadata scoped to this invocation."""

    def __init__(self, payload, receipt):
        super().__init__(payload)
        self.receipt = receipt


def _unique_fields(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError("duplicate key")
        record[key] = value
    return record


def _unsupported_constant(value):
    raise ValueError("non-finite number")


def _completion(content, receipt):
    try:
        if not isinstance(content, str):
            raise ValueError("missing text")
        payload = json.loads(content, object_pairs_hook=_unique_fields, parse_constant=_unsupported_constant)
        if not isinstance(payload, dict):
            raise ValueError("non-object root")
        # The decoder also accepts numeric exponents outside Python's finite float range.
        json.dumps(payload, allow_nan=False)
    except (ValueError, RecursionError):
        raise ProviderOutputError("The model did not return a complete, unambiguous JSON object.", receipt) from None
    return Completion(payload, receipt)


def _usage(raw_usage):
    if not isinstance(raw_usage, dict):
        return {}
    return {key: raw_usage[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens", "input_tokens",
                                           "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
            if type(raw_usage.get(key)) is int and raw_usage[key] >= 0}


class ChatCompletionProvider:
    def __init__(self, key, model):
        self._key = key
        self.model = model

    def complete(self, messages):
        body = {"model": self.model, "messages": messages, "stream": False,
                "response_format": {"type": "json_object"}, "max_tokens": 4096, **self.sampling}
        try:
            response = httpx.post(self.endpoint, json=body,
                                  headers={"Authorization": "Bearer " + self._key},
                                  timeout=httpx.Timeout(90, connect=10), follow_redirects=False)
        except httpx.RequestError:
            raise ProviderRequestError(f"{self.label} did not return a response within the network request.") from None
        if response.status_code != 200:
            raise ProviderRequestError(f"{self.label} rejected the request (HTTP {response.status_code}).")
        try:
            data = response.json()
            choice = data["choices"][0]
            message = choice["message"]
            if not isinstance(message, dict) or message.get("role") != "assistant":
                raise ValueError("invalid message")
        except (KeyError, IndexError, TypeError, ValueError, RecursionError):
            raise ProviderRequestError(f"{self.label} returned an invalid chat-completion response.") from None
        receipt = {"channel": self.name, "requested_model": self.model, "usage": _usage(data.get("usage"))}
        for source, target in (("id", "response_id"), ("model", "response_model")):
            if isinstance(data.get(source), str):
                receipt[target] = data[source]
        if choice.get("finish_reason") != "stop":
            raise ProviderOutputError(f"{self.label} did not finish a complete JSON answer.", receipt)
        return _completion(message.get("content"), receipt)


class DeepSeekProvider(ChatCompletionProvider):
    name, label = "deepseek", "DeepSeek"
    endpoint = "https://api.deepseek.com/chat/completions"
    sampling = {"temperature": 0, "top_p": 1.0, "thinking": {"type": "disabled"}}
    key_env, default_model = "DEEPSEEK_API_KEY", "deepseek-v4-pro"


class GLMProvider(ChatCompletionProvider):
    name, label = "glm", "Z.ai"
    endpoint = "https://api.z.ai/api/paas/v4/chat/completions"
    # The cross-model experiment specifies shared skills and tools. GLM-5.3 uses its native reasoning mode.
    sampling = {}
    key_env, default_model = "ZAI_API_KEY", "glm-5.3"


def _cli_answer(output, model):
    receipt = {"channel": "codex-cli", "requested_model": model}
    answers = []
    started = False
    completed = False
    try:
        for line in output.splitlines():
            event = json.loads(line)
            kind = event["type"]
            if kind == "thread.started":
                if "thread_id" in receipt:
                    raise ProviderRequestError("Codex returned multiple threads for one request.", receipt)
                receipt["thread_id"] = event["thread_id"]
            elif kind == "turn.started":
                if started:
                    raise ProviderRequestError("Codex returned multiple turns for one request.", receipt)
                started = True
            elif kind == "turn.completed":
                if not started or completed:
                    raise ProviderRequestError("Codex returned an unexpected turn boundary.", receipt)
                completed = True
                receipt["usage"] = _usage(event.get("usage"))
            elif kind in ("item.started", "item.updated", "item.completed"):
                item = event["item"]
                if item["type"] not in ("reasoning", "agent_message"):
                    raise ProviderRequestError("Codex attempted a tool action during a text-only request.", receipt)
                if kind == "item.completed" and item["type"] == "agent_message":
                    answers.append(item["text"])
            elif kind in ("error", "turn.failed"):
                raise ProviderRequestError("Codex could not complete the model turn.", receipt)
    except (ValueError, KeyError, TypeError):
        raise ProviderRequestError("Codex returned an invalid event stream.", receipt) from None
    if not completed or not answers:
        raise ProviderRequestError("Codex did not complete the model turn.", receipt)
    return _completion(answers[-1], receipt)


class CodexCLIProvider:
    name = "codex-cli"

    def __init__(self, executable, model):
        self._executable = executable
        self.model = model

    def complete(self, messages):
        # Codex owns its login. Start a standalone text-only turn, outside the project.
        # No API token is read by this provider and no existing chat is resumed.
        with TemporaryDirectory(prefix="egra-agent-") as directory:
            system = [item["content"] for item in messages if item["role"] == "system"]
            instructions = Path(directory) / "instructions.txt"
            instructions.write_text("\n\n".join(system), encoding="utf-8", newline="")
            settings = {"model_instructions_file": str(instructions), "project_doc_max_bytes": 0,
                        "model_reasoning_effort": "low",
                        "web_search": "disabled", "skills.include_instructions": False,
                        "tools.update_plan.enabled": False}
            cmd = [self._executable, "--no-daemon", "-a", "never", "exec", "--ephemeral", "--skip-git-repo-check",
                   "--ignore-user-config", "--ignore-rules", "--sandbox", "read-only", "--model", self.model, "--json"]
            for key, value in settings.items():
                cmd.extend(["-c", key + "=" + json.dumps(value, ensure_ascii=False)])
            for capability in ("shell_tool", "unified_exec", "apps", "plugins", "hooks", "memories", "skill_search",
                               "multi_agent", "computer_use", "view_image", "image_generation"):
                cmd.extend(["--disable", capability])
            prompt = "\n\n".join(item["content"] for item in messages if item["role"] != "system")
            # Keep OS, proxy and login-location settings while dropping parent chat/session IDs.
            inherited = {"PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA",
                         "TMP", "TEMP", "TMPDIR", "CODEX_HOME", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY",
                         "SSL_CERT_FILE", "SSL_CERT_DIR", "LANG", "LC_ALL", "XDG_CONFIG_HOME", "XDG_DATA_HOME"}
            env = {key: value for key, value in os.environ.items() if key.upper() in inherited}
            try:
                finished = subprocess.run([*cmd, "-"], cwd=directory, env=env, input=prompt.encode("utf-8"),
                                          capture_output=True, timeout=240,
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired:
                raise ProviderRequestError("Codex CLI exceeded its 240-second request timeout.") from None
            except (OSError, UnicodeError):
                raise ProviderRequestError("Codex CLI could not run to completion.") from None
            if finished.returncode:
                raise ProviderRequestError(f"Codex CLI failed (exit {finished.returncode}). Check codex login status.")
        return _cli_answer(finished.stdout, self.model)


def get_provider():
    mode = os.environ.get("EGRA_AGENT_MODE", "offline").strip().lower()
    if mode == "offline":
        return None
    model = os.environ.get("EGRA_AGENT_MODEL", "").strip()
    providers = {"deepseek": DeepSeekProvider, "glm": GLMProvider}
    if mode in providers:
        provider = providers[mode]
        key = os.environ.get(provider.key_env, "").strip()
        if not key or not key.isascii() or any(char.isspace() or not char.isprintable() for char in key):
            raise ProviderConfigError(f"Set a valid {provider.key_env} for {mode} mode.")
        return provider(key, model or provider.default_model)
    if mode == "codex-cli":
        executable = shutil.which("codex")
        if not executable:
            raise ProviderConfigError("codex-cli mode requires the signed-in Codex CLI on PATH.")
        return CodexCLIProvider(executable, model or "gpt-6.2-sol")
    raise ProviderConfigError("EGRA_AGENT_MODE must be offline, deepseek, glm or codex-cli.")
