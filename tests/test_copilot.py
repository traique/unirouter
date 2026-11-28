"""Provider Microsoft Copilot: chat qua WebSocket giả lập, làm mới token, ảnh vào/ra, xếp hàng theo tài khoản."""
from __future__ import annotations

import base64
import json
import threading
import time

import openai
import pytest


def oa(env, retries: int = 2):
    return openai.OpenAI(base_url=env["base"] + "/v1", api_key="master-test", max_retries=retries)


def test_copilot_chat_refreshes_rejected_token(env):
    """Token đầu bị hub từ chối (403) -> làm mới bằng refresh token rồi gửi lại, không phát trùng."""
    mock = env["mock"]
    before = mock.cp_state["refreshes"]
    r = oa(env).chat.completions.create(model="cp/copilot-auto", messages=[{"role": "user", "content": "chào"}])
    assert r.choices[0].message.content == "Xin chào từ Copilot."
    assert mock.cp_state["refreshes"] == before + 1
    st = env["st"]
    cid = next(c["id"] for c in st.store.connections.values() if c["label"] == "cp-1")
    sec = st.store.connection_secret(cid)
    assert sec["access_token"].startswith("ey") and sec["refresh_token"].startswith("cp-rt-")
    assert st.store.connections[cid]["meta"].get("email") == "cp@example.com"


def test_copilot_retries_when_turn_reports_unauthorized(env):
    """Hub báo token không hợp lệ trong kết quả lượt chat (chưa có chữ): làm mới token, mở socket mới, trả lời đúng."""
    mock = env["mock"]
    mock.cp_state["authfail_done"] = False
    refreshes, hubs = mock.cp_state["refreshes"], mock.calls.get("cp-hub", 0)
    r = oa(env, 0).chat.completions.create(model="cp/copilot-auto", messages=[{"role": "user", "content": "AUTHFAIL"}])
    assert r.choices[0].message.content == "Xin chào từ Copilot."
    assert mock.cp_state["refreshes"] == refreshes + 1
    assert mock.calls["cp-hub"] == hubs + 2


def test_copilot_stream_and_tone(env):
    chunks = list(oa(env).chat.completions.create(model="cp/copilot-quick", stream=True,
                                                  messages=[{"role": "user", "content": "chào"}]))
    text = "".join(c.choices[0].delta.content or "" for c in chunks)
    assert text == "Xin chào từ Copilot."
    assert env["mock"].last_body["cp-frame"]["arguments"][0]["tone"] == "Chat"
    q = env["mock"].last_body["cp-query"]
    assert q["licenseType"] == "Premium" and q["XRoutingParameterSessionKey"] == env["mock"].CP_OID


def test_copilot_deep_reasoning(env):
    r = oa(env).chat.completions.create(model="cp/copilot-deep", messages=[{"role": "user", "content": "x"}])
    assert env["mock"].last_body["cp-frame"]["arguments"][0]["tone"] == "Reasoning"
    assert r.choices[0].message.content == "Xin chào từ Copilot."
    assert getattr(r.choices[0].message, "reasoning_content", None) == "Thinking about it carefully"


def test_copilot_effort_suffix_and_body(env):
    oa(env).chat.completions.create(model="cp/copilot-auto-high", messages=[{"role": "user", "content": "x"}])
    assert env["mock"].last_body["cp-frame"]["arguments"][0]["tone"] == "Reasoning"
    oa(env).chat.completions.create(model="cp/copilot", messages=[{"role": "user", "content": "x"}],
                                    reasoning_effort="minimal")
    assert env["mock"].last_body["cp-frame"]["arguments"][0]["tone"] == "Chat"
    # tên model tường minh thắng reasoning_effort
    oa(env).chat.completions.create(model="cp/copilot-deep", messages=[{"role": "user", "content": "x"}],
                                    reasoning_effort="none")
    assert env["mock"].last_body["cp-frame"]["arguments"][0]["tone"] == "Reasoning"


def test_copilot_prompt_flattens_history(env):
    oa(env).chat.completions.create(model="cp/copilot-auto", messages=[
        {"role": "system", "content": "Trả lời ngắn"}, {"role": "user", "content": "A"},
        {"role": "assistant", "content": "B"}, {"role": "user", "content": "C"}])
    text = env["mock"].last_body["cp-frame"]["arguments"][0]["message"]["text"]
    assert "[System]: Trả lời ngắn" in text and "[Assistant]: B" in text and text.endswith("C")
    assert env["mock"].last_body["cp-frame"]["arguments"][0]["isStartOfSession"] is True


def test_copilot_uploads_images(env):
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 32).decode()
    before = env["mock"].calls.get("cp-upload", 0)
    img = {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png}"}}
    r = oa(env).chat.completions.create(model="cp/copilot-auto", messages=[{"role": "user", "content": [img, img]}])
    assert r.choices[0].message.content == "Xin chào từ Copilot."
    assert env["mock"].calls["cp-upload"] == before + 1  # ảnh trùng chỉ upload một lần
    arg = env["mock"].last_body["cp-frame"]["arguments"][0]
    ann = arg["message"]["messageAnnotations"]
    assert len(ann) == 2 and ann[0]["messageAnnotationType"] == "ImageFile" and ann[0]["id"].startswith("doc-")
    assert "flux_v3_gptv_enable_upload_multi_image_in_turn_wo_ch" in arg["optionsSets"]
    assert arg["message"]["text"]  # chỉ có ảnh vẫn có prompt


def test_copilot_unreadable_image_falls_back(env):
    st = env["st"]
    before = env["mock"].calls.get("cp-hub", 0)
    st.store.upsert_combo({"name": "cpimg", "strategy": "priority", "targets": ["cp/copilot-auto", "mk/ok"]})
    r = oa(env).chat.completions.create(model="cpimg", messages=[{"role": "user", "content": [
        {"type": "text", "text": "what"}, {"type": "image_url", "image_url": {"url": "http://127.0.0.1/x.png"}}]}])
    assert r.choices[0].message.content == "Hello from ok"
    assert env["mock"].calls.get("cp-hub", 0) == before
    st.store.delete_combo("cpimg")


def test_copilot_skipped_for_tools_in_auto(env):
    st = env["st"]
    before = env["mock"].calls.get("cp-hub", 0)
    st.store.upsert_combo({"name": "cptool", "strategy": "priority", "targets": ["cp/copilot-auto", "mk/tool"]})
    r = oa(env).chat.completions.create(
        model="cptool", messages=[{"role": "user", "content": "weather"}],
        tools=[{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object"}}}])
    assert r.choices[0].message.tool_calls
    assert env["mock"].calls.get("cp-hub", 0) == before
    st.store.delete_combo("cptool")
    with pytest.raises(openai.APIError):
        oa(env).chat.completions.create(model="cp/copilot-auto", messages=[{"role": "user", "content": "x"}],
                                        tools=[{"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}])


def test_copilot_turn_error_falls_back(env):
    st = env["st"]
    st.store.upsert_combo({"name": "cpfb", "strategy": "priority", "targets": ["cp/copilot-auto", "mk/ok"]})
    r = oa(env).chat.completions.create(model="cpfb", messages=[{"role": "user", "content": "FAILTURN"}])
    assert r.choices[0].message.content == "Hello from ok"
    st.store.delete_combo("cpfb")


def test_copilot_captcha_locks_account(env):
    st = env["st"]
    cid = next(c["id"] for c in st.store.connections.values() if c["label"] == "cp-1")
    with pytest.raises(openai.APIError) as e:
        oa(env, 0).chat.completions.create(model="cp/copilot-auto", messages=[{"role": "user", "content": "CAPTCHA"}])
    assert "xác minh" in str(e.value)
    assert st.health.wait_seconds(cid) > 3000
    st.health.reset(cid)
    st.store.set_connection_error(cid, None)


def test_copilot_serializes_per_account(env):
    """Hai request cùng tài khoản chạy lần lượt (socket Copilot không chịu song song), cả hai đều thành công."""
    mock = env["mock"]
    mock.cp_state["max_active"] = 0
    out: list = []

    def one():
        try:
            out.append(oa(env).chat.completions.create(model="cp/copilot-auto",
                                                       messages=[{"role": "user", "content": "SLOWCP"}]).choices[0].message.content)
        except Exception as e:  # noqa: BLE001
            out.append(e)
    ts = [threading.Thread(target=one) for _ in range(2)]
    t0 = time.time()
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert out == ["Xin chào từ Copilot."] * 2
    assert mock.cp_state["max_active"] == 1
    assert time.time() - t0 >= 1.5


def test_copilot_image_generation(env):
    r = oa(env).images.generate(model="cp/copilot-auto", prompt="a cat IMAGEGEN", response_format="b64_json")
    assert r.data[0].b64_json == env["mock"].PNG_B64
    assert r.data[0].revised_prompt == "a cat IMAGEGEN"  # ảnh data: không có caption -> dùng prompt
    assert "Generate an image" in env["mock"].last_body["cp-frame"]["arguments"][0]["message"]["text"]


def test_copilot_in_models_list(env):
    ids = [m.id for m in oa(env).models.list().data]
    assert "cp/copilot-auto" in ids and "cp/copilot-deep" in ids


def test_copilot_import_token_json(env, admin):
    mock = env["mock"]
    tok = {"access_token": mock.cp_access_token(), "refresh_token": "cp-rt-imp", "oid": "22222222-2222-4222-8222-222222222222",
           "anchor": "Oid:22222222-2222-4222-8222-222222222222@t", "expires_at": time.time() + 7 * 3600, "saved_at": time.time()}
    r = admin.post("/admin/api/copilot/import", json={"provider_id": "ms-copilot", "text": json.dumps(tok), "label": "cp-import"})
    assert r.status_code == 200, r.text
    cid = r.json()["connection_id"]
    st = env["st"]
    sec = st.store.connection_secret(cid)
    assert sec["oid"] == tok["oid"] and sec["expires_at"] > time.time() * 1000 + 6 * 3600_000
    # dán lại cùng tài khoản -> cập nhật, không thêm bản trùng
    r2 = admin.post("/admin/api/copilot/import", json={"provider_id": "ms-copilot", "text": json.dumps(tok)})
    assert r2.json()["connection_id"] == cid
    st.store.delete_connection(cid)
    st.forget_connection(cid)


def test_copilot_import_refresh_token_only(env, admin):
    """Chỉ có refresh token: đổi ngay lấy access token, oid lấy từ client_info/JWT."""
    r = admin.post("/admin/api/copilot/import", json={"provider_id": "ms-copilot", "text": "cp-rt-raw"})
    assert r.status_code == 200, r.text
    st = env["st"]
    cid = r.json()["connection_id"]
    sec = st.store.connection_secret(cid)
    assert sec["oid"] == env["mock"].CP_OID and sec["access_token"].startswith("ey")
    st.store.delete_connection(cid)
    st.forget_connection(cid)


def test_copilot_import_dead_refresh_token(env, admin):
    r = admin.post("/admin/api/copilot/import", json={"provider_id": "ms-copilot", "text": "cp-dead"})
    assert r.status_code == 502 and "invalid_grant" in r.json()["detail"]


def test_copilot_dead_refresh_token_blocks_account(env):
    """Refresh token bị thu hồi: tài khoản bị khóa dài, auto chuyển nguồn khác, keepalive không thử lại."""
    from tests.conftest import run_in_app
    st = env["st"]
    conn = st.store.add_connection("ms-copilot", "cp-dead", {"access_token": "cp-old", "refresh_token": "cp-dead",
                                                          "oid": env["mock"].CP_OID, "expires_at": 0, "refreshed_at": 0})
    try:
        before = env["mock"].cp_state["refreshes"]
        from unirouter.providers.base import ProviderError
        with pytest.raises(ProviderError):
            run_in_app(env, st.keepalive._copilot(st.store.connections[conn["id"]], int(time.time() * 1000)))
        run_in_app(env, st.keepalive._copilot(st.store.connections[conn["id"]], int(time.time() * 1000)))  # không gọi lại
        assert env["mock"].cp_state["refreshes"] == before + 1
    finally:
        st.store.delete_connection(conn["id"])
        st.forget_connection(conn["id"])


def test_copilot_parse_import_variants():
    from unirouter.providers import copilot_auth as ca
    s = ca.parse_import("rt-x 11111111-1111-4111-8111-111111111111")
    assert s["refresh_token"] == "rt-x" and s["oid"].startswith("1111") and s["anchor"].startswith("Oid:")
    with pytest.raises(ValueError):
        ca.parse_import("rt-x not-a-uuid")
    with pytest.raises(ValueError):
        ca.parse_import("{}")
    s = ca.parse_import(json.dumps({"auth": {"refresh_token": "rt", "anchor": "Oid:22222222-2222-4222-8222-222222222222@t"}}))
    assert s["oid"] == "22222222-2222-4222-8222-222222222222"


def test_copilot_turn_parser_fixture():
    """Parser đọc đúng bản ghi thật (rút gọn) của copilot.com: delta, bản chụp, ảnh, suy nghĩ."""
    from unirouter.providers.copilot_protocol import TurnParser, split_records
    recs = [
        {"type": 1, "target": "update", "arguments": [{"conversationId": "c1", "messages": [
            {"author": "bot", "text": "Hang on…", "messageType": "Progress", "contentOrigin": "EarlyProgress"}]}]},
        {"type": 1, "target": "update", "arguments": [{"messages": [
            {"author": "bot", "text": "Step 1", "messageType": "Progress", "contentOrigin": "ChainOfThoughtSummary", "messageId": "m"}]}]},
        {"type": 1, "target": "update", "arguments": [{"messages": [{"author": "bot", "text": "Hel", "messageType": "Chat"}]}]},
        {"type": 1, "target": "update", "arguments": [{"writeAtCursor": "lo"}]},
        {"type": 1, "target": "update", "arguments": [{"messages": [{"author": "bot", "text": "Hello", "messageType": "Chat", "isLastUpdate": True}]}]},
        {"type": 2, "invocationId": "0", "item": {"result": {"value": "Success"}, "messages": [
            {"author": "bot", "text": "Hello world", "messageType": "Chat",
             "contentGenerationProgressList": [{"contentType": "image", "status": 2, "captions": ["cap"],
                                                "ImageReferenceUrls": ["https://x/img.png"]}]}]}},
        {"type": 3, "invocationId": "0"},
    ]
    p = TurnParser()
    events = []
    for r in recs:
        events.extend(p.feed(r))
    text = "".join(e["text"] for e in events if e["type"] == "text")
    assert text == "Hello world" and p.done and not p.error and p.conversation_id == "c1"
    assert [e["text"] for e in events if e["type"] == "reasoning"] == ["Step 1"]
    assert [e["url"] for e in events if e["type"] == "image"] == ["https://x/img.png"]
    assert split_records(b'{"a":1}\x1enot json\x1e{"b":2}\x1e') == [{"a": 1}, {"b": 2}]


def test_copilot_classify_turn_error():
    from unirouter.providers.copilot import classify_turn_error, resolve_tone
    from unirouter.providers.base import ProviderError
    assert classify_turn_error("Cloudflare turnstile challenge").scope == "account"
    assert classify_turn_error("Unauthorized token").status == 401
    assert classify_turn_error("Request throttled").status == 429
    assert classify_turn_error("weird").scope == "target"
    # "token" trong lỗi độ dài không phải lỗi đăng nhập; "generate" chứa "rate" nhưng không phải bị giới hạn
    long = classify_turn_error("Request exceeds token limit")
    assert (long.status, long.scope) == (413, "target")
    assert classify_turn_error("Failed to generate a response").scope == "target"
    assert classify_turn_error("Rate limit reached for this account").status == 429
    assert resolve_tone("copilot-think") == "Reasoning" and resolve_tone("copilot-fast") == "Chat"
    with pytest.raises(ProviderError):
        resolve_tone("gpt-4o")
