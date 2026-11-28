import contextlib
import json
import time

import anthropic
import httpx
import openai
import pytest


def oa(env, key="master-test"):
    return openai.OpenAI(base_url=env["base"] + "/v1", api_key=key, max_retries=0)


# ------------------------------------------------------------------ auth
def test_auth_required(env):
    r = httpx.post(env["base"] + "/v1/chat/completions", json={"model": "mk/ok", "messages": []})
    assert r.status_code == 401
    with pytest.raises(openai.AuthenticationError):
        oa(env, "wrong").chat.completions.create(model="mk/ok", messages=[{"role": "user", "content": "hi"}])


def test_client_key_and_model_restriction(env):
    st = env["st"]
    raw = st.store.create_key("bot", ["mk/*"], 0)
    c = oa(env, raw)
    r = c.chat.completions.create(model="mk/ok", messages=[{"role": "user", "content": "hi"}])
    assert r.choices[0].message.content == "Hello from ok"
    with pytest.raises(openai.PermissionDeniedError):
        c.chat.completions.create(model="mk2/ok", messages=[{"role": "user", "content": "hi"}])


def test_rate_limit(env):
    st = env["st"]
    raw = st.store.create_key("limited", None, 2)
    c = oa(env, raw)
    for _ in range(2):
        c.chat.completions.create(model="mk/ok", messages=[{"role": "user", "content": "hi"}])
    with pytest.raises(openai.RateLimitError):
        c.chat.completions.create(model="mk/ok", messages=[{"role": "user", "content": "hi"}])


# ------------------------------------------------------------------ chat completions
def test_chat_nonstream_usage(env):
    r = oa(env).chat.completions.create(model="mk/ok", messages=[{"role": "user", "content": "hi"}])
    assert r.choices[0].message.content == "Hello from ok"
    assert r.usage.prompt_tokens == 11 and r.usage.completion_tokens == 5


def test_chat_stream(env):
    chunks = list(oa(env).chat.completions.create(model="mk/ok", stream=True, stream_options={"include_usage": True},
                                                  messages=[{"role": "user", "content": "hi"}]))
    text = "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
    assert text == "Hello from ok"
    assert chunks[-1].usage.completion_tokens == 5
    plain = list(oa(env).chat.completions.create(model="mk/ok", stream=True, messages=[{"role": "user", "content": "hi"}]))
    assert all(c.choices for c in plain)  # không gửi chunk usage khi client không yêu cầu


def test_chat_tool_calls_stream(env):
    chunks = list(oa(env).chat.completions.create(model="mk/tool", stream=True,
                                                  messages=[{"role": "user", "content": "weather?"}],
                                                  tools=[{"type": "function", "function": {"name": "get_weather",
                                                                                           "parameters": {"type": "object"}}}]))
    args = "".join(tc.function.arguments or "" for c in chunks if c.choices for tc in (c.choices[0].delta.tool_calls or []))
    assert json.loads(args) == {"city": "Hanoi"}
    assert [c.choices[0].finish_reason for c in chunks if c.choices][-1] == "tool_calls"


def test_json_upstream_without_stream(env):
    r = oa(env).chat.completions.create(model="mk/nostream", messages=[{"role": "user", "content": "x"}])
    assert r.choices[0].message.content == "json-reply"


# ------------------------------------------------------------------ routing / fallback
def test_combo_fallback_and_breaker(env):
    st = env["st"]
    st.store.upsert_combo({"name": "smart", "strategy": "priority", "targets": ["mk/fail500", "mk/rate429", "mk2/ok"]})
    r = httpx.post(env["base"] + "/v1/chat/completions", headers={"Authorization": "Bearer master-test"},
                   json={"model": "smart", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200, r.text
    assert r.headers["x-unirouter-target"] == "mk2/ok"
    # 429 -> tài khoản mock bị tạm khóa theo Retry-After
    cid = next(c["id"] for c in st.store.connections.values() if c["label"] == "good")
    assert 0 < st.health.wait_seconds(cid) <= 7
    st.health.reset(cid)


def test_request_error_not_fallback(env):
    env["st"].store.upsert_combo({"name": "strict", "targets": ["mk/badreq", "mk2/ok"]})
    with pytest.raises(openai.BadRequestError):
        oa(env).chat.completions.create(model="strict", messages=[{"role": "user", "content": "hi"}])


def test_model_not_found_fallback(env):
    env["st"].store.upsert_combo({"name": "nf", "targets": ["mk/nomodel", "mk2/ok"]})
    r = oa(env).chat.completions.create(model="nf", messages=[{"role": "user", "content": "hi"}])
    assert r.choices[0].message.content == "Hello from ok"


def test_stream_error_before_output_fallback(env):
    env["st"].store.upsert_combo({"name": "se", "targets": ["mk/streamerr", "mk2/ok"]})
    chunks = list(oa(env).chat.completions.create(model="se", stream=True, messages=[{"role": "user", "content": "hi"}]))
    assert "".join(c.choices[0].delta.content or "" for c in chunks if c.choices) == "Hello from ok"


def test_round_robin(env):
    env["st"].store.upsert_combo({"name": "rr", "strategy": "round_robin", "targets": ["mk/ok", "mk2/ok"]})
    seen = set()
    for _ in range(4):
        r = httpx.post(env["base"] + "/v1/chat/completions", headers={"Authorization": "Bearer master-test"},
                       json={"model": "rr", "messages": [{"role": "user", "content": "hi"}]})
        seen.add(r.headers["x-unirouter-target"])
    assert seen == {"mk/ok", "mk2/ok"}


def test_unknown_model_uses_default(env):
    st = env["st"]
    st.store.set_settings({"default_model": "mk2/ok"})
    r = oa(env).chat.completions.create(model="gpt-4o", messages=[{"role": "user", "content": "hi"}])
    assert r.choices[0].message.content == "Hello from ok"
    st.store.set_settings({"default_model": ""})
    # không đặt model mặc định -> dùng "auto" (mọi provider có tài khoản)
    r = oa(env).chat.completions.create(model="gpt-4o", messages=[{"role": "user", "content": "hi"}])
    assert r.choices[0].message.content
    st.store.set_settings({"unknown_model_fallback": False})
    with pytest.raises(openai.NotFoundError):
        oa(env).chat.completions.create(model="gpt-4o", messages=[{"role": "user", "content": "hi"}])
    st.store.set_settings({"unknown_model_fallback": True})


def test_midstream_failure_reported_in_band(env):
    with pytest.raises(openai.APIError):
        list(oa(env).chat.completions.create(model="mk/midfail", stream=True,
                                             messages=[{"role": "user", "content": "hi"}]))


def test_slow_stream_keepalive_ok(env):
    import unirouter.api as api
    old = api.EARLY_WAIT
    api.EARLY_WAIT = 0.2
    try:
        chunks = list(oa(env).chat.completions.create(model="mk/slow", stream=True,
                                                      messages=[{"role": "user", "content": "hi"}]))
        assert "".join(c.choices[0].delta.content or "" for c in chunks if c.choices) == "Hello from slow"
    finally:
        api.EARLY_WAIT = old


# ------------------------------------------------------------------ RTK
def test_rtk_compresses_tool_output(env):
    big = "\n".join(f"src/file{i % 3}.py:{i}: match line {i}" for i in range(400))
    oa(env).chat.completions.create(model="mk/ok", messages=[
        {"role": "user", "content": "grep"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function",
                                                                "function": {"name": "grep", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": big}])
    sent = env["mock"].last_body["ok"]["messages"][-1]["content"]
    assert len(sent) < len(big) / 3 and "matches in 3F" in sent


# ------------------------------------------------------------------ Anthropic
def test_anthropic_messages(env):
    c = anthropic.Anthropic(base_url=env["base"], api_key="master-test", max_retries=0)
    r = c.messages.create(model="mk/ok", max_tokens=100, system="be nice", messages=[{"role": "user", "content": "hi"}])
    assert r.content[0].text == "Hello from ok" and r.stop_reason == "end_turn"
    assert r.usage.output_tokens == 5


def test_anthropic_stream_tools(env):
    c = anthropic.Anthropic(base_url=env["base"], api_key="master-test", max_retries=0)
    with c.messages.stream(model="mk/tool", max_tokens=100, messages=[{"role": "user", "content": "weather"}],
                           tools=[{"name": "get_weather", "input_schema": {"type": "object"}}]) as s:
        final = s.get_final_message()
    tool = [b for b in final.content if b.type == "tool_use"][0]
    assert tool.input == {"city": "Hanoi"} and final.stop_reason == "tool_use"
    # vòng 2: gửi tool_result
    r = c.messages.create(model="mk/ok", max_tokens=100, messages=[
        {"role": "user", "content": "weather"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": tool.id, "name": "get_weather", "input": tool.input}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool.id, "content": "30C"},
                                     {"type": "text", "text": "thanks"}]}])
    sent = env["mock"].last_body["ok"]["messages"]
    assert sent[-2]["role"] == "tool" and sent[-2]["tool_call_id"] == tool.id and sent[-1]["content"] == "thanks"
    assert r.content[0].text == "Hello from ok"


def test_anthropic_error_format(env):
    c = anthropic.Anthropic(base_url=env["base"], api_key="nope", max_retries=0)
    with pytest.raises(anthropic.AuthenticationError):
        c.messages.create(model="mk/ok", max_tokens=10, messages=[{"role": "user", "content": "hi"}])


def test_count_tokens(env):
    r = httpx.post(env["base"] + "/v1/messages/count_tokens", headers={"x-api-key": "master-test"},
                   json={"model": "x", "messages": [{"role": "user", "content": "hello world"}]})
    assert r.json()["input_tokens"] > 0


# ------------------------------------------------------------------ Responses API
def test_responses_to_openai_provider(env):
    r = oa(env).responses.create(model="mk/ok", input="hi", instructions="be brief")
    assert r.output_text == "Hello from ok"
    s = list(oa(env).responses.create(model="mk/tool", input="weather", stream=True,
                                      tools=[{"type": "function", "name": "get_weather", "parameters": {"type": "object"}}]))
    done = [e for e in s if e.type == "response.completed"][0]
    fc = [o for o in done.response.output if o.type == "function_call"][0]
    assert fc.name == "get_weather" and json.loads(fc.arguments) == {"city": "Hanoi"}


# ------------------------------------------------------------------ Codex (ChatGPT)
def test_codex_chat_with_refresh(env):
    mock = env["mock"]
    st = env["st"]
    cid = next(c["id"] for c in st.store.connections.values() if c["label"] == "chatgpt-1")
    sec = st.store.connection_secret(cid)
    st.store.update_connection_secret(cid, {**sec, "expires_at": int(time.time() * 1000) + 60_000})  # sắp hết hạn
    before = mock.calls.get("refresh", 0)
    r = oa(env).chat.completions.create(model="cx/gpt-ok", messages=[{"role": "system", "content": "sys"},
                                                                      {"role": "user", "content": "chào"}])
    assert r.choices[0].message.content == "Xin chào"
    assert r.usage.prompt_tokens == 20
    assert mock.calls["refresh"] == before + 1  # token sắp hết hạn -> refresh
    sent = mock.last_body["codex:gpt-ok"]
    assert sent["body"]["instructions"] == "sys" and sent["body"]["store"] is False
    assert sent["headers"]["chatgpt-account-id"] == "acc-123"
    assert sent["headers"]["originator"] == "codex_cli_rs"
    assert set(sent["body"]) <= {"model", "input", "instructions", "tools", "tool_choice", "stream", "store",
                                 "reasoning", "service_tier", "include", "prompt_cache_key", "text", "parallel_tool_calls"}
    # lần 2 dùng token mới, không refresh lại
    oa(env).chat.completions.create(model="cx/gpt-ok", messages=[{"role": "user", "content": "x"}])
    assert mock.calls["refresh"] == before + 1


def test_codex_bare_model_and_effort_suffix(env):
    r = oa(env).chat.completions.create(model="cx/gpt-ok-high", messages=[{"role": "user", "content": "x"}])
    assert r.choices[0].message.content == "Xin chào"
    body = env["mock"].last_body["codex:gpt-ok"]["body"]
    assert body["reasoning"]["effort"] == "high"
    r = oa(env).chat.completions.create(model="gpt-ok", messages=[{"role": "user", "content": "x"}])
    assert r.choices[0].message.content == "Xin chào"


def test_codex_tool_call_stream(env):
    chunks = list(oa(env).chat.completions.create(
        model="cx/gpt-tool", stream=True, messages=[{"role": "user", "content": "weather"}],
        tools=[{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object"}}}]))
    calls = [tc for c in chunks if c.choices for tc in (c.choices[0].delta.tool_calls or [])]
    assert calls[0].id == "call_abc" and calls[0].function.name == "get_weather"
    sent = env["mock"].last_body["codex:gpt-tool"]["body"]
    assert sent["tools"][0] == {"type": "function", "name": "get_weather", "parameters": {"type": "object"}}


def test_codex_overload_retry(env):
    r = oa(env).chat.completions.create(model="cx/gpt-overload", messages=[{"role": "user", "content": "x"}])
    assert r.choices[0].message.content == "Xin chào"
    assert env["mock"].calls["codex:gpt-overload"] == 2


def test_codex_usage_limit_cooldown_and_fallback(env):
    st = env["st"]
    st.store.upsert_combo({"name": "gpt-main", "targets": ["cx/gpt-limit", "mk2/ok"]})
    r = httpx.post(env["base"] + "/v1/chat/completions", headers={"Authorization": "Bearer master-test"},
                   json={"model": "gpt-main", "messages": [{"role": "user", "content": "hi"}]})
    assert r.headers["x-unirouter-target"] == "mk2/ok"
    cid = next(c["id"] for c in st.store.connections.values() if c["label"] == "chatgpt-1")
    assert st.health.wait_seconds(cid) > 1000
    st.health.reset(cid)


def test_codex_responses_passthrough(env):
    r = oa(env).responses.create(model="cx/gpt-ok", input="chào")
    assert r.output_text == "Xin chào"
    events = list(oa(env).responses.create(model="cx/gpt-ok", input="chào", stream=True))
    assert events[0].type == "response.created" and events[-1].type == "response.completed"


def test_codex_anthropic(env):
    c = anthropic.Anthropic(base_url=env["base"], api_key="master-test", max_retries=0)
    r = c.messages.create(model="cx/gpt-ok", max_tokens=100, messages=[{"role": "user", "content": "hi"}])
    assert r.content[0].text == "Xin chào"


# ------------------------------------------------------------------ models + admin
def test_models_list(env):
    ids = [m.id for m in oa(env).models.list()]
    assert "mk/ok" in ids and "cx/gpt-ok" in ids and "smart" in ids


def test_admin_flow(env):
    with httpx.Client(base_url=env["base"]) as c:
        assert c.get("/admin/api/overview").status_code == 401
        assert c.post("/admin/api/login", json={"username": "admin", "password": "bad"}).status_code == 401
        assert c.post("/admin/api/login", json={"username": "admin", "password": "pw"}).status_code == 200
        h = {"X-Requested-With": "unirouter"}
        ov = c.get("/admin/api/overview").json()
        assert ov["stats"]["total"]["n"] > 0
        provs = c.get("/admin/api/providers").json()["data"]
        mock = next(p for p in provs if p["id"] == "mock")
        assert mock["connections"][0]["key_hint"] == "••••"
        assert mock["kinds"]["chat"] == "ok"  # model "auto" hiện tại, trang admin tô nổi chip này
        assert c.post("/admin/api/keys", json={"name": "x"}).status_code == 403  # thiếu header CSRF
        key = c.post("/admin/api/keys", json={"name": "x", "rpm": 5}, headers=h).json()["key"]
        assert key.startswith("sk-uni-")
        cid = mock["connections"][0]["id"]
        t = c.post(f"/admin/api/connections/{cid}/test", json={"model": "ok"}, headers=h).json()
        assert t["ok"] and t["reply"] == "Hello from ok"
        assert c.post("/admin/api/providers/mock/fetch-models", headers=h).json()["models"] == ["m1", "m2"]
        pg = c.post("/admin/api/playground", json={"model": "smart", "message": "hi"}, headers=h).json()
        assert pg["ok"] and pg["reply"]
        combos = c.get("/admin/api/combos").json()["data"]
        assert any(x["name"] == "smart" for x in combos)
        imp = c.post("/admin/api/codex/import", headers=h, json={"text": json.dumps(
            {"tokens": {"access_token": env["mock"].access_token(), "refresh_token": "rt-x", "account_id": "acc-123"}})})
        assert imp.status_code == 200, imp.text
        # cùng account_id -> cập nhật, không tạo bản trùng
        assert sum(1 for x in env["st"].store.connections.values() if x["provider_id"] == "codex") == 1
        s = c.post("/admin/api/settings", json={"rtk_enabled": False, "breaker_threshold": 5}, headers=h)
        assert s.status_code == 200 and env["st"].health.threshold == 5
        c.post("/admin/api/settings", json={"rtk_enabled": True}, headers=h)


def test_usage_logged(env):
    env["st"].usage.flush()
    rows = env["st"].store.q("SELECT COUNT(*) n FROM usage WHERE provider='mock2'")
    assert rows[0]["n"] > 0


def test_dead_refresh_token_blocks_account(env):
    st = env["st"]
    c = st.store.add_connection("codex", "dead-acc", {"access_token": None, "refresh_token": "dead", "expires_at": 0},
                                {"account_id": "acc-dead"})
    # tắt tài khoản tốt để buộc dùng tài khoản hỏng
    good = next(x for x in st.store.connections.values() if x["label"] == "chatgpt-1")
    st.store.update_connection(good["id"], {"enabled": False})
    try:
        with pytest.raises(openai.APIStatusError) as e:
            oa(env).chat.completions.create(model="cx/gpt-ok", messages=[{"role": "user", "content": "x"}])
        assert e.value.status_code in (401, 429, 503)
        assert st.health.wait_seconds(c["id"]) > 1000
        assert "refresh" in (st.store.connections[c["id"]]["last_error"] or "").lower()
    finally:
        st.store.update_connection(good["id"], {"enabled": True})
        st.store.delete_connection(c["id"])


def test_codex_lite_model_payload(env):
    st = env["st"]
    p = st.store.providers["codex"]
    st.store.upsert_provider({"id": "codex", "options": {**p["options"], "lite_models": ["gpt-ok"]}})
    try:
        oa(env).chat.completions.create(model="cx/gpt-ok", messages=[{"role": "system", "content": "S"},
                                                                      {"role": "user", "content": "x"}],
                                        tools=[{"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}])
        sent = env["mock"].last_body["codex:gpt-ok"]
        b = sent["body"]
        assert sent["headers"]["x-openai-internal-codex-responses-lite"] == "true"
        assert b["input"][0]["type"] == "additional_tools" and b["input"][0]["tools"][0]["name"] == "f"
        assert b["input"][1]["content"][0]["text"] == "S" and b["instructions"] == ""
        assert b["reasoning"]["context"] == "all_turns"
    finally:
        st.store.upsert_provider({"id": "codex", "options": p["options"]})


def test_anthropic_writer_interleaved_tools():
    from unirouter.formats.anthropic import AnthropicWriter
    w = AnthropicWriter("m")
    for ev in [{"type": "tool_start", "index": 0, "id": "a", "name": "f"}, {"type": "tool_start", "index": 1, "id": "b", "name": "g"},
               {"type": "tool_args", "index": 0, "args": "{\"x\":1}"}, {"type": "tool_args", "index": 1, "args": "{\"y\":2}"},
               {"type": "finish", "reason": "tool_calls"}]:
        w.feed(ev)
    frames = "".join(w.finish())
    assert '{\\"x\\":1}' in frames and '{\\"y\\":2}' in frames
    assert [c["input"] for c in w.result()["content"]] == [{"x": 1}, {"y": 2}]


def test_responses_to_chat_keeps_parallel_calls_grouped():
    from unirouter.formats.responses import responses_to_chat
    chat = responses_to_chat({"model": "m", "input": [
        {"type": "message", "role": "user", "content": "hi"},
        {"type": "function_call", "call_id": "A", "name": "f", "arguments": "{}"},
        {"type": "reasoning", "summary": []},
        {"type": "function_call", "call_id": "B", "name": "f", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "A", "output": "1"},
        {"type": "function_call_output", "call_id": "B", "output": "2"}]})
    roles = [m["role"] for m in chat["messages"]]
    assert roles == ["user", "assistant", "tool", "tool"]
    assert [c["id"] for c in chat["messages"][1]["tool_calls"]] == ["A", "B"]


def test_least_latency_puts_failing_target_last():
    from unirouter.health import Health
    h = Health()
    for _ in range(5):
        h.record_latency("bad", 10, False)
    h.record_latency("good", 500, True)
    assert sorted(["bad", "good"], key=h.latency) == ["good", "bad"]


def test_restricted_key_no_default_fallback(env):
    st = env["st"]
    st.store.set_settings({"default_model": "mk2/ok"})
    raw = st.store.create_key("restricted", ["gpt-*"], 0)
    try:
        with pytest.raises(openai.NotFoundError):
            oa(env, raw).chat.completions.create(model="gpt-whatever", messages=[{"role": "user", "content": "x"}])
    finally:
        st.store.set_settings({"default_model": ""})


def test_ssrf_guard():
    import asyncio
    from unirouter.media import is_public_url
    assert not asyncio.run(is_public_url("http://127.0.0.1/x.png"))
    assert not asyncio.run(is_public_url("http://169.254.169.254/latest"))
    assert not asyncio.run(is_public_url("file:///etc/passwd"))


def test_non_ascii_password_and_key(env):
    r = httpx.post(env["base"] + "/admin/api/login", json={"username": "admin", "password": "mật khẩu"})
    assert r.status_code == 401
    r = httpx.get(env["base"] + "/v1/models", headers={"Authorization": "Bearer khóa".encode()})
    assert r.status_code == 401


def test_codex_client_disconnect_aborts_upstream(env):
    import unirouter.api as api
    old = api.EARLY_WAIT
    api.EARLY_WAIT = 0.1
    try:
        with httpx.Client(timeout=httpx.Timeout(5, read=0.8)) as c:
            with pytest.raises(httpx.ReadTimeout):
                with c.stream("POST", env["base"] + "/v1/chat/completions", headers={"Authorization": "Bearer master-test"},
                              json={"model": "cx/gpt-slow", "stream": True, "messages": [{"role": "user", "content": "x"}]}) as r:
                    for _ in r.iter_lines():
                        pass
        time.sleep(3.5)
        assert env["mock"].calls.get("gpt-slow-finished", 0) == 0  # upstream đã bị hủy, không chạy tới cuối
    finally:
        api.EARLY_WAIT = old


def test_load_dotenv(tmp_path, monkeypatch):
    from unirouter.config import load_dotenv
    p = tmp_path / ".env"
    p.write_text('# c\nUNI_A=1\nexport UNI_B="x y"\nUNI_C=\'q+/=\'\nUNI_D=keep\n\nbad line\n')
    monkeypatch.setenv("UNI_D", "env-wins")
    for k in ("UNI_A", "UNI_B", "UNI_C"):
        monkeypatch.delenv(k, raising=False)
    load_dotenv(p, tmp_path / "missing.env")
    import os
    assert (os.environ["UNI_A"], os.environ["UNI_B"], os.environ["UNI_C"], os.environ["UNI_D"]) == ("1", "x y", "q+/=", "env-wins")
    for k in ("UNI_A", "UNI_B", "UNI_C"):
        monkeypatch.delenv(k, raising=False)


def test_admin_quick_provider(env):
    with httpx.Client(base_url=env["base"]) as c:
        c.post("/admin/api/login", json={"username": "admin", "password": "pw"})
        h = {"X-Requested-With": "unirouter"}
        r = c.post("/admin/api/providers/quick", headers=h, json={
            "name": "Mạng Đẹp API", "base_url": env["up"] + "/oai/v1/chat/completions", "models": "", "api_key": "good"})
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["alias"] == "mang-dep-api" and d["models"] == ["m1", "m2"] and d["test"]["ok"]
        p = env["st"].store.providers["mang-dep-api"]
        assert p["base_url"] == env["up"] + "/oai/v1"
        r2 = c.post("/admin/api/providers/quick", headers=h, json={
            "name": "Mạng Đẹp API", "base_url": env["up"] + "/oai/v1", "models": "ok", "api_key": "good"}).json()
        assert r2["alias"] == "mang-dep-api-2" and r2["models"] == ["ok"]
        assert c.post("/admin/api/providers/quick", headers=h, json={"name": "x", "base_url": "abc"}).status_code == 400
    r = oa(env).chat.completions.create(model="mang-dep-api-2/ok", messages=[{"role": "user", "content": "hi"}])
    assert r.choices[0].message.content == "Hello from ok"


def test_auto_drop_stream_options(env):
    st = env["st"]
    for c in st.store.connections.values():
        st.health.reset(c["id"])
    r = oa(env).chat.completions.create(model="mk/nostreamopt", messages=[{"role": "user", "content": "hi"}])
    assert r.choices[0].message.content == "Hello from nostreamopt"
    assert st.store.providers["mock"]["options"].get("stream_usage") is False  # đã ghi nhớ
    st.store.upsert_provider({"id": "mock", "options": {}})


def test_openrouter_auto_headers():
    from unirouter.providers.openai_compat import headers_for
    h = headers_for({"base_url": "https://openrouter.ai/api/v1", "headers": {}}, {"api_key": "k"})
    assert h["X-Title"] == "UniRouter" and h["Authorization"] == "Bearer k"
    assert "X-Title" not in headers_for({"base_url": "https://api.groq.com/openai/v1"}, {"api_key": "k"})


def test_auto_model(env):
    st = env["st"]
    for c in st.store.connections.values():
        st.health.reset(c["id"])
    targets, _ = st.router.resolve("auto")
    labels = [t.label for t in targets]
    assert labels[0] == "cx/gpt-ok" and "mk2/ok" in labels
    assert "auto" in [m.id for m in oa(env).models.list()]
    r = oa(env).chat.completions.create(model="auto", messages=[{"role": "user", "content": "hi"}])
    assert r.choices[0].message.content == "Xin chào"
    # Claude Code gửi tên model Claude -> tự chạy qua auto
    c = anthropic.Anthropic(base_url=env["base"], api_key="master-test", max_retries=0)
    assert c.messages.create(model="claude-unknown-model", max_tokens=50,
                             messages=[{"role": "user", "content": "hi"}]).content[0].text == "Xin chào"


def test_add_key_autofetch_models_free_first(env):
    st = env["st"]
    st.store.upsert_provider({"id": "freecat", "alias": "fc", "name": "Free Cat", "type": "openai",
                              "base_url": env["up"] + "/oai/v1", "models": [],
                              "options": {"models_url": env["up"] + "/catalog/models"}})
    with httpx.Client(base_url=env["base"]) as c:
        c.post("/admin/api/login", json={"username": "admin", "password": "pw"})
        r = c.post("/admin/api/providers/freecat/connections", headers={"X-Requested-With": "unirouter"},
                   json={"api_key": "good"}).json()
    assert r["models"] == 3
    assert st.store.providers["freecat"]["models"] == ["alpha-free", "ok", "zeta-paid"]
    assert r["test"] is not None  # đã gọi thử model đầu tiên
    provs = None
    with httpx.Client(base_url=env["base"]) as c:
        c.post("/admin/api/login", json={"username": "admin", "password": "pw"})
        provs = {p["id"]: p for p in c.get("/admin/api/providers").json()["data"]}
    assert provs["github"]["free"] and provs["github"]["signup_url"].startswith("https://github.com")
    assert provs["opencode-zen"]["base_url"] == "https://opencode.ai/zen/v1"


# ------------------------------------------------------------------ embeddings / images
def test_embeddings_explicit_and_usage(env):
    r = oa(env).embeddings.create(model="mk/text-embed-small", input=["a", "b"])
    assert len(r.data) == 2 and r.data[0].embedding == [0.1, 0.2, 0.3]
    assert r.model == "mk/text-embed-small"


def test_embeddings_auto_fallback_and_input_type(env):
    st = env["st"]
    st.store.upsert_provider({"id": "mock", "options": {**st.store.providers["mock"]["options"],
                                                        "embedding_model": "emb-fail"}})
    st.store.upsert_provider({"id": "mock2", "options": {**st.store.providers["mock2"]["options"],
                                                         "embedding_model": "emb-needtype"}})
    try:
        r = httpx.post(env["base"] + "/v1/embeddings", headers={"Authorization": "Bearer master-test"},
                       json={"input": "xin chào"})
        assert r.status_code == 200, r.text
        assert r.headers["x-unirouter-target"] == "mk2/emb-needtype"
        assert env["mock"].last_body["emb:emb-needtype"]["input_type"] == "query"
        # client gửi tên model OpenAI -> tự chuyển sang auto embeddings
        r = oa(env).embeddings.create(model="text-embedding-3-small", input="hi")
        assert r.model == "mk2/emb-needtype"
    finally:
        for pid in ("mock", "mock2"):
            opts = dict(st.store.providers[pid]["options"])
            opts.pop("embedding_model", None)
            st.store.upsert_provider({"id": pid, "options": opts})
        env["st"].health.conns.clear()


def test_embeddings_none_configured(env):
    r = httpx.post(env["base"] + "/v1/embeddings", headers={"Authorization": "Bearer master-test"},
                   json={"model": "auto", "input": "x"})
    assert r.status_code == 503 and "embedding" in r.json()["error"]["message"]


def test_image_generation_url_and_file(env):
    r = oa(env).images.generate(model="mk/img-ok", prompt="a cat")
    url = r.data[0].url
    assert url.startswith(env["base"] + "/v1/images/files/") and r.data[0].b64_json
    img = httpx.get(url)
    assert img.status_code == 200 and img.content.startswith(b"\x89PNG") and img.headers["content-type"] == "image/png"
    r = oa(env).images.generate(model="mk/img-ok", prompt="a cat", response_format="b64_json")
    assert r.data[0].b64_json and not r.data[0].url
    assert httpx.get(env["base"] + "/v1/images/files/..%2Fsecret.key").status_code == 404


def test_image_generation_retry_without_response_format_and_upstream_url(env):
    r = oa(env).images.generate(model="mk/img-noformat", prompt="x", response_format="url")
    assert r.data[0].url and not r.data[0].b64_json
    r = oa(env).images.generate(model="mk/img-url", prompt="x")
    assert r.data[0].url == "https://cdn.example.com/a.png"


def test_image_generation_auto_uses_codex_last(env):
    st = env["st"]
    st.store.upsert_provider({"id": "mock", "options": {**st.store.providers["mock"]["options"], "image_model": "img-fail"}})
    try:
        r = httpx.post(env["base"] + "/v1/images/generations", headers={"Authorization": "Bearer master-test"},
                       json={"prompt": "một con mèo", "size": "1024x1024"})
        assert r.status_code == 200, r.text
        assert r.headers["x-unirouter-target"] == "cx/gpt-image"
        assert r.json()["data"][0]["revised_prompt"] == "a cat"
        sent = [v for k, v in env["mock"].last_body.items() if k.startswith("codex:")]
        assert any(b["body"].get("tools", [{}])[0].get("type") == "image_generation" for b in sent)
    finally:
        opts = dict(st.store.providers["mock"]["options"])
        opts.pop("image_model", None)
        st.store.upsert_provider({"id": "mock", "options": opts})
        st.health.conns.clear()


def test_chat_auto_skips_embedding_models(env):
    from unirouter.router import Router
    p = {"models": ["text-embedding-3-small", "gpt-x"], "options": {}, "type": "openai"}
    assert Router.kind_model(p, "chat") == "gpt-x"
    assert Router.kind_model(p, "embeddings") == "text-embedding-3-small"
    assert Router.kind_model({**p, "options": {"embedding_model": ""}}, "embeddings") is None


def test_models_list_includes_embedding_defaults(env):
    ids = [m.id for m in oa(env).models.list().data]
    assert "auto" in ids


def test_admin_backup_and_key_stats(env):
    c = httpx.Client(base_url=env["base"])
    c.post("/admin/api/login", json={"username": "admin", "password": "pw"})
    r = c.get("/admin/api/backup")
    assert r.status_code == 200 and r.content.startswith(b"SQLite format 3")
    keys = c.get("/admin/api/keys").json()["data"]
    assert all("usage_24h" in k for k in keys)
    r = c.post("/admin/api/playground/image", json={"model": "mk/img-ok", "prompt": "cat"},
               headers={"X-Requested-With": "unirouter"}).json()
    assert r["ok"] and r["images"][0]["url"]
    r = c.post("/admin/api/playground/embed", json={"model": "mk/x-embed", "input": "hi"},
               headers={"X-Requested-With": "unirouter"}).json()
    assert r["ok"] and r["dims"] == 3


def test_removes_old_voice_providers():
    import json
    import sqlite3
    import tempfile
    from unirouter.db import Store
    path = tempfile.mktemp(suffix=".db")
    Store(path)
    con = sqlite3.connect(path)
    con.execute("INSERT INTO providers (id,alias,name,type,base_url,models,headers,options,note,enabled,builtin,created_at)"
                " VALUES ('edge-tts','edge','Edge','edge','https://x','[]','{}','{}','',1,1,0)")
    con.execute("INSERT INTO connections (id,provider_id,label,secret_enc,meta,enabled,priority,created_at)"
                " VALUES ('c1','edge-tts','x','x',?,1,0,0)", (json.dumps({}),))
    con.commit()
    con.close()
    st = Store(path)
    assert "edge-tts" not in st.providers and not st.q("SELECT 1 FROM connections WHERE provider_id='edge-tts'")


# ------------------------------------------------------------------ hồi quy sau review
def test_image_bad_n_is_400_and_does_not_lock_accounts(env):
    st = env["st"]
    for _ in range(4):
        r = httpx.post(env["base"] + "/v1/images/generations", headers={"Authorization": "Bearer master-test"},
                       json={"model": "cx/gpt-image", "prompt": "x", "n": "two"})
        assert r.status_code == 400
    r = httpx.post(env["base"] + "/v1/images/generations", headers={"Authorization": "Bearer master-test"},
                   json={"prompt": "x", "size": "huge"})
    assert r.status_code == 400
    cx = [c for c in st.store.provider_connections("codex")][0]
    assert st.health.available(cx["id"])


def test_auth_checked_before_body(env):
    r = httpx.post(env["base"] + "/v1/embeddings", json={"input": ""})
    assert r.status_code == 401
    r = httpx.post(env["base"] + "/v1/images/generations", json={})
    assert r.status_code == 401
    r = httpx.post(env["base"] + "/admin/api/login", json=[])
    assert r.status_code == 400


def test_combo_named_auto_not_used_for_embeddings(env):
    st = env["st"]
    st.store.upsert_combo({"name": "auto", "strategy": "priority", "targets": ["mk/ok"]})
    try:
        r = httpx.post(env["base"] + "/v1/embeddings", headers={"Authorization": "Bearer master-test"},
                       json={"input": "hi"})
        assert r.status_code == 503  # không có model embedding -> không gửi nhầm sang model chat
    finally:
        st.store.delete_combo("auto")


def test_key_stats_by_id(env):
    st = env["st"]
    a = st.store.create_key("dup", None, 0)
    st.store.create_key("dup", None, 0)
    oa(env, a).chat.completions.create(model="mk/ok", messages=[{"role": "user", "content": "hi"}])
    c = httpx.Client(base_url=env["base"])
    c.post("/admin/api/login", json={"username": "admin", "password": "pw"})
    dups = [k for k in c.get("/admin/api/keys").json()["data"] if k["name"] == "dup"]
    assert sorted(k["usage_24h"]["n"] for k in dups) == [0, 1]


def test_expired_image_not_served(env):
    import os
    import time as _t
    from unirouter import images
    name = images.save_b64("iVBORw0KGgo=")
    assert images.path_of(name)
    old = _t.time() - images.MAX_AGE - 10
    os.utime(images.DIR / name, (old, old))
    assert images.path_of(name) is None
    assert httpx.get(env["base"] + f"/v1/images/files/{name}").status_code == 404


# ------------------------------------------------------------------ ChatGPT ngừng hỗ trợ model
def test_codex_unsupported_model_dropped_and_auto_moves_on(env):
    """ChatGPT trả 400 "model is not supported": bỏ model khỏi provider, auto thử ngay model kế tiếp,
    tài khoản không bị tạm khóa."""
    st, mock = env["st"], env["mock"]
    p = st.store.providers["codex"]
    saved_models, saved_opts = list(p["models"]), dict(p["options"])
    cid = next(c["id"] for c in st.store.connections.values() if c["label"] == "chatgpt-1")
    st.store.upsert_provider({"id": "codex", "models": ["gpt-gone", *saved_models],
                              "options": {**saved_opts, "auto_model": "gpt-gone"}})
    for c in st.store.connections.values():
        st.health.reset(c["id"])
    try:
        assert st.router.resolve("auto")[0][0].label == "cx/gpt-gone"
        before = mock.calls.get("codex:gpt-gone", 0)
        r = httpx.post(env["base"] + "/v1/chat/completions", headers={"Authorization": "Bearer master-test"},
                       json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 200 and r.headers["x-unirouter-target"] == "cx/gpt-ok"
        assert r.json()["choices"][0]["message"]["content"] == "Xin chào"
        assert mock.calls["codex:gpt-gone"] == before + 1
        p = st.store.providers["codex"]
        assert "gpt-gone" not in p["models"] and "auto_model" not in p["options"]
        assert st.health.available(cid) and st.health.conn(cid).failures == 0
        assert st.router.resolve("auto")[0][0].label == "cx/gpt-ok"
        # Client chỉ định đúng model đó: trả lỗi 400 của ChatGPT, không tự đổi model, không khóa tài khoản
        r = httpx.post(env["base"] + "/v1/chat/completions", headers={"Authorization": "Bearer master-test"},
                       json={"model": "cx/gpt-gone-high", "messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 400 and "not supported" in r.json()["error"]["message"]
        assert st.health.available(cid)
        # Model đã bị bỏ khỏi /v1/models
        assert "cx/gpt-gone" not in [m.id for m in oa(env).models.list()]
    finally:
        st.store.upsert_provider({"id": "codex", "models": saved_models, "options": saved_opts})


def test_seed_retires_codex_models():
    import json
    import sqlite3
    import tempfile
    from unirouter.db import Store
    path = tempfile.mktemp(suffix=".db")
    Store(path)
    con = sqlite3.connect(path)
    con.execute("UPDATE providers SET models=?, options=? WHERE id='codex'",
                (json.dumps(["gpt-5.5", "gpt-5.5-high", "gpt-5.6-sol"]), json.dumps({"auto_model": "gpt-5.5-xhigh", "default_effort": "low"})))
    con.commit()
    con.close()
    st = Store(path)
    p = st.providers["codex"]
    assert p["models"] == ["gpt-5.6-sol"]
    assert "auto_model" not in p["options"] and p["options"]["default_effort"] == "low"


# ------------------------------------------------------------------ bổ sung model miễn phí
@contextlib.contextmanager
def _admin(env):
    with httpx.Client(base_url=env["base"], headers={"X-Requested-With": "unirouter"}) as c:
        c.post("/admin/api/login", json={"username": "admin", "password": "pw"})
        yield c


def test_free_model_detection_by_pricing(env):
    st = env["st"]
    st.store.upsert_provider({"id": "richp", "alias": "rp", "name": "Rich", "type": "openai", "base_url": env["up"] + "/oai/v1",
                              "models": ["ok"], "options": {"models_url": env["up"] + "/catalog/rich"}})
    try:
        with _admin(env) as c:
            # provider đã có model (như preset) -> thêm key chỉ bổ sung model miễn phí, bỏ model giọng nói/audio-only
            r = c.post("/admin/api/providers/richp/connections", json={"api_key": "good"}).json()
            assert r["added_models"] == 2 and r["test"]["ok"]
            assert st.store.providers["richp"]["models"] == ["ok", "or/gemma:free", "or/zero"]
            # gọi lại: không thêm trùng, báo còn 1 model trả phí chưa thêm (pricing input/output không rõ -> không free)
            r = c.post("/admin/api/providers/richp/sync-models", json={"mode": "free"}).json()
            assert r["added"] == [] and r["fetched"] == 6 and r["free"] == 3 and r["paid_left"] == 2 and r["free_only"]
            # lấy tất cả: thêm nốt model trả phí, vẫn bỏ whisper
            r = c.post("/admin/api/providers/richp/sync-models", json={"mode": "all"}).json()
            assert r["added"] == ["or/paid", "tg/input-output"] and r["paid_left"] == 0 and not r["free_only"]
            # fetch-models (hộp Sửa) vẫn trả đủ, miễn phí xếp trước, model audio-only bị loại
            got = c.post("/admin/api/providers/richp/fetch-models").json()["models"]
            assert got[:3] == ["or/gemma:free", "or/whisper-free", "or/zero"] and "or/lyria-audio" not in got
            # provider không tới được -> 502 có thông điệp, không phải 500
            st.store.upsert_provider({"id": "richp", "options": {"models_url": "http://127.0.0.1:9/nope"}})
            r = c.post("/admin/api/providers/richp/sync-models", json={})
            assert r.status_code == 502 and "Không lấy được" in r.json()["detail"]
    finally:
        st.store.delete_provider("richp")


def test_sync_models_unmarked_provider_takes_all(env):
    """Provider không đánh dấu model miễn phí (Groq, DeepSeek, provider tùy chỉnh...) -> lấy tất cả model chat."""
    st = env["st"]
    groq = st.store.providers["groq"]
    saved = {"base_url": groq["base_url"], "models": list(groq["models"]), "options": dict(groq["options"])}
    st.store.upsert_provider({"id": "groq", "base_url": env["up"] + "/oai/v1",
                              "options": {**saved["options"], "models_url": env["up"] + "/catalog/plain"}})
    try:
        with _admin(env) as c:
            r = c.post("/admin/api/providers/groq/connections", json={"api_key": "good"}).json()
            assert r["added_models"] == 3
            assert st.store.providers["groq"]["models"] == [*saved["models"], "ok", "p1", "p2"]
            assert st.store.providers["groq"]["models"][0] == saved["models"][0]  # giữ thứ tự ưu tiên của preset
            # provider tùy chỉnh (không free, không đánh dấu) cũng lấy tất cả, bỏ model giọng nói
            st.store.upsert_provider({"id": "plainp", "alias": "pp", "name": "Plain", "type": "openai", "models": ["ok"],
                                      "base_url": env["up"] + "/oai/v1", "options": {"models_url": env["up"] + "/catalog/plain"}})
            st.store.add_connection("plainp", "k", {"api_key": "good"})
            r = c.post("/admin/api/providers/plainp/sync-models", json={}).json()
            assert r["added"] == ["p1", "p2"] and r["paid_left"] == 0 and not r["free_only"]
            assert st.store.providers["plainp"]["models"] == ["ok", "p1", "p2"]
            assert c.post("/admin/api/providers/nope/sync-models", json={}).status_code == 404
    finally:
        for cid in [c["id"] for c in st.store.provider_connections("groq")]:
            st.store.delete_connection(cid)
        st.store.upsert_provider({"id": "groq", **saved})
        if "plainp" in st.store.providers:
            st.store.delete_provider("plainp")


def test_sync_models_codex_calls_backend(env):
    """Nút "↻ lấy model" với ChatGPT phải gọi /models của backend Codex (không phải trả lại danh sách đang có)."""
    st, mock = env["st"], env["mock"]
    saved = list(st.store.providers["codex"]["models"])
    try:
        with _admin(env) as c:
            before = mock.calls.get("codex-models", 0)
            r = c.post("/admin/api/providers/codex/sync-models", json={}).json()
            assert mock.calls["codex-models"] == before + 1
            assert r["added"] == ["gpt-new-a", "gpt-new-b"] and r["fetched"] == 3
            assert st.store.providers["codex"]["models"] == [*saved, "gpt-new-a", "gpt-new-b"]
            assert c.post("/admin/api/providers/codex/fetch-models").json()["models"] == ["gpt-new-a", "gpt-new-b", "gpt-ok"]
    finally:
        st.store.upsert_provider({"id": "codex", "models": saved})


def test_codex_param_error_does_not_drop_model(env):
    """400 lỗi tham số có chữ "model" + "not supported" KHÔNG được coi là model hỏng: không xóa model, không khóa tài khoản."""
    st = env["st"]
    saved = list(st.store.providers["codex"]["models"])
    cid = next(c["id"] for c in st.store.connections.values() if c["label"] == "chatgpt-1")
    st.store.upsert_provider({"id": "codex", "models": [*saved, "gpt-badparam"]})
    try:
        r = httpx.post(env["base"] + "/v1/chat/completions", headers={"Authorization": "Bearer master-test"},
                       json={"model": "cx/gpt-badparam", "messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 400 and "text.verbosity" in r.json()["error"]["message"]
        assert "gpt-badparam" in st.store.providers["codex"]["models"]
        assert st.health.available(cid)
        from unirouter.providers.codex import unsupported_model
        assert unsupported_model({"code": "unsupported_parameter"}, "Image input is not supported for this model.", "gpt-x") is None
        assert unsupported_model({}, "The 'gpt-5.5' model is not supported when using Codex with a ChatGPT account.", "gpt-5.5") == "gpt-5.5"
        assert unsupported_model({}, "The 'gpt-5.5' model is not supported ...", "gpt-6") is None  # nói về model khác
        assert unsupported_model({"code": "unsupported_model"}, "nope", "gpt-6") == "gpt-6"
    finally:
        st.store.upsert_provider({"id": "codex", "models": saved})


def test_codex_unsupported_model_effort_suffix_and_explicit_image(env):
    """Danh sách/auto_model có hậu tố effort vẫn được dọn; tạo ảnh với đích chỉ định cx/gpt-image thành công ngay dù model chat
    đầu tiên bị từ chối; request đến sau (race) vẫn được chuyển model."""
    st = env["st"]
    p = st.store.providers["codex"]
    saved_models, saved_opts = list(p["models"]), dict(p["options"])
    for c in st.store.connections.values():
        st.health.reset(c["id"])
    try:
        st.store.upsert_provider({"id": "codex", "models": ["gpt-gone-high", *saved_models],
                                  "options": {**saved_opts, "auto_model": "gpt-gone-high"}})
        r = httpx.post(env["base"] + "/v1/chat/completions", headers={"Authorization": "Bearer master-test"},
                       json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]})
        assert r.status_code == 200 and r.headers["x-unirouter-target"] == "cx/gpt-ok"
        p = st.store.providers["codex"]
        assert "gpt-gone-high" not in p["models"] and "auto_model" not in p["options"]
        # tạo ảnh: client chỉ định cx/gpt-image, model chat do provider tự chọn bị từ chối -> tự chọn model kế tiếp
        st.store.upsert_provider({"id": "codex", "models": ["gpt-gone", *saved_models], "options": {**saved_opts, "auto_model": "gpt-gone"}})
        r = httpx.post(env["base"] + "/v1/images/generations", headers={"Authorization": "Bearer master-test"},
                       json={"model": "cx/gpt-image", "prompt": "a cat"}, timeout=30)
        assert r.status_code == 200, r.text
        assert r.headers["x-unirouter-target"] == "cx/gpt-image" and "gpt-gone" not in st.store.providers["codex"]["models"]
        # race: target cũ còn trỏ model đã bị bỏ -> vẫn trả đích thay thế thay vì None
        from unirouter.providers.base import ProviderError, Target
        stale = Target(st.store.providers["codex"], "gpt-gone", "cx/gpt-gone", True)
        nxt = st.router._replace_model(stale, ProviderError(400, "x", "model", model="gpt-gone"), "chat")
        assert nxt is not None and nxt.label == "cx/gpt-ok"
        # client chỉ định đích danh model hỏng -> không đổi sang model khác
        stale = Target(st.store.providers["codex"], "gpt-gone", "cx/gpt-gone", False)
        assert st.router._replace_model(stale, ProviderError(400, "x", "model", model="gpt-gone"), "chat") is None
    finally:
        st.store.upsert_provider({"id": "codex", "models": saved_models, "options": saved_opts})


# ------------------------------------------------------------------ Gemini Web (cookie)
def test_gemini_web_chat(env):
    mock = env["mock"]
    before_rot = mock.gw_state["rotations"]
    r = oa(env).chat.completions.create(model="gmw/gemini-web", messages=[{"role": "user", "content": "chào"}])
    assert r.choices[0].message.content == "Xin chào từ Gemini Web."
    assert mock.calls["gw-stream"] >= 1
    assert mock.gw_state["rotations"] > before_rot  # lần đầu đã xoay cookie


def test_gemini_web_rotated_cookie_is_saved(env):
    st = env["st"]
    oa(env).chat.completions.create(model="gmw/gemini-web", messages=[{"role": "user", "content": "x"}])
    cid = next(c["id"] for c in st.store.connections.values() if c["label"] == "gw-1")
    sec = st.store.connection_secret(cid)
    # cookie mới từ RotateCookies phải được lưu lại (không mất khi restart)
    assert sec["cookies"].get("__Secure-1PSIDTS", "").startswith("rot-")
    assert sec["rotated_at"] > 0


def test_gemini_web_skipped_for_tools_in_auto(env):
    """auto: request có tools bỏ qua Gemini Web, dùng provider làm tool được."""
    st = env["st"]
    before = env["mock"].calls.get("gw-stream", 0)
    st.store.upsert_combo({"name": "autotool", "strategy": "priority", "targets": ["gmw/gemini-web", "mk/tool"]})
    r = oa(env).chat.completions.create(
        model="autotool", messages=[{"role": "user", "content": "weather"}],
        tools=[{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object"}}}])
    # phải rơi vào mk/tool (gemini-web bị bỏ qua), có tool_call
    assert r.choices[0].message.tool_calls
    assert env["mock"].calls.get("gw-stream", 0) == before
    st.store.delete_combo("autotool")


def test_gemini_web_explicit_tool_call_errors_gracefully(env):
    """Gọi đích danh gmw với tools -> provider báo lỗi, không crash."""
    with pytest.raises(openai.APIError):
        oa(env).chat.completions.create(
            model="gmw/gemini-web", messages=[{"role": "user", "content": "x"}],
            tools=[{"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}])


def test_gemini_web_bard_error_fallback(env):
    """BardErrorInfo -> scope target -> fallback sang provider khác trong combo."""
    st = env["st"]
    st.store.upsert_combo({"name": "gwfb", "strategy": "priority", "targets": ["gmw/gemini-web", "mk/ok"]})
    # prompt chứa FAILPROMPT khiến mock trả BardErrorInfo
    r = oa(env).chat.completions.create(model="gwfb", messages=[{"role": "user", "content": "FAILPROMPT please"}])
    assert r.choices[0].message.content == "Hello from ok"
    st.store.delete_combo("gwfb")


def test_gemini_web_dead_cookie_reported(env, admin):
    """Cookie bị /sorry/ (DEADPSID) -> endpoint dán cookie báo lỗi account, không crash."""
    r = admin.post("/admin/api/gemini-web/cookie",
                   json={"provider_id": "gemini-web", "cookie": "__Secure-1PSID=DEADPSID", "label": "dead acct"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False and body["status"] == 401
    st = env["st"]
    st.store.delete_connection(body["connection_id"])


def test_gemini_web_cookie_paste_endpoint(env, admin):
    r = admin.post("/admin/api/gemini-web/cookie",
                   json={"provider_id": "gemini-web", "cookie": "__Secure-1PSID=GOODPSID; SID=y", "label": "test acct"})
    assert r.status_code == 200
    assert r.json()["ok"] is True


# ------------------------------------------------------------------ Codex PKCE (dán callback)
def test_codex_pkce_login(env, admin):
    mock = env["mock"]
    start = admin.post("/admin/api/codex/pkce/start", json={"provider_id": "codex"})
    assert start.status_code == 200
    data = start.json()
    assert "authorize_url" in data and "code_challenge=" in data["authorize_url"]
    # lấy state từ authorize_url để dựng callback
    from urllib.parse import urlparse, parse_qs
    state = parse_qs(urlparse(data["authorize_url"]).query)["state"][0]
    cb = f"http://localhost:1455/auth/callback?code=good-code&state={state}"
    done = admin.post("/admin/api/codex/pkce/complete", json={"login_id": data["login_id"], "callback_url": cb})
    assert done.status_code == 200, done.text
    assert done.json()["ok"] is True
    assert mock.calls.get("pkce_exchange", 0) >= 1


def test_codex_pkce_bad_state(env, admin):
    start = admin.post("/admin/api/codex/pkce/start", json={}).json()
    cb = "http://localhost:1455/auth/callback?code=good-code&state=WRONG"
    r = admin.post("/admin/api/codex/pkce/complete", json={"login_id": start["login_id"], "callback_url": cb})
    assert r.status_code == 400


def test_gemini_web_model_mode_in_payload(env):
    """gemini-pro phải gửi mode 3 (inner[79]) cho web app."""
    import json as _json
    from urllib.parse import parse_qs
    st = env["st"]
    st.store.upsert_provider({"id": "gemini-web", "models": ["gemini-flash", "gemini-pro", "gemini-web"]})
    oa(env).chat.completions.create(model="gmw/gemini-pro", messages=[{"role": "user", "content": "x"}])
    freq = parse_qs(env["mock"].last_body["gw-stream"])["f.req"][0]
    inner = _json.loads(_json.loads(freq)[1])
    assert inner[79] == 3 and inner[41] == [1]  # Pro + chat tạm


def test_gemini_web_uploads_images(env):
    """Ảnh data: được upload rồi đính kèm vào inner[0][3]; tin chỉ có ảnh vẫn có prompt."""
    import base64 as _b64
    import json as _json
    from urllib.parse import parse_qs
    png = _b64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 32).decode()
    before = env["mock"].calls.get("gw-upload", 0)
    r = oa(env).chat.completions.create(model="gmw/gemini-web", messages=[{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png}"}}]}])
    assert r.choices[0].message.content == "Xin chào từ Gemini Web."
    assert env["mock"].calls["gw-upload"] == before + 1
    freq = parse_qs(env["mock"].last_body["gw-stream"])["f.req"][0]
    inner = _json.loads(_json.loads(freq)[1])
    assert inner[0][0].strip()  # không gửi prompt rỗng
    assert inner[0][3] == [[["/contrib_service/ttl_1d/mockimg"], "image_1.png"]]


def test_gemini_web_image_upload_cached(env):
    """Ảnh lặp lại (trong cùng request hoặc ở lượt sau) chỉ upload một lần."""
    import base64 as _b64
    import json as _json
    from urllib.parse import parse_qs
    url = "data:image/png;base64," + _b64.b64encode(b"\x89PNG\r\n\x1a\n" + b"cache-test" * 8).decode()
    img = {"type": "image_url", "image_url": {"url": url}}
    before = env["mock"].calls.get("gw-upload", 0)
    turn1 = [{"role": "user", "content": [{"type": "text", "text": "so sánh"}, img, img]}]
    oa(env).chat.completions.create(model="gmw/gemini-web", messages=turn1)
    assert env["mock"].calls["gw-upload"] == before + 1
    turn2 = turn1 + [{"role": "assistant", "content": "giống nhau"}, {"role": "user", "content": "chắc chưa?"}]
    oa(env).chat.completions.create(model="gmw/gemini-web", messages=turn2)
    assert env["mock"].calls["gw-upload"] == before + 1
    freq = parse_qs(env["mock"].last_body["gw-stream"])["f.req"][0]
    files = _json.loads(_json.loads(freq)[1])[0][3]
    assert [f[0] for f in files] == [["/contrib_service/ttl_1d/mockimg"]] * 2


def test_gemini_upload_ttl():
    from unirouter.providers.gemini_web import upload_ttl
    assert upload_ttl("/contrib_service/ttl_1d/abc") == 86400 * 0.8
    assert upload_ttl("/contrib_service/ttl_6h/abc") == 6 * 3600 * 0.8
    assert upload_ttl("/something/else") == 3600


def test_gemini_web_text_only_has_no_attachments(env):
    import json as _json
    from urllib.parse import parse_qs
    oa(env).chat.completions.create(model="gmw/gemini-web", messages=[{"role": "user", "content": "x"}])
    freq = parse_qs(env["mock"].last_body["gw-stream"])["f.req"][0]
    assert _json.loads(_json.loads(freq)[1])[0][3] is None


def test_gemini_web_unreadable_image_falls_back(env):
    """Ảnh không upload được (URL nội bộ) -> scope target -> combo chuyển sang provider khác."""
    st = env["st"]
    before = env["mock"].calls.get("gw-stream", 0)
    st.store.upsert_combo({"name": "gwimg", "strategy": "priority", "targets": ["gmw/gemini-web", "mk/ok"]})
    r = oa(env).chat.completions.create(model="gwimg", messages=[{"role": "user", "content": [
        {"type": "text", "text": "what is this"},
        {"type": "image_url", "image_url": {"url": "http://127.0.0.1/secret.png"}}]}])
    assert r.choices[0].message.content == "Hello from ok"
    assert env["mock"].calls.get("gw-stream", 0) == before
    st.store.delete_combo("gwimg")


def test_gemini_web_unknown_model_is_request_error(env):
    st = env["st"]
    st.store.upsert_provider({"id": "gemini-web", "models": ["gemini-flash", "gemini-web", "gemini-ultra-x"]})
    with pytest.raises(openai.BadRequestError):
        oa(env).chat.completions.create(model="gmw/gemini-ultra-x", messages=[{"role": "user", "content": "x"}])


def test_gemini_rich_markup_to_markdown():
    from unirouter.providers.gemini_web import clean_text
    raw = ('Hi\n<Section title="Greeting">\n<TextBox subtext="sin chow" text="Xin chào">\n</TextBox>\n</Section>\n'
           '<Elicitations message="More:">\n  <Elicitation label="a" query="a"/>\n</Elicitations>')
    out = clean_text(raw)
    assert "### Greeting" in out and "**Xin chào** (sin chow)" in out
    assert "Elicitation" not in out and "<" not in out


def test_gemini_cite_markers_removed():
    """Dấu [cite] Gemini chèn khi trả lời về file đính kèm bị dọn, cả khi đang stream dở."""
    from unirouter.providers.gemini_web import _safe_cut, clean_text
    out = clean_text("* Red circle[cite: 1]\n* [cite_start]Text: CAT 42 [cite: 1, 2].\n```\nx = a[cite: 1]\n```")
    assert out == "* Red circle\n* Text: CAT 42.\n```\nx = a[cite: 1]\n```"
    assert clean_text(_safe_cut("Red circle[cite: 1")) == "Red circle"


def test_keepalive_rotates_gemini_and_skips_fresh_codex(env):
    from tests.conftest import run_in_app
    from unirouter.keepalive import Keepalive
    st, mock = env["st"], env["mock"]
    ka = Keepalive(st.store)
    rot_before, refresh_before = mock.gw_state["rotations"], mock.calls.get("refresh", 0)
    run_in_app(env, ka._run_once())
    assert mock.gw_state["rotations"] > rot_before          # Gemini: đã xoay
    assert mock.calls.get("refresh", 0) == refresh_before   # Codex vừa refresh gần đây -> không đụng
    # Lượt kế tiếp ngay sau đó: không xoay lại (chưa tới hạn 9 phút), không tải trang lại
    rot_mid = mock.gw_state["rotations"]
    run_in_app(env, ka._run_once())
    assert mock.gw_state["rotations"] == rot_mid


def test_keepalive_stops_retrying_revoked_codex_refresh(monkeypatch):
    """Refresh token ChatGPT bị thu hồi -> keepalive không gọi lại mỗi 10 phút; đăng nhập lại thì chạy tiếp."""
    import asyncio
    from unirouter import keepalive as kmod
    from unirouter.providers.base import ProviderError

    secret = {"refresh_token": "rt-old", "refreshed_at": 0}
    calls = []

    class FakeStore:
        def connection_secret(self, cid):
            return secret

    async def fake_ensure(store, c, force=False):
        calls.append(secret["refresh_token"])
        if secret["refresh_token"] == "rt-old":
            raise ProviderError(401, "invalid_grant", "account", 10**7)

    monkeypatch.setattr(kmod.codex_auth, "ensure_access_token", fake_ensure)
    ka = kmod.Keepalive(FakeStore())
    c = {"id": "c1", "label": "x"}
    for _ in range(3):
        with pytest.raises(ProviderError) if not calls else contextlib.nullcontext():
            asyncio.run(ka._codex(c, 10**13))
    assert calls == ["rt-old"]
    secret["refresh_token"] = "rt-new"  # đăng nhập lại
    asyncio.run(ka._codex(c, 10**13))
    assert calls == ["rt-old", "rt-new"] and "c1" not in ka._dead_refresh


def test_gemini_web_cookie_update_chosen_account(env, admin):
    """'Dán cookie mới' cho tài khoản đã chọn -> cập nhật đúng tài khoản đó, không tạo bản mới."""
    st = env["st"]
    cid = next(c["id"] for c in st.store.connections.values() if c["label"] == "gw-1")
    n_before = len(st.store.provider_connections("gemini-web"))
    r = admin.post("/admin/api/gemini-web/cookie", json={"provider_id": "gemini-web", "connection_id": cid,
                                                         "cookie": "__Secure-1PSID=GOODPSID-NEWLOGIN; SID=z"})
    assert r.status_code == 200 and r.json()["connection_id"] == cid
    assert len(st.store.provider_connections("gemini-web")) == n_before
    assert st.store.connection_secret(cid)["cookies"]["__Secure-1PSID"] == "GOODPSID-NEWLOGIN"
    assert st.store.connections[cid]["label"] == "gw-1"


def test_gemini_web_streams_deltas(env):
    """Stream: phát phần mới thêm, ghép lại đúng câu trả lời; thẻ giao diện được đổi sang Markdown."""
    chunks = [c.choices[0].delta.content or "" for c in oa(env).chat.completions.create(
        model="gmw/gemini-web", messages=[{"role": "user", "content": "RICH please"}], stream=True)]
    parts = [c for c in chunks if c]
    assert len(parts) >= 2
    assert "".join(chunks) == "Hi\n### Greeting\nXin chào"


def test_gemini_web_self_heals_when_page_token_changes(env):
    """Token trang (at) đổi phía Google -> request đầu bị 400 -> tự tải lại trang và gửi lại, client vẫn OK."""
    mock, st = env["mock"], env["st"]
    # chỉ giữ một tài khoản Gemini để đếm số lần tải trang cho chính xác
    others = [c["id"] for c in st.store.provider_connections("gemini-web") if c["label"] != "gw-1" and c["enabled"]]
    for cid in others:
        st.store.update_connection(cid, {"enabled": False})
    oa(env).chat.completions.create(model="gmw/gemini-web", messages=[{"role": "user", "content": "x"}])
    mock.gw_state["at"] = "xsrf-tok-NEW"
    stale_before, app_before = mock.calls.get("gw-stale", 0), mock.calls.get("gw-app", 0)
    r = oa(env).chat.completions.create(model="gmw/gemini-web", messages=[{"role": "user", "content": "x"}])
    assert r.choices[0].message.content == "Xin chào từ Gemini Web."
    assert mock.calls.get("gw-stale", 0) == stale_before + 1   # đúng một lần bị từ chối
    assert mock.calls.get("gw-app", 0) == app_before + 1       # tải lại trang đúng một lần
    # request kế tiếp dùng token đã cache: không tải trang nữa
    oa(env).chat.completions.create(model="gmw/gemini-web", messages=[{"role": "user", "content": "y"}])
    assert mock.calls.get("gw-app", 0) == app_before + 1
    for cid in others:
        st.store.update_connection(cid, {"enabled": True})


def test_gemini_web_cookies_not_shared_between_accounts(env):
    """Cookie Set-Cookie của tài khoản A không được gửi kèm request của tài khoản B."""
    st = env["st"]
    st.store.add_connection("gemini-web", "gw-2", {"cookies": {"__Secure-1PSID": "OTHERPSID"}, "rotated_at": 0}, {"cookie_fp": "OTHER"})
    c2 = next(c for c in st.store.connections.values() if c["label"] == "gw-2")
    try:
        from tests.conftest import run_in_app
        from unirouter.providers import gemini_web_auth as gwa
        sess = run_in_app(env, gwa.ensure_session(st.store, c2, None, force_rotate=True, refresh_page=True))
        assert sess["cookies"]["__Secure-1PSID"] == "OTHERPSID"
        # cookie xoay của gw-2 nằm trong secret của gw-2, không rò sang gw-1
        c1 = next(c for c in st.store.connections.values() if c["label"] == "gw-1")
        assert st.store.connection_secret(c1["id"])["cookies"]["__Secure-1PSID"] != "OTHERPSID"
    finally:
        st.store.delete_connection(c2["id"])
        st.forget_connection(c2["id"])


def test_gemini_rotation_ignores_deletions_and_foreign_cookies():
    """Xoay cookie chỉ ghi các cookie *PSIDTS/*PSIDCC; cookie xóa hoặc của accounts.google.com bị bỏ qua."""
    from unirouter.providers.gemini_web_auth import _merge_set_cookie

    class H:
        def get_list(self, _):
            return ["__Secure-1PSID=EXPIRED; Max-Age=0; Path=/",
                    "__Secure-3PSIDTS=old; Expires=Mon, 01 Jan 1990 00:00:00 GMT",
                    "__Host-GAPS=x; Path=/",
                    "__Secure-1PSIDTS=sidts-NEW; Domain=.google.com; Path=/; Secure"]

    class R:
        headers = H()

    cookies = {"__Secure-1PSID": "keep", "__Secure-3PSIDTS": "keep3", "__Secure-1PSIDTS": "old1"}
    assert _merge_set_cookie(cookies, R()) is True
    assert cookies == {"__Secure-1PSID": "keep", "__Secure-3PSIDTS": "keep3", "__Secure-1PSIDTS": "sidts-NEW"}


def test_gemini_restores_last_good_cookies_after_bad_rotation(env):
    """Một lần xoay làm phiên bị đăng xuất -> tự quay về bộ cookie chạy tốt gần nhất, client vẫn được trả lời."""
    st, mock = env["st"], env["mock"]
    c = next(x for x in st.store.connections.values() if x["label"] == "gw-1")
    others = [x["id"] for x in st.store.provider_connections("gemini-web") if x["id"] != c["id"] and x["enabled"]]
    for cid in others:
        st.store.update_connection(cid, {"enabled": False})
    try:
        oa(env).chat.completions.create(model="gmw/gemini-web", messages=[{"role": "user", "content": "x"}])
        good = st.store.connection_secret(c["id"])["cookies_good"]
        assert good["__Secure-1PSID"] == st.store.connection_secret(c["id"])["cookies"]["__Secure-1PSID"]
        # lần xoay kế tiếp "xấu", và token trang hết hạn nên phải tải lại trang
        mock.gw_state["poison_rotate"] = True
        sec = st.store.connection_secret(c["id"])
        st.store.update_connection_secret(c["id"], {**sec, "rotated_at": 0})
        from unirouter.providers import gemini_web_auth as gwa
        gwa.invalidate(c["id"])
        rot_before, app_before = mock.gw_state["rotations"], mock.calls.get("gw-app", 0)
        r = oa(env).chat.completions.create(model="gmw/gemini-web", messages=[{"role": "user", "content": "x"}])
        assert r.choices[0].message.content == "Xin chào từ Gemini Web."
        assert mock.gw_state["rotations"] > rot_before            # lần xoay "xấu" thật sự đã chạy
        assert mock.calls.get("gw-app", 0) >= app_before + 2      # trang bị đăng xuất, rồi thử bộ cookie tốt
        now = st.store.connection_secret(c["id"])["cookies"]
        assert now == good                         # đã khôi phục đúng bộ tốt
        assert now["__Secure-1PSID"] != "EXPIRED"  # cookie xóa không bao giờ được ghi
        assert not st.store.connections[c["id"]].get("last_error")
    finally:
        mock.gw_state["poison_rotate"] = False
        for cid in others:
            st.store.update_connection(cid, {"enabled": True})


def test_gemini_signed_out_message_is_specific(env, admin):
    r = admin.post("/admin/api/gemini-web/cookie", json={"provider_id": "gemini-web", "cookie": "SID=only"})
    assert r.status_code == 400  # thiếu __Secure-1PSID: từ chối ngay
    mock = env["mock"]
    mock.gw_state["cookie_dead"] = True
    try:
        r = admin.post("/admin/api/gemini-web/cookie",
                       json={"provider_id": "gemini-web", "cookie": "__Secure-1PSID=SIGNEDOUT; SID=a", "label": "so"})
        assert r.status_code == 200 and r.json()["ok"] is False
        assert "đăng xuất" in r.json()["error"]
    finally:
        mock.gw_state["cookie_dead"] = False
        st = env["st"]
        for c in list(st.store.provider_connections("gemini-web")):
            if c["label"] == "so":
                st.store.delete_connection(c["id"])


def test_gemini_cookie_lifetime_is_recorded(env, admin):
    """Dán cookie -> bắt đầu đo; còn chạy -> ghi mốc; Google từ chối xoay -> kiểm tra ngay, ghi lúc chết;
    dán cookie mới -> phiên cũ vào lịch sử với tuổi thọ."""
    from tests.conftest import run_in_app
    from unirouter.keepalive import Keepalive
    from unirouter.providers import gemini_web_auth as gwa
    st, mock = env["st"], env["mock"]
    r = admin.post("/admin/api/gemini-web/cookie",
                   json={"provider_id": "gemini-web", "cookie": "__Secure-1PSID=LIFE1; SID=a", "label": "life"})
    cid = r.json()["connection_id"]
    try:
        sess = st.store.connections[cid]["meta"]["session"]
        assert sess["started"] and sess["last_ok"] and not sess["died"]

        # 2 ngày sau: Google đăng xuất phiên. Keepalive xoay -> bị từ chối -> kiểm tra ngay -> ghi lúc chết.
        sec = st.store.connection_secret(cid)
        st.store.update_connection_secret(cid, {**sec, "rotated_at": 0})
        meta = st.store.connections[cid]["meta"]
        meta["session"]["started"] -= 2 * 86400 * 1000
        st.store.update_connection_meta(cid, meta)
        mock.gw_state["cookie_dead"] = True
        ka = Keepalive(st.store)
        ka._validated[cid] = 10 ** 15  # chưa tới lượt kiểm tra mỗi giờ: phải nhờ tín hiệu xoay thất bại
        run_in_app(env, ka._gemini(st.store.connections[cid], gwa._now()))
    except Exception as e:  # keepalive báo lỗi qua ProviderError là đúng
        assert "đăng xuất" in str(e)
    finally:
        mock.gw_state["cookie_dead"] = False
    try:
        sess = st.store.connections[cid]["meta"]["session"]
        assert sess["died"] and sess["reason"] == "signed_out"
        assert sess["died"] - sess["started"] >= 2 * 86400 * 1000

        view = next(c for p in admin.get("/admin/api/providers").json()["data"] for c in p["connections"] if c["id"] == cid)
        assert view["session"]["died"] == sess["died"]

        # Dán cookie mới: phiên cũ vào lịch sử, phiên mới bắt đầu đo lại
        admin.post("/admin/api/gemini-web/cookie", json={"provider_id": "gemini-web", "connection_id": cid,
                                                         "cookie": "__Secure-1PSID=LIFE2; SID=b"})
        meta = st.store.connections[cid]["meta"]
        assert meta["history"][0]["end"] == "died" and meta["history"][0]["died"] == sess["died"]
        assert not meta["session"]["died"] and meta["session"]["last_ok"]
    finally:
        st.store.delete_connection(cid)


# ------------------------------------------------------------------ nguồn trả lời theo API key
def test_key_provider_order_and_only(env):
    st = env["st"]
    targets = [t for t in st.router.resolve("ok")[0] if t.provider["id"] in ("mock", "mock2")]
    assert [t.provider["id"] for t in targets] == ["mock", "mock2"]
    prefer = {"providers": ["mock2"], "provider_mode": "prefer"}
    assert [t.provider["id"] for t in st.router.for_key(targets, prefer)] == ["mock2", "mock"]
    only = {"providers": ["mock2"], "provider_mode": "only"}
    assert [t.provider["id"] for t in st.router.for_key(targets, only)] == ["mock2"]
    order = {"providers": ["mock2", "mock"], "provider_mode": "only"}
    assert [t.provider["id"] for t in st.router.for_key(targets, order)] == ["mock2", "mock"]
    auto, _ = st.router.resolve("auto")
    assert [t.provider["id"] for t in st.router.for_key(auto, only)] == ["mock2"]


def test_key_pinned_to_one_provider(env):
    st = env["st"]
    raw = st.store.create_key("pinned", None, 0, ["mock2"], "only")
    c = oa(env, raw)
    r = c.chat.completions.create(model="ok", messages=[{"role": "user", "content": "hi"}])
    assert r.choices[0].message.content == "Hello from ok"
    st.usage.flush()
    row = st.store.q("SELECT provider FROM usage WHERE key_name='pinned' ORDER BY id DESC LIMIT 1")[0]
    assert row["provider"] == "mock2"
    with pytest.raises(openai.PermissionDeniedError):  # đích danh nguồn khác -> từ chối, không lách
        c.chat.completions.create(model="mk/ok", messages=[{"role": "user", "content": "hi"}])
    ids = [m.id for m in c.models.list().data]
    assert "mk2/ok" in ids and not any(i.startswith("mk/") for i in ids)


def test_key_providers_admin_api(env, admin):
    r = admin.post("/admin/api/keys", json={"name": "kp", "providers": ["mock2", "mock"], "provider_mode": "prefer"})
    assert r.status_code == 200
    k = next(k for k in admin.get("/admin/api/keys").json()["data"] if k["name"] == "kp")
    assert k["providers"] == ["mock2", "mock"] and k["provider_mode"] == "prefer"
    assert admin.patch(f"/admin/api/keys/{k['id']}", json={"providers": ["nope"]}).status_code == 400
    assert admin.patch(f"/admin/api/keys/{k['id']}", json={"provider_mode": "bad"}).status_code == 400
    assert admin.patch(f"/admin/api/keys/{k['id']}", json={"providers": []}).status_code == 200
    k = next(k for k in admin.get("/admin/api/keys").json()["data"] if k["name"] == "kp")
    assert k["providers"] is None
    assert admin.post("/admin/api/keys", json={"name": "x", "providers": ["nope"]}).status_code == 400


def test_key_providers_migrates_old_db(tmp_path):
    import sqlite3
    from unirouter.db import Store
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE api_keys (id TEXT PRIMARY KEY, name TEXT NOT NULL, key_hash TEXT NOT NULL UNIQUE, "
                "prefix TEXT NOT NULL, allowed_models TEXT, rpm INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL "
                "DEFAULT 1, last_used_at INTEGER, created_at INTEGER NOT NULL)")
    con.execute("INSERT INTO api_keys (id,name,key_hash,prefix,created_at) VALUES ('a','old','h','sk-uni-x',1)")
    con.commit()
    con.close()
    store = Store(str(path))
    k = store.keys["h"]
    assert k["providers"] is None and k["provider_mode"] == "only"


def test_body_limit(env):
    import httpx
    from unirouter import config as _cfg
    big = "x" * int(_cfg.MAX_BODY_MB * 1024 * 1024 + 10)
    r = httpx.post(env["base"] + "/v1/chat/completions", headers={"Authorization": "Bearer master-test"},
                   json={"model": "mk/ok", "messages": [{"role": "user", "content": big}]}, timeout=30)
    assert r.status_code == 413
    assert "MB" in r.json()["error"]["message"]
    # Anthropic format giữ đúng định dạng lỗi
    r = httpx.post(env["base"] + "/v1/messages", headers={"x-api-key": "master-test"},
                   json={"model": "mk/ok", "max_tokens": 5, "messages": [{"role": "user", "content": big}]}, timeout=30)
    assert r.status_code == 413 and r.json()["type"] == "error"


def test_admin_static_assets_served(env):
    import re
    import httpx
    html = httpx.get(env["base"] + "/admin").text
    assets = re.findall(r'/admin/static/([\w.-]+)\?v=([\w.]+)', html)
    assert {a for a, _ in assets} >= {"admin.css", "core.js", "providers.js", "admin.js"}
    assert all(v != "__VER__" for _, v in assets)
    for name, _ in assets:
        r = httpx.get(env["base"] + f"/admin/static/{name}")
        assert r.status_code == 200 and r.text.strip(), name
        assert ("javascript" if name.endswith(".js") else "css") in r.headers["content-type"]
    assert httpx.get(env["base"] + "/admin/static/..%2Fadmin.html").status_code == 404
    assert httpx.get(env["base"] + "/admin/static/nope.js").status_code == 404


def test_usage_hourly_matches_raw(env):
    """Bảng usage_hourly tổng hợp lúc ghi phải khớp nhật ký thô; Tổng quan 24 giờ đọc từ bảng này."""
    st = env["st"]
    oa(env).chat.completions.create(model="mk/ok", messages=[{"role": "user", "content": "x"}])
    st.usage.flush()
    raw = st.store.q("SELECT COUNT(*) n, SUM(CASE WHEN status<400 THEN 1 ELSE 0 END) ok, "
                     "SUM(COALESCE(input_tokens,0)) inp FROM usage")[0]
    agg = st.store.q("SELECT SUM(n) n, SUM(ok) ok, SUM(inp) inp FROM usage_hourly")[0]
    assert (raw["n"], raw["ok"], raw["inp"]) == (agg["n"], agg["ok"], agg["inp"])
    s24 = st.usage.stats(24)
    s1 = st.usage.stats(1)
    assert s24["total"]["n"] >= s1["total"]["n"] > 0 and s24["bucket_ms"] == 3600_000 and s1["bucket_ms"] == 300_000
    assert any(r["provider"] == "mock" and r["model"] == "ok" for r in s24["by_model"])
    assert any(r["key_name"] == "master" for r in s24["by_key"])
    # DB cũ không có usage_hourly: backfill một lần từ nhật ký thô
    st.store.x("DELETE FROM usage_hourly")
    st.store._backfill_hourly()
    agg2 = st.store.q("SELECT SUM(n) n, SUM(ok) ok FROM usage_hourly")[0]
    assert (agg2["n"], agg2["ok"]) == (raw["n"], raw["ok"])
