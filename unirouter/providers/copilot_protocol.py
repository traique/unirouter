"""Giao thức chat của copilot.com (Microsoft Copilot cá nhân): hằng số + dựng frame + đọc record.

Chuyển thể từ `copilot/protocol.py` của Windows-Copilot-API (sums001, giấy phép MIT, bản fork
1823616178/copilot-server). Đây là file DUY NHẤT chứa hằng số giao thức: khi Microsoft đổi, cập nhật
ở đây. Cách bắt lại: mở copilot.com, DevTools → Network → WS, xem frame `chat` và URL socket.

copilot.com chạy trên nền Microsoft 365 Copilot. Chat là WebSocket SignalR (JSON hub protocol) tới
``wss://substrate.office.com/m365Copilot/Chathub/<oid>@<tenant>``, xác thực bằng access token MSAL
(scope ``substrate.office.com/sydney``) đặt trong query ``access_token``. Mỗi record là JSON kết thúc
bằng ``\\x1e``:

    -> {"protocol":"json","version":1}                     handshake
    <- {}
    -> {"type":6}                                          ping
    -> {"type":4,"target":"chat","invocationId":"0","arguments":[CHAT_ARGUMENT]}
    <- {"type":1,"target":"update","arguments":[{"messages":[...]}]}      khối đầu
    <- {"type":1,"target":"update","arguments":[{"writeAtCursor":"..."}]} delta chữ
    <- {"type":2,"invocationId":"0","item":{...,"result":{"value":"Success"}}}
    <- {"type":3,"invocationId":"0"}                        xong

Conversation id do client chọn (UUID mới mỗi request: UniRouter gửi cả lịch sử hội thoại trong prompt).
"""
from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Iterator
from datetime import datetime
from typing import Any

CHATHUB_URL = "wss://substrate.office.com/m365Copilot/Chathub/{oid}@{tenant}"
# Tài khoản Microsoft cá nhân (MSA) đi qua tenant này.
MSA_TENANT = "84df9e7f-e9f6-40af-b435-aaaaaaaaaaaa"
RECORD_SEPARATOR = "\x1e"

# --- xác thực: token chat được cấp qua MSAL broker của copilot.com -------------
TOKEN_URL = "https://login.microsoftonline.com/9188040d-6c67-4c5b-b112-36a304b66dad/oauth2/v2.0/token"
CHAT_CLIENT_ID = "c0ab8ce9-e9a0-42e7-b064-33d422df41f1"
CHAT_REDIRECT_URI = "brk-multihub://outlook.office.com"
BROKER_CLIENT_ID = "4765445b-32c6-49b0-83e6-1d93765276ca"
BROKER_REDIRECT_URI = "https://copilot.com/spalanding"
CHAT_SCOPE = "https://substrate.office.com/sydney/v2/.default openid profile offline_access"
TOKEN_ORIGIN = "https://copilot.com"  # refresh token của SPA chỉ đổi được khi gửi cross-origin
ORIGIN = "https://copilot.com"

# --- query string của socket (ngoài id từng lượt và token) ----------------------
LICENSES = ("Premium", "Free")  # Copilot Pro / Microsoft 365 Personal-Family: Premium; tài khoản thường: Free


def hub_params(license_type: str = "Premium") -> dict[str, str]:
    lic = license_type if license_type in LICENSES else "Premium"
    return {
        "source": '"officeweb"',
        "product": "Office",
        "agentHost": "Bizchat.FullScreen",
        "licenseType": lic,
        "isEdu": "false",
        "agent": "web",
        "scenario": f"OfficeWeb{lic}ConsumerCopilot",
    }


# Cờ tính năng web client gửi trên URL socket, phát lại nguyên văn.
VARIANTS = (
    "EnableMcpServerWidgets,feature.EnableMcpServerWidgets,feature.EnableImageGenSystemCapacityThrottled,"
    "feature.EnableLuForChatCIQ,feature.enableChatCIQPlugin,EnableRequestPlugins,feature.EnableSensitivityLabels,"
    "feature.EnableCloudflareTurnstileValidation,EnableUnsupportedUrlDetector,feature.IsCustomEngineCopilotEnabled,"
    "feature.bizchatfluxv3,feature.enablechatpages,feature.enableCodeCanvas,feature.turnOnWorkTabRecommendation,"
    "feature.turnOnDARecommendation,feature.IsStreamingModeInChatRequestEnabled,IncludeSourceAttributionsConcise,"
    "SkipPublishEmptyMessage,feature.EnableDeduplicatingSourceAttributions,feature.IsCitationsReferencesOutputEnabled,"
    "feature.enableDeltaStreamingForReferences,feature.enableIncludeReferencesInDeltaResponse,"
    "feature.enablereferencesforagents,feature.EnableCodeInterpreterConversion,cdxcipreviewmsg,"
    "Enable3PActionProgressMessages,feature.enableClientWebRtc,feature.cwcfluxv3fe,feature.cwcfluxv3fem,"
    "feature.EnableReferencesListCompleteSignal,feature.analyst_agent_parity,feature.StorageMessageSplitDisabled,"
    "SingletonEnvOn,cdxenablefccinmainline,cdxenablefccinresearcher,EnableComposeWidget,"
    "feature.EnableResearcherTodoListObserver,feature.EnableResearcherTodoObserverSlim,feature.EnableResearchSteering,"
    "feature.EnableResearcherTodoSummarizerPacing,agt_researcheragent_enableMemoryRead,"
    "cdxweb_search_citations_answer_cards,agt_bizchat_enableEmailListSdlCard,agt_bizchat_enableEmailHeroSdlCard,"
    "cdxnews_sdl_card,agt_bizchat_enableImageListSdlCard,agt_webagent_enableImageListSdlCard,cdximage_sdl_card,"
    "agt_bizchat_enableMeetingListSdlCard,agt_bizchat_enableMeetingHeroSdlCard,cdxshopping_berry_answer_card_msa,"
    "enable_sdl_widgets,feature.EnableShoppingCashback,agt_module_enableModelDrivenUX,"
    "agt_webagent_enableGenUIHtmlRendering,agt_module_skipGenuiRunIfNoToolWidgets,"
    "unitab_msa_enableEducationLearningTool,skds_msa_EnableGlobalIndex,feature.EnableConversationActions,"
    "feature.cwcallowedos,feature.EnableMergingPureDeltas,feature.disabledisallowedmsgs,"
    "feature.enableCitationsForSynthesisData,feature.EnableConversationShareApis,"
    "feature.EnableConversationShareApisForMsa,feature.EnableAmsArtifactsInShare,"
    "feature.EnableShareTypeLookupOnRedeem,feature.EnableShareTokenIdInContentApi,feature.EnableGoodbyeDrainGate,"
    "feature.enableGenerateGraphicArtOptionsSet,cdximagen,feature.EnableUpdatedUXForConfirmationDialog,"
    "cdxenablerenderforisocomp,feature.EnableDesignEditorImageGrounding,feature.EnableDesignerEditor,"
    "feature.EnableSkipRehydrationForSpeCIdImages,feature.sourcescontrolmainline,feature.sourcescontrolmainlineal,"
    "rich_responses,feature.EnableBase64DataInMessageAnnotations,feature.EnableSkipEmittingMessageOnFlush,"
    "feature.EnableRemoveEmptySourceAttributions,feature.EnableRemoveStreamingMode"
)

OPTIONS_SETS = [
    "update_textdoc_response_after_streaming", "enable_search_result_progress_messages", "cwc_flux_image",
    "cwc_code_interpreter", "cwc_code_interpreter_amsfix", "enable_msa_user", "cwcgptv", "gptvnorm2048",
    "pdnascan", "cwc_code_interpreter_citation_fix", "code_interpreter_interactive_charts",
    "code_interpreter_matplotlib_patching", "cwc_fileupload_odb", "update_memory_plugin",
    "add_custom_instructions", "cwc_flux_v3", "flux_v3_progress_messages", "enable_batch_token_processing",
    "enable_gg_gpt", "enable_inferred_memory_read", "cwc_table_context", "flux_v3_references",
    "flux_v3_references_entities", "flux_v3_references_ci", "add_filestore_filetype",
    "flux_v3_image_gen_enable_story", "rich_responses", "web_search_citations_answer_cards",
]

ALLOWED_MESSAGE_TYPES = [
    "Chat", "Suggestion", "InternalSearchQuery", "Disengaged", "InternalLoaderMessage", "Progress",
    "GeneratedCode", "RenderCardRequest", "AdsQuery", "SemanticSerp", "GenerateContentQuery",
    "GenerateGraphicArt", "SearchQuery", "ConfirmationCard", "AuthError", "DeveloperLogs", "TriggerPlugin",
    "HintInvocation", "MemoryUpdate", "EndOfRequest", "TriggerConfirmation", "ResumeInvokeAction",
    "ResumeUserInputRequest", "TriggerUserInputRequest", "EscapeHatch", "TriggerPluginAuth",
    "ResumePluginAuth", "SideBySide", "ReferencesListComplete", "SwitchRespondingEndpoint",
]

# --- upload ảnh tham chiếu ------------------------------------------------------
# Web client POST từng ảnh (multipart) lên UploadFile TRƯỚC lượt chat, bằng bearer token chat, nhận về
# ``docId``; frame chat tham chiếu nó trong ``message.messageAnnotations`` (một ImageFile mỗi ảnh).
UPLOAD_URL = "https://substrate.office.com/m365Copilot/UploadFile"
UPLOAD_VARIANTS = "feature.EnableImageSupportInUploadFile"
UPLOAD_OPTIONS_SETS = ["cwcgptvsan", "flux_v3_gptv_enable_upload_multi_image_in_turn_wo_ch", "gptvnorm2048"]
MULTI_IMAGE_OPTION = "flux_v3_gptv_enable_upload_multi_image_in_turn_wo_ch"
UPLOAD_MIME_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg",
                   "image/webp": "webp", "image/gif": "gif", "image/bmp": "bmp"}

# Chế độ trả lời ("thinking"): ba lựa chọn của model picker chỉ khác trường ``tone`` của frame chat.
#   auto  -> "Magic"      (model tự quyết nghĩ bao lâu)
#   quick -> "Chat"       (trả lời ngay, không suy luận)
#   deep  -> "Reasoning"  (suy luận dài, có stream tóm tắt suy nghĩ)
TONE_AUTO, TONE_QUICK, TONE_DEEP = "Magic", "Chat", "Reasoning"
TONES = (TONE_AUTO, TONE_QUICK, TONE_DEEP)


def _client_info(session_id: str) -> dict[str, str]:
    return {
        "clientPlatform": "copilotcom-web",
        "clientAppName": "Office",
        "clientEntrypoint": "copilotcom-officeweb",
        "clientSessionId": session_id,
        "ProductCategory": "Chat",
        "clientAppType": "Web",
        "productEntryPoint": "ChatPanel",
        "deviceOS": "Windows",
        "deviceType": "Desktop",
        "clientPlatformVersion": "10",
    }


def _iana_timezone(hours: float) -> str:
    """Tên múi giờ IANA (copilot.com từ chối tên hiển thị kiểu Windows với InvalidRequest)."""
    env = os.environ.get("TZ", "")
    if "/" in env:
        return env
    if hours == int(hours):
        h = int(hours)
        return "UTC" if h == 0 else f"Etc/GMT{'-' if h > 0 else '+'}{abs(h)}"
    return "UTC"


def _location_info() -> dict[str, Any]:
    now = datetime.now().astimezone()
    offset = now.utcoffset()
    hours = offset.total_seconds() / 3600 if offset else 0
    if hours == int(hours):
        hours = int(hours)
    return {"timeZoneOffset": hours, "timeZone": _iana_timezone(hours)}


def upload_form(data_url: str, conversation_id: str) -> tuple[bytes, str]:
    """Body multipart + content type cho một request UploadFile."""
    boundary = "----WebKitFormBoundary" + uuid.uuid4().hex[:16]
    fields = [("scenario", "UploadImage"), ("conversationId", conversation_id),
              ("FileBase64", data_url)] + [("optionsSets", o) for o in UPLOAD_OPTIONS_SETS]
    body = "".join(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n"
        for k, v in fields) + f"--{boundary}--\r\n"
    return body.encode(), f"multipart/form-data; boundary={boundary}"


def image_annotation(doc_id: str, file_name: str, file_type: str) -> dict[str, Any]:
    """Mục ``messageAnnotations`` trỏ lượt chat tới một ảnh đã upload."""
    return {
        "id": doc_id,
        "messageAnnotationMetadata": {
            "@type": "File", "annotationType": "File",
            "fileType": file_type, "fileName": file_name,
        },
        "messageAnnotationType": "ImageFile",
    }


def chat_frame(text: str, request_id: str, session_id: str, start_of_session: bool,
               annotations: list[dict[str, Any]] | None = None, tone: str = TONE_AUTO) -> dict[str, Any]:
    """Lời gọi ``chat`` mà web client gửi cho một tin nhắn người dùng."""
    client_info = _client_info(session_id)
    frame = {
        "arguments": [{
            "source": "officeweb",
            "clientCorrelationId": request_id,
            "sessionId": session_id,
            "optionsSets": OPTIONS_SETS,
            "streamingMode": "ConciseWithPadding",
            "options": {},
            "extraExtensionParameters": {},
            "allowedMessageTypes": ALLOWED_MESSAGE_TYPES,
            "sliceIds": [],
            "threadLevelGptId": {},
            "requestId": request_id,
            "traceId": request_id,
            "isStartOfSession": start_of_session,
            "clientInfo": client_info,
            "message": {
                "author": "user",
                "inputMethod": "Keyboard",
                "text": text,
                "entityAnnotationTypes": ["People", "File", "Event", "Email", "TeamsMessage"],
                "requestId": request_id,
                "locationInfo": _location_info(),
                "locale": "en-us",
                "messageType": "Chat",
                "experienceType": "Default",
                "adaptiveCards": [],
                "clientPreferences": {"executionControls": {"web": {}, "work": {}}},
                "connectedFederatedConnections": ["dummyId"],
                "clientInfo": client_info,
            },
            "plugins": [{"Id": "BingWebSearch", "Source": "BuiltIn"}],
            "isSbsSupported": True,
            "tone": tone if tone in TONES else TONE_AUTO,
            "renderReferencesBehindEOS": True,
            "disconnectBehavior": "continue",
        }],
        "invocationId": "0",
        "target": "chat",
        "type": 4,
    }
    if annotations:
        arg = frame["arguments"][0]
        arg["message"]["messageAnnotations"] = list(annotations)
        arg["optionsSets"] = OPTIONS_SETS + [MULTI_IMAGE_OPTION]
    return frame


def encode(record: dict[str, Any]) -> bytes:
    """Một record SignalR (JSON + dấu phân cách)."""
    return (json.dumps(record) + RECORD_SEPARATOR).encode()


HANDSHAKE = encode({"protocol": "json", "version": 1})
PING = encode({"type": 6})


def split_records(payload: str | bytes) -> list[dict[str, Any]]:
    """Tách một frame socket thành các record SignalR (bỏ qua phần không phải JSON)."""
    if isinstance(payload, (bytes, bytearray)):
        payload = payload.decode("utf-8", "replace")
    records = []
    for part in payload.split(RECORD_SEPARATOR):
        part = part.strip()
        if not part:
            continue
        try:
            obj = json.loads(part)
        except ValueError:
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records


# Tin nhắn là câu trả lời của bot (không phải ghi chú tiến trình "Hang on a sec…", gợi ý, truy vấn tìm kiếm...).
def _is_reply(message: dict[str, Any]) -> bool:
    return (
        message.get("author") == "bot"
        and message.get("messageType") in (None, "Chat")
        and isinstance(message.get("text"), str)
        and message.get("contentOrigin") != "EarlyProgress"
        and message.get("contentType") != "EarlyProgress"
    )


def _message_images(message: dict[str, Any]) -> Iterator[tuple[str, str, bool]]:
    """(url, caption, is_data_uri) cho từng ảnh mà một tin nhắn bot mang theo.

    Tạo ảnh báo ảnh xong (``status == 2``) bằng URL https trong ``ImageReferenceUrls`` của
    ``contentGenerationProgressList``; adaptive card ``ImageSet`` lặp lại chúng dạng data: URI.
    """
    if message.get("author") != "bot":
        return
    for prog in message.get("contentGenerationProgressList") or []:
        if not isinstance(prog, dict) or prog.get("contentType") != "image" or prog.get("status") != 2:
            continue
        caption = " ".join(c for c in prog.get("captions") or [] if isinstance(c, str)).strip()
        for url in prog.get("ImageReferenceUrls") or []:
            if isinstance(url, str) and url.startswith("http"):
                yield url, caption, False
    for card in message.get("adaptiveCards") or []:
        if not isinstance(card, dict):
            continue
        for block in card.get("body") or []:
            if isinstance(block, dict) and block.get("type") == "ImageSet":
                for img in block.get("images") or []:
                    url = isinstance(img, dict) and img.get("url")
                    if isinstance(url, str) and url.startswith("data:image/"):
                        yield url, "", True


class TurnParser:
    """Biến các record của một lượt chat thành sự kiện tăng dần.

    ``feed(record)`` trả về danh sách sự kiện (dict) cùng dạng với Event nội bộ của UniRouter:
      {"type": "text", "text"}        chữ mới của câu trả lời
      {"type": "reasoning", "text"}   tóm tắt suy nghĩ (chế độ deep)
      {"type": "image", "url", "caption"}  ảnh đã tạo
    Câu trả lời đến dưới dạng ``update`` đầu mang chữ mở đầu, rồi delta ``writeAtCursor``, rồi các bản
    chụp toàn văn (``isLastUpdate`` và item ``type:2`` cuối). Bản chụp chỉ bù phần delta còn thiếu nên
    không phát trùng. ``done`` / ``error`` / ``conversation_id`` được điền khi record tương ứng tới.
    """

    def __init__(self) -> None:
        self.text = ""
        self.conversation_id: str | None = None
        self.done = False
        self.error: str | None = None
        self.started_at = time.time()
        self.images: list[dict[str, Any]] = []
        self._image_urls: set[str] = set()
        self._data_images: list[str] = []  # data: URI dự phòng, chỉ dùng khi không có URL https
        self.reasoning = ""
        self._cot: dict[Any, str] = {}

    def feed(self, record: dict[str, Any]) -> list[dict[str, Any]]:
        kind = record.get("type")
        if kind == 1 and record.get("target") == "update":
            out: list[dict[str, Any]] = []
            for arg in record.get("arguments") or []:
                if isinstance(arg, dict):
                    out.extend(self._update(arg))
            return out
        if kind == 2:  # kết quả cuối của lời gọi `chat`
            item = record.get("item") or {}
            self._note_conversation(item)
            result = item.get("result") or {}
            if result.get("value") not in (None, "Success"):
                self.error = result.get("message") or result.get("value")
            messages = [m for m in item.get("messages") or [] if isinstance(m, dict)]
            replies = [m["text"] for m in messages if _is_reply(m)]
            out = self._sync(replies[-1]) if replies else []
            for m in messages:
                out.extend(self._collect_reasoning(m))
                out.extend(self._collect_images(m))
            return out + self._flush_data_images()
        if kind == 3:  # lời gọi hoàn tất
            if record.get("error"):
                self.error = record["error"]
            self.done = True
            return self._flush_data_images()
        if kind == 7:  # server đóng hub
            self.error = record.get("error") or "Copilot đóng kết nối chat"
            self.done = True
        return []

    def _update(self, arg: dict[str, Any]) -> list[dict[str, Any]]:
        self._note_conversation(arg)
        out: list[dict[str, Any]] = []
        delta = arg.get("writeAtCursor")
        if isinstance(delta, str) and delta:
            self.text += delta
            out.append({"type": "text", "text": delta})
        for message in arg.get("messages") or []:
            if isinstance(message, dict):
                if _is_reply(message):
                    out.extend(self._sync(message["text"]))
                out.extend(self._collect_reasoning(message))
                out.extend(self._collect_images(message))
        return out

    def _collect_reasoning(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """Phần tóm tắt suy nghĩ mới (chỉ phần chưa phát)."""
        if (message.get("author") != "bot" or message.get("contentOrigin") != "ChainOfThoughtSummary"
                or not isinstance(message.get("text"), str)):
            return []
        key = message.get("messageId") or message.get("requestId") or len(self._cot)
        text, seen = message["text"], self._cot.get(key)
        if seen is None:
            piece = ("\n\n" if self.reasoning else "") + text
        elif text.startswith(seen):
            piece = text[len(seen):]
        else:
            return []  # sửa lại đoạn đã phát: giữ output chỉ nối thêm
        self._cot[key] = text
        if not piece:
            return []
        self.reasoning += piece
        return [{"type": "reasoning", "text": piece}]

    def _collect_images(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        new = []
        for url, caption, is_data in _message_images(message):
            if url in self._image_urls:
                continue
            self._image_urls.add(url)
            if is_data:
                self._data_images.append(url)
                continue
            img = {"type": "image", "url": url, "caption": caption}
            self.images.append(img)
            new.append(img)
        return new

    def _flush_data_images(self) -> list[dict[str, Any]]:
        """Cuối lượt, chỉ dùng data: URI khi không có ảnh https nào."""
        if self.images or not self._data_images:
            self._data_images = []
            return []
        new = [{"type": "image", "url": u, "caption": ""} for u in self._data_images]
        self._data_images = []
        self.images.extend(new)
        return new

    def _sync(self, full: str) -> list[dict[str, Any]]:
        """Phát phần của bản chụp toàn văn chưa được stream."""
        if not full.startswith(self.text):
            return []  # bản viết lại đoạn trước: giữ phần đã phát
        new = full[len(self.text):]
        self.text = full
        return [{"type": "text", "text": new}] if new else []

    def _note_conversation(self, obj: dict[str, Any]) -> None:
        if not self.conversation_id and obj.get("conversationId"):
            self.conversation_id = obj["conversationId"]
