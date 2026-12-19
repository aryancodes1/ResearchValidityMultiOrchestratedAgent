"""LLM layer. Picks a provider, enforces the model policy (SYS-1) and logs every call (OUT-5).

Providers (set `llm_provider` in the run config, or LLM_PROVIDER in .env):
  anthropic  ANTHROPIC_API_KEY, or the signed-in `claude` CLI if no key   (default)
  openai     OPENAI_API_KEY
  gemini     GEMINI_API_KEY   (Google's OpenAI-compatible endpoint)
  groq       GROQ_API_KEY     (OpenAI-compatible)
If none is set, the first provider with a key is used, in the order above; with no keys at all,
the `claude` CLI login is used.

Every provider has two tiers: the orchestrator (AG-1) runs on the strong model, every worker on
the fast model. Override with `orchestrator_model` / `worker_model` in the config or
ORCHESTRATOR_MODEL / WORKER_MODEL in .env. Non-Anthropic defaults may go stale as providers
rename models: set them explicitly if a call fails with "model not found".
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import time

import requests

try:
    import jsonschema
except ImportError:  # validation is best-effort without it
    jsonschema = None

ORCHESTRATOR_ROLES = {"AG-1"}

PROVIDERS = {
    #            key env               strong model               fast model                 base URL
    "anthropic": ("ANTHROPIC_API_KEY", "claude-opus-5-5",          "claude-haiku-5-5",        None),
    "openai":    ("OPENAI_API_KEY",    "gpt-5",                    "gpt-5-mini",              "https://api.openai.com/v1"),
    "gemini":    ("GEMINI_API_KEY",    "gemini-2.5-pro",           "gemini-2.5-flash",
                  "https://generativelanguage.googleapis.com/v1beta/openai"),
    "groq":      ("GROQ_API_KEY",      "llama-3.3-70b-versatile",  "llama-3.1-8b-instant",    "https://api.groq.com/openai/v1"),
}


class ModelPolicyError(RuntimeError):
    pass


class LLMError(RuntimeError):
    pass


def resolve_provider(cfg: dict | None = None) -> str:
    cfg = cfg or {}
    p = (cfg.get("llm_provider") or os.environ.get("LLM_PROVIDER") or "").lower().strip()
    if p:
        if p not in PROVIDERS:
            raise LLMError(f"unknown llm_provider {p!r}; use one of {sorted(PROVIDERS)}")
        return p
    for name, (env, *_rest) in PROVIDERS.items():
        if os.environ.get(env):
            return name
    return "anthropic"  # falls back to the claude CLI login


def models_for(provider: str, cfg: dict | None = None) -> tuple[str, str]:
    cfg = cfg or {}
    _, strong, fast, _ = PROVIDERS[provider]
    return (cfg.get("orchestrator_model") or os.environ.get("ORCHESTRATOR_MODEL") or strong,
            cfg.get("worker_model") or os.environ.get("WORKER_MODEL") or fast)


class LLM:
    def __init__(self, log_path: str, budget_usd: float, cfg: dict | None = None):
        self.log_path = log_path
        self.budget_usd = budget_usd
        self.spent = 0.0
        self.calls: list[dict] = []
        self._lock = threading.Lock()
        self.provider = resolve_provider(cfg)
        self.orchestrator_model, self.worker_model = models_for(self.provider, cfg)
        key_env = PROVIDERS[self.provider][0]
        if self.provider == "anthropic":
            self.backend = "anthropic-api" if os.environ.get(key_env) else "claude-cli"
        else:
            if not os.environ.get(key_env):
                raise LLMError(f"llm_provider is {self.provider} but {key_env} is not set")
            self.backend = f"{self.provider}-api"
        self._neutral_cwd = tempfile.mkdtemp(prefix="inventcheck-")

    def model_for(self, role: str) -> str:
        return self.orchestrator_model if role in ORCHESTRATOR_ROLES else self.worker_model

    def assert_policy(self, role: str, model: str) -> None:  # SYS-1
        if model != self.model_for(role):
            raise ModelPolicyError(f"{role} must run on {self.model_for(role)}, got {model}")
        if role not in ORCHESTRATOR_ROLES and model == self.orchestrator_model \
                and self.orchestrator_model != self.worker_model:
            raise ModelPolicyError(f"worker {role} may not run on the orchestrator model {model}")

    # ---- public -------------------------------------------------------
    def call_json(self, role: str, name: str, system: str, prompt: str, schema: dict,
                  timeout: int = 300) -> dict:
        model = self.model_for(role)
        self.assert_policy(role, model)
        if self.spent >= self.budget_usd:
            raise LLMError(f"budget reached (${self.spent:.2f} of ${self.budget_usd:.2f})")
        t0 = time.time()
        rec = {"agent": role, "name": name, "model": model, "backend": self.backend}
        try:
            if self.backend == "claude-cli":
                data, cost, usage = self._cli(model, system, prompt, schema, timeout)
            elif self.backend == "anthropic-api":
                data, cost, usage = self._anthropic(model, system, prompt, schema, timeout)
            else:
                data, cost, usage = self._openai_compat(model, system, prompt, schema, timeout)
            if jsonschema is not None:
                try:
                    jsonschema.validate(data, schema)
                except jsonschema.ValidationError as e:
                    raise LLMError(f"output does not match the schema: {e.message[:200]}")
            rec.update(status="ok", cost_usd=round(cost, 5), usage=usage)
            return data
        except Exception as e:  # logged, then re-raised for SW-4 retry handling
            rec.update(status="error", error=str(e)[:300])
            raise
        finally:
            rec["seconds"] = round(time.time() - t0, 1)
            with self._lock:
                self.spent += rec.get("cost_usd", 0.0)
                self.calls.append(rec)
                self._flush()

    def summary(self) -> dict:
        by_agent: dict[str, dict] = {}
        for c in self.calls:
            a = by_agent.setdefault(c["agent"], {"calls": 0, "cost_usd": 0.0, "models": set()})
            a["calls"] += 1
            a["cost_usd"] += c.get("cost_usd", 0.0)
            a["models"].add(c["model"])
        return {
            "provider": self.provider,
            "backend": self.backend,
            "total_calls": len(self.calls),
            "total_cost_usd": round(self.spent, 4),
            "cost_tracked": self.backend == "claude-cli",
            "failed_calls": sum(1 for c in self.calls if c["status"] != "ok"),
            "by_agent": {k: {**v, "cost_usd": round(v["cost_usd"], 4), "models": sorted(v["models"])}
                         for k, v in sorted(by_agent.items())},
        }

    def _flush(self):
        with open(self.log_path, "w") as f:
            json.dump({"calls": self.calls, "summary": self.summary()}, f, indent=2, default=list)

    # ---- backends -----------------------------------------------------
    def _cli(self, model, system, prompt, schema, timeout):
        cmd = [
            "claude", "-p", "--model", model,
            "--output-format", "json",
            "--json-schema", json.dumps(schema),
            "--system-prompt", system,
            "--tools", "",
            "--strict-mcp-config",
            "--setting-sources", "",
            "--no-session-persistence",
        ]
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                           timeout=timeout, cwd=self._neutral_cwd)
        try:
            out = json.loads(p.stdout)
        except json.JSONDecodeError:
            raise LLMError(f"claude CLI gave non-JSON output: {(p.stdout or p.stderr)[:300]}")
        if out.get("is_error"):
            raise LLMError(f"claude CLI error: {str(out.get('result'))[:300]}")
        data = out.get("structured_output")
        if data is None:
            data = _extract_json(out.get("result", ""))
        used = list((out.get("modelUsage") or {}).keys())
        if used and not any(u.startswith(model) for u in used):
            raise ModelPolicyError(f"expected {model}, CLI used {used}")
        return data, float(out.get("total_cost_usd") or 0.0), out.get("usage", {})

    def _anthropic(self, model, system, prompt, schema, timeout):
        body = {
            "model": model,
            "max_tokens": 8000,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "tools": [{"name": "submit", "description": "Submit the result.", "input_schema": schema}],
            "tool_choice": {"type": "tool", "name": "submit"},
        }
        r = requests.post("https://api.anthropic.com/v1/messages", json=body, timeout=timeout, headers={
            "x-api-key": os.environ["ANTHROPIC_API_KEY"],
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        })
        if r.status_code != 200:
            raise LLMError(f"Anthropic API {r.status_code}: {r.text[:300]}")
        out = r.json()
        if not out.get("model", "").startswith(model):
            raise ModelPolicyError(f"expected {model}, API used {out.get('model')}")
        data = next(b["input"] for b in out["content"] if b["type"] == "tool_use")
        return data, 0.0, out.get("usage", {})

    def _openai_compat(self, model, system, prompt, schema, timeout):
        """OpenAI, Gemini (OpenAI-compatible endpoint) and Groq share one code path.
        Tries strict JSON-schema output first, then JSON mode, then plain text + extraction."""
        key_env, _, _, base = PROVIDERS[self.provider]
        sys_msg = system + "\n\nReturn ONLY a JSON object matching this JSON schema:\n" + json.dumps(schema)
        formats = [
            {"type": "json_schema", "json_schema": {"name": "result", "schema": schema}},
            {"type": "json_object"},
            None,
        ]
        last = ""
        for fmt in formats:
            body = {"model": model,
                    "messages": [{"role": "system", "content": sys_msg}, {"role": "user", "content": prompt}]}
            if fmt:
                body["response_format"] = fmt
            for attempt in range(4):
                r = requests.post(f"{base}/chat/completions", json=body, timeout=timeout, headers={
                    "Authorization": f"Bearer {os.environ[key_env]}", "Content-Type": "application/json"})
                if r.status_code not in (429, 503):
                    break
                time.sleep(float(r.headers.get("retry-after", 2 ** attempt)))
            if r.status_code == 200:
                out = r.json()
                text = out["choices"][0]["message"].get("content") or ""
                try:
                    data = json.loads(text)
                except json.JSONDecodeError:
                    data = _extract_json(text)
                return data, 0.0, out.get("usage", {})
            last = f"{self.provider} API {r.status_code}: {r.text[:300]}"
            if r.status_code != 400:  # only a 400 means "this response_format isn't supported"
                break
        raise LLMError(last)


def _extract_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise LLMError("no JSON in model output")
    return json.loads(m.group(0))


def load_dotenv(path: str) -> None:
    """Minimal .env loader: KEY=VALUE lines; does not override variables already set."""
    if not os.path.exists(path):
        return
    for line in open(path):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip().removeprefix("export ").strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v
