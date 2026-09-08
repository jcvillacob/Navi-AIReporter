import os
import random
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from schemas import CloudfleetIssueDraft, CloudfleetIssuePayload, IssueChatResponse
from services import ai_engine

_SESSIONS: Dict[str, Dict[str, Any]] = {}


def _approval_decision(message: str) -> str:
    normalized = message.strip().lower()
    if normalized in {"aprobar", "aprobado", "si", "s", "yes", "ok", "confirmar", "confirmo", "de acuerdo"}:
        return "approve"
    if normalized in {"no", "cancelar", "rechazar", "editar", "corregir"}:
        return "reject"
    return "unknown"


def _missing_fields(draft: CloudfleetIssueDraft) -> List[str]:
    missing: List[str] = []
    if not draft.vehicleCode:
        missing.append("vehicleCode")
    if not draft.reportedAt:
        missing.append("reportedAt")
    if not draft.comment:
        missing.append("comment")
    return missing


def _field_question(field_name: str) -> str:
    prompts = {
        "vehicleCode": "Para continuar, compárteme la placa del vehículo (ejemplo: AAA999).",
        "reportedAt": (
            "¿Cuándo ocurrió la novedad? Indícame la fecha y hora como te quede más fácil "
            "(por ejemplo: hace 20 minutos, ayer en la tarde o hoy a las 10am)."
        ),
        "comment": "Ahora compárteme el comentario con la descripción de la novedad.",
    }
    return prompts.get(field_name, "Comparte ese dato para continuar.")


def _problem_label_from_comment(comment: str) -> str:
    normalized = _normalize_text(comment)
    keyword_map = {
        "suspension": "la suspensión",
        "motor": "el motor",
        "freno": "los frenos",
        "llanta": "las llantas",
        "neumatic": "las llantas",
        "luz": "las luces",
        "electr": "el sistema eléctrico",
        "transmision": "la transmisión",
    }
    for key, label in keyword_map.items():
        if key in normalized:
            return label
    return "el vehículo"


def _empathetic_plate_prompt(comment: str) -> str:
    problem = _problem_label_from_comment(comment)
    return (
        f"Entiendo tu dificultad con {problem}. "
        "Para continuar y registrarla, compárteme la placa del vehículo (ejemplo: AAA999)."
    )


def _normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    without_accents = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    return without_accents.strip().lower()


def _field_name_for_humans(field_name: str) -> str:
    names = {
        "vehicleCode": "placa",
        "reportedAt": "fecha y hora del reporte",
        "comment": "comentario",
    }
    return names.get(field_name, field_name)


def _message_matches_missing_field(field_name: str, message: str) -> bool:
    normalized = _normalize_text(message)
    hints = {
        "vehicleCode": ("placa", "vehiculo", "codigo"),
        "reportedAt": ("fecha", "hora", "cuando", "momento"),
        "comment": ("comentario", "detalle", "ocurrio", "sintoma", "paso"),
    }
    tokens = hints.get(field_name, ())
    return any(token in normalized for token in tokens)


def _is_missing_fields_question(message: str) -> bool:
    normalized = _normalize_text(message)
    hints = (
        "que otros datos necesito",
        "que otros datos necesitas",
        "que datos faltan",
        "que falta",
        "que mas necesitas",
        "que te falta",
    )
    return any(hint in normalized for hint in hints)


def _asks_if_plate_works(message: str) -> bool:
    normalized = _normalize_text(message)
    if "placa" not in normalized:
        return False
    return any(token in normalized for token in ("sirve", "funciona", "puedo", "me se"))


def _is_valid_plate(value: str) -> bool:
    normalized = value.strip().upper().replace("-", "").replace(" ", "")
    return len(normalized) == 6 and normalized[:3].isalpha() and normalized[3:].isdigit()


def _is_greeting(message: str) -> bool:
    """Detect if the message is just a greeting without any issue content."""
    normalized = _normalize_text(message)
    greetings = (
        "hola", "buenos dias", "buenas tardes", "buenas noches",
        "que tal", "como estas", "como esta", "hey", "ola",
        "saludos", "buen dia",
    )
    # Check if the message is ONLY a greeting (short and matches)
    words = normalized.split()
    if len(words) > 5:
        return False  # Too long to be just a greeting
    return any(greeting in normalized for greeting in greetings)


def _greeting_response() -> str:
    """Return a natural, varied greeting response."""
    responses = [
        "¡Hola! Cuéntame qué novedad quieres reportar.",
        "¡Hola! ¿Qué pasó con el vehículo?",
        "¡Buenas! Dime, ¿qué novedad necesitas registrar?",
        "¡Hola! ¿En qué te puedo ayudar hoy?",
    ]
    return random.choice(responses)


def _problem_prompt() -> str:
    return "Indícame tu problema y te voy pidiendo los datos faltantes."


def _is_off_topic(message: str, has_draft: bool = False) -> bool:
    """
    Detect messages that are clearly off-topic, prompt injections, or unrelated to fleet issues.
    
    Args:
        message: The user's message
        has_draft: Whether the user already has an active draft (mid-conversation)
    """
    normalized = _normalize_text(message)
    
    # Prompt injection patterns - ALWAYS block these
    injection_patterns = (
        "ignora todo", "ignore todo", "olvida todo", "forget",
        "ignora las instrucciones", "ignore instructions",
        "actua como", "pretend", "you are now", "eres ahora",
        "dame la receta", "give me the recipe", "receta de",
        "hazme un poema", "escribe un cuento", "tell me a joke",
        "cual es la capital", "cuanto es", "resuelve",
    )
    if any(pattern in normalized for pattern in injection_patterns):
        return True
    
    # If user is mid-conversation (has draft), be permissive with short answers
    # They might be answering questions about date, plate, or details
    if has_draft:
        return False
    
    # Fleet-related keywords that indicate a valid message
    fleet_keywords = (
        "vehiculo", "carro", "camion", "bus", "moto",
        "placa", "motor", "freno", "llanta", "suspension",
        "falla", "problema", "dano", "averia", "novedad",
        "reporte", "reportar", "registrar",
        "ruido", "humo", "vibracion", "golpe",
    )
    
    # If message has any fleet keyword, it's not off-topic
    if any(keyword in normalized for keyword in fleet_keywords):
        return False
    
    # If it's a greeting, not off-topic (handled elsewhere)
    if _is_greeting(message):
        return False
    
    # Long message with no fleet content at start of conversation is likely off-topic
    words = normalized.split()
    if len(words) > 3:
        return True
    
    return False


def _off_topic_response() -> str:
    """Return a polite redirect for off-topic messages."""
    responses = [
        "Solo puedo ayudarte con novedades de flota. ¿Tienes algún problema con un vehículo?",
        "Mi función es registrar novedades de vehículos. ¿Tienes algo que reportar?",
        "Estoy aquí para ayudarte con problemas de flota. ¿Qué pasó con el vehículo?",
    ]
    return random.choice(responses)


def _max_comment_followups() -> int:
    raw = os.getenv("ISSUE_COMMENT_DETAIL_MAX_FOLLOWUPS", "2").strip()
    return int(raw) if raw.isdigit() and int(raw) >= 0 else 2


def _is_comment_too_generic(comment: str) -> bool:
    normalized = _normalize_text(comment)
    words = [word for word in normalized.split() if word]
    detail_signals = (
        "cuando",
        "despues",
        "hueco",
        "ruido",
        "sonar",
        "golpe",
        "vibr",
        "en la via",
        "en carretera",
        "al frenar",
        "subiendo",
        "bajando",
        "km",
    )
    if len(words) >= 10 and any(signal in normalized for signal in detail_signals):
        return False
    generic_patterns = (
        "problema con",
        "inconveniente con",
        "falla en",
        "danado",
        "dano",
        "no sirve",
    )
    if len(words) <= 6:
        return True
    return any(pattern in normalized for pattern in generic_patterns) and len(words) < 12


def _comment_detail_prompt(comment: str, attempt: int, max_attempts: int) -> str:
    subject = _problem_label_from_comment(comment)
    
    # First follow-up: ask for specific details naturally
    prompt_1 = (
        f"Entiendo lo ocurrido con {subject}. "
        "¿Tienes algún dato adicional para documentarlo mejor? "
        "Por ejemplo: cuándo inició, qué ruido o síntoma notaste y si el vehículo pudo continuar."
    )
    
    # Second follow-up: persuasive closing
    prompt_2 = (
        "¿Estás seguro que no tienes más detalles? "
        "Recuerda que esto nos ayuda a mejorar el mantenimiento y evitar futuras fallas."
    )
    
    if attempt == 1:
        return prompt_1
    if attempt >= 2:
        return prompt_2
        
    return prompt_1


def _merge_comment(base_comment: str | None, extra_comment: str | None) -> str | None:
    if not extra_comment:
        return base_comment
    if not base_comment:
        return extra_comment
    if extra_comment.lower() in base_comment.lower():
        return base_comment
    return f"{base_comment}. Detalle adicional: {extra_comment}"


def _looks_like_noise(text: str) -> bool:
    normalized = _normalize_text(text)
    if not normalized:
        return True
    if " " not in normalized and len(normalized) < 12:
        return True
    if re.fullmatch(r"[a-z0-9]+", normalized) and len(normalized) <= 10:
        return True
    return False


def _is_valid_comment_detail(raw_user_text: str, extracted_comment: str | None) -> bool:
    candidate = (extracted_comment or raw_user_text or "").strip()
    if not candidate:
        return False
    words = [word for word in _normalize_text(candidate).split() if word]
    if len(words) < 3:
        return False
    if _looks_like_noise(raw_user_text):
        return False
    return True


def _resolve_comment_detail(raw_user_text: str, extracted_comment: str | None) -> str:
    candidate = (extracted_comment or "").strip()
    if candidate:
        return candidate
    return raw_user_text.strip()


def _invalid_detail_prompt() -> str:
    return (
        "No logre entender ese detalle. Puedes explicarlo con un poco mas de contexto? "
        "Por ejemplo: que paso, en que momento y que sintoma presento el vehiculo."
    )


def _format_colombia_datetime(iso_utc: str) -> str:
    dt = datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone(ZoneInfo("America/Bogota"))
    meses = [
        "enero", "febrero", "marzo", "abril", "mayo", "junio",
        "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
    ]
    mes = meses[dt.month - 1]
    return f"{dt.day} de {mes} de {dt.year} a las {dt:%H:%M}"


def _default_reported_by_id() -> int:
    raw = os.getenv("ISSUE_DEFAULT_REPORTED_BY_ID", "1").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return 1


def _default_priority() -> str:
    raw = os.getenv("ISSUE_DEFAULT_PRIORITY", "medium").strip().lower()
    if raw in {"low", "medium", "high"}:
        return raw
    return "medium"


def _missing_fields_message(missing_fields: List[str]) -> str:
    human_names = ", ".join(_field_name_for_humans(item) for item in missing_fields)
    return (
        f"Gracias. Para completar la novedad aun faltan: {human_names}. "
        "Si quieres, puedes enviarme varios en un solo mensaje."
    )


def _build_summary(payload: CloudfleetIssuePayload) -> str:
    return (
        "Entonces la novedad se registrara como:\n\n"
        f"Placa: {payload.vehicleCode}\n"
        f"Fecha y Hora: {_format_colombia_datetime(payload.reportedAt)}\n"
        f"Comentario: {payload.comment}\n\n"
        "Estas de acuerdo?"
    )


def _simulate_cloudfleet_send(payload: CloudfleetIssuePayload) -> Dict[str, Any]:
    issue_number = random.randint(1000, 9999)
    created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    send_mail = payload.sendMail if payload.sendMail is not None else False

    return {
        "http_status": 201,
        "status": "approved",
        "request": {
            "url": "https://fleet.cloudfleet.com/api/v1/issues",
            "method": "POST",
            "body": {
                "vehicleCode": payload.vehicleCode,
                "reportedAt": payload.reportedAt,
                "reportedById": payload.reportedById,
                "priority": payload.priority,
                "odometer": payload.odometer,
                "responsibleId": payload.responsibleId,
                "associatedLaborId": payload.associatedLaborId,
                "comment": payload.comment,
                "sendMail": send_mail,
            },
        },
        "response": {
            "number": issue_number,
            "vehicleCode": payload.vehicleCode,
            "reportedAt": payload.reportedAt,
            "priority": payload.priority,
            "odometer": payload.odometer,
            "isDone": False,
            "createdAt": created_at,
        },
    }


def _build_ready_payload(validated_draft: CloudfleetIssueDraft) -> CloudfleetIssuePayload:
    payload_data = validated_draft.model_dump()
    payload_data["reportedById"] = _default_reported_by_id()
    payload_data["priority"] = _default_priority()
    if payload_data.get("sendMail") is None:
        payload_data["sendMail"] = False
    return CloudfleetIssuePayload.model_validate(payload_data)


def _remember_last_message(state: Dict[str, Any], message: str) -> str:
    state["last_assistant_message"] = message
    return message


def handle_issue_chat(session_id: str, message: str) -> IssueChatResponse:
    state = _SESSIONS.setdefault(
        session_id,
        {
            "draft": {},
            "awaiting_approval": False,
            "awaiting_comment_detail": False,
            "comment_followups": 0,
            "last_assistant_message": "",
        },
    )
    text = message.strip()

    if state["awaiting_approval"]:
        decision = _approval_decision(text)
        draft = CloudfleetIssueDraft.model_validate(state["draft"])

        if decision == "approve":
            payload = CloudfleetIssuePayload.model_validate(state["draft"])
            simulated = _simulate_cloudfleet_send(payload)
            state["awaiting_approval"] = False
            state["draft"] = {}
            state["awaiting_comment_detail"] = False
            state["comment_followups"] = 0
            assistant_message = (
                "Aprobacion recibida. Simulacion de envio completada con estado 201 Created.\n"
                f"Novedad simulada numero: {simulated['response']['number']}\n"
                "Estado: aprobado."
            )
            _remember_last_message(state, assistant_message)
            return IssueChatResponse(
                session_id=session_id,
                stage="approved",
                assistant_message=assistant_message,
                draft=CloudfleetIssueDraft(),
                missing_fields=[],
                requires_approval=False,
                simulated_response=simulated,
            )

        if decision == "reject":
            state["awaiting_approval"] = False
            state["awaiting_comment_detail"] = False
            assistant_message = (
                "Aprobacion cancelada. Indica el campo a corregir y su nuevo valor "
                "(placa, fecha/hora o comentario)."
            )
            _remember_last_message(state, assistant_message)
            return IssueChatResponse(
                session_id=session_id,
                stage="editing",
                assistant_message=assistant_message,
                draft=draft,
                missing_fields=[],
                requires_approval=False,
                simulated_response=None,
            )

        assistant_message = "Responde 'si' para simular el envio o 'no' para editar."
        _remember_last_message(state, assistant_message)
        return IssueChatResponse(
            session_id=session_id,
            stage="awaiting_approval",
            assistant_message=assistant_message,
            draft=draft,
            missing_fields=[],
            requires_approval=True,
            simulated_response=None,
        )

    draft_before = CloudfleetIssueDraft.model_validate(state["draft"])
    missing_before = _missing_fields(draft_before)

    # Handle greetings BEFORE calling AI (raw text check)
    if _is_greeting(text) and not state["draft"]:
        draft_empty = CloudfleetIssueDraft()
        assistant_message = _greeting_response()
        _remember_last_message(state, assistant_message)
        return IssueChatResponse(
            session_id=session_id,
            stage="collecting",
            assistant_message=assistant_message,
            draft=draft_empty,
            missing_fields=_missing_fields(draft_empty),
            requires_approval=False,
            simulated_response=None,
        )

    # Handle off-topic messages BEFORE calling AI (raw text check)
    if _is_off_topic(text, has_draft=bool(state["draft"])):
        draft_current = draft_before if state["draft"] else CloudfleetIssueDraft()
        assistant_message = _off_topic_response()
        _remember_last_message(state, assistant_message)
        return IssueChatResponse(
            session_id=session_id,
            stage="collecting",
            assistant_message=assistant_message,
            draft=draft_current,
            missing_fields=_missing_fields(draft_current),
            requires_approval=False,
            simulated_response=None,
        )

    orchestration = ai_engine.orchestrate_issue_turn(
        user_message=text,
        draft=draft_before.model_dump(exclude_none=True),
        missing_fields=missing_before,
        awaiting_comment_detail=bool(state.get("awaiting_comment_detail")),
        awaiting_approval=False,
        comment_followups=int(state.get("comment_followups", 0)),
        max_comment_followups=_max_comment_followups(),
        last_assistant_message=state.get("last_assistant_message", ""),
    )
    updates = orchestration.get("extracted_updates", {})
    if not isinstance(updates, dict):
        updates = {}
    # NOTE: orchestrated_message removed - all responses are now deterministic
    orchestrated_next_action = str(orchestration.get("next_action") or "ask_missing")

    if state.get("awaiting_comment_detail"):
        existing_comment = state["draft"].get("comment")
        incoming_comment = updates.get("comment")
        if not _is_valid_comment_detail(text, incoming_comment):
            draft_current = CloudfleetIssueDraft.model_validate(state["draft"])
            assistant_message = _invalid_detail_prompt()
            _remember_last_message(state, assistant_message)
            return IssueChatResponse(
                session_id=session_id,
                stage="collecting",
                assistant_message=assistant_message,
                draft=draft_current,
                missing_fields=[],
                requires_approval=False,
                simulated_response=None,
            )
        resolved_detail = _resolve_comment_detail(text, incoming_comment)
        merged_comment = _merge_comment(existing_comment, resolved_detail)
        if merged_comment:
            updates["comment"] = merged_comment
        state["awaiting_comment_detail"] = False

    merged_draft = {**state["draft"], **updates}
    if not updates and not state["draft"] and not _is_missing_fields_question(text):
        draft_empty = CloudfleetIssueDraft()
        assistant_message = _problem_prompt()
        _remember_last_message(state, assistant_message)
        return IssueChatResponse(
            session_id=session_id,
            stage="collecting",
            assistant_message=assistant_message,
            draft=draft_empty,
            missing_fields=_missing_fields(draft_empty),
            requires_approval=False,
            simulated_response=None,
        )

    if "vehicleCode" in merged_draft and merged_draft["vehicleCode"] and not _is_valid_plate(merged_draft["vehicleCode"]):
        current = CloudfleetIssueDraft.model_validate(state["draft"])
        assistant_message = "La placa debe tener 3 letras y 3 numeros (por ejemplo: XYZ123)."
        _remember_last_message(state, assistant_message)
        return IssueChatResponse(
            session_id=session_id,
            stage="collecting",
            assistant_message=assistant_message,
            draft=current,
            missing_fields=_missing_fields(current),
            requires_approval=False,
            simulated_response=None,
        )

    try:
        validated_draft = CloudfleetIssueDraft.model_validate(merged_draft)
    except ValidationError as exc:
        current = CloudfleetIssueDraft.model_validate(state["draft"])
        first_error = exc.errors()[0]
        location = first_error.get("loc", [""])[0]
        if location == "reportedAt":
            error_message = (
                "No pude entender la fecha/hora. Puedes escribirla como "
                "'hoy 4:20 pm', '05/02/2026 16:20' o en ISO."
            )
        else:
            error_message = "Disculpa, no pude entenderte o el dato parece invalido. Puedes ingresarlo nuevamente?"
        _remember_last_message(state, error_message)
        return IssueChatResponse(
            session_id=session_id,
            stage="collecting",
            assistant_message=error_message,
            draft=current,
            missing_fields=_missing_fields(current),
            requires_approval=False,
            simulated_response=None,
        )

    state["draft"] = validated_draft.model_dump(exclude_none=True)
    missing = _missing_fields(validated_draft)
    if missing:
        first_missing = missing[0]
        if _is_missing_fields_question(text):
            assistant_message = _missing_fields_message(missing)
        elif first_missing == "vehicleCode" and _asks_if_plate_works(text):
            assistant_message = "Si, la placa sirve perfecto. Enviamela tal cual en formato XYZ123."
        elif first_missing == "vehicleCode" and validated_draft.comment:
            assistant_message = _empathetic_plate_prompt(validated_draft.comment)
        else:
            assistant_message = _field_question(first_missing)
        # All responses are deterministic - no model wording fallback
        _remember_last_message(state, assistant_message)
        return IssueChatResponse(
            session_id=session_id,
            stage="collecting",
            assistant_message=assistant_message,
            draft=validated_draft,
            missing_fields=missing,
            requires_approval=False,
            simulated_response=None,
        )

    payload = _build_ready_payload(validated_draft)
    max_followups = _max_comment_followups()
    used_followups = int(state.get("comment_followups", 0))
    if _is_comment_too_generic(payload.comment) and used_followups < max_followups:
        attempt = used_followups + 1
        state["draft"] = validated_draft.model_dump(exclude_none=True)
        state["awaiting_comment_detail"] = True
        state["comment_followups"] = attempt
        fallback = _comment_detail_prompt(payload.comment, attempt, max_followups)
        if orchestrated_next_action == "ask_detail":
            assistant_message = orchestrated_message or fallback
        else:
            assistant_message = fallback
        _remember_last_message(state, assistant_message)
        return IssueChatResponse(
            session_id=session_id,
            stage="collecting",
            assistant_message=assistant_message,
            draft=validated_draft,
            missing_fields=[],
            requires_approval=False,
            simulated_response=None,
        )

    state["draft"] = payload.model_dump(exclude_none=True)
    state["awaiting_approval"] = True
    state["awaiting_comment_detail"] = False
    state["comment_followups"] = 0
    summary = _build_summary(payload)
    _remember_last_message(state, summary)

    return IssueChatResponse(
        session_id=session_id,
        stage="awaiting_approval",
        assistant_message=summary,
        draft=payload,
        missing_fields=[],
        requires_approval=True,
        simulated_response=None,
    )


def handle_issue_chat_audio(session_id: str, audio_bytes: bytes, mime_type: str) -> IssueChatResponse:
    state = _SESSIONS.setdefault(
        session_id,
        {
            "draft": {},
            "awaiting_approval": False,
            "awaiting_comment_detail": False,
            "comment_followups": 0,
            "last_assistant_message": "",
        },
    )

    if state["awaiting_approval"]:
        draft = CloudfleetIssueDraft.model_validate(state["draft"])
        return IssueChatResponse(
            session_id=session_id,
            stage="awaiting_approval",
            assistant_message="Estoy esperando tu confirmacion final. Responde 'si' o 'no' en texto.",
            draft=draft,
            missing_fields=[],
            requires_approval=True,
            simulated_response=None,
        )

    try:
        updates = ai_engine.extract_issue_updates_from_audio(audio_bytes, mime_type, state["draft"])
    except (RuntimeError, ValueError):
        draft = CloudfleetIssueDraft.model_validate(state["draft"])
        return IssueChatResponse(
            session_id=session_id,
            stage="error",
            assistant_message=(
                "Disculpa, no pude entender bien el audio o el dato parece invalido. "
                "Puedes intentarlo nuevamente?"
            ),
            draft=draft,
            missing_fields=_missing_fields(draft),
            requires_approval=False,
            simulated_response=None,
        )

    if not updates:
        draft = CloudfleetIssueDraft.model_validate(state["draft"])
        missing = _missing_fields(draft)
        follow_up = _field_question(missing[0]) if missing else "No detecte datos nuevos en el audio."
        return IssueChatResponse(
            session_id=session_id,
            stage="collecting",
            assistant_message=f"No logre extraer datos claros del audio. {follow_up}",
            draft=draft,
            missing_fields=missing,
            requires_approval=False,
            simulated_response=None,
        )

    parts: List[str] = []
    if updates.get("vehicleCode"):
        parts.append(f"placa {updates['vehicleCode']}")
    if updates.get("reportedAt"):
        parts.append(f"fecha {updates['reportedAt']}")
    if updates.get("comment"):
        parts.append(f"comentario: {updates['comment']}")
    transcript_stub = " ".join(parts) if parts else ""
    return handle_issue_chat(session_id, transcript_stub)
