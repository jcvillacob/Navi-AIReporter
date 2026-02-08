import json
import os
import random
import re
from typing import Any, Dict, List
from datetime_utils import normalize_reported_at

try:
    from google import genai
except ImportError:
    try:
        import google.genai as genai  # type: ignore[no-redef]
    except ImportError:
        genai = None


MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
ISSUE_KEYS = {
    "vehicleCode",
    "reportedAt",
    "comment",
}


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _should_mock() -> bool:
    env_value = os.getenv("MOCK_AI", "")
    if env_value:
        return _truthy(env_value)
    return not os.getenv("GOOGLE_API_KEY", "")


def _configure_client() -> Any:
    api_key = os.getenv("GOOGLE_API_KEY", "")
    if not api_key:
        raise RuntimeError("GOOGLE_API_KEY is not set")
    if genai is None:
        raise RuntimeError("google-genai dependency is not installed")
    if not hasattr(genai, "Client"):
        raise RuntimeError("google-genai Client is not available in this SDK version")
    return genai.Client(api_key=api_key)


def _extract_json(text: str) -> Dict[str, Any]:
    text = text.strip()
    if text.startswith("{") and text.endswith("}"):
        return json.loads(text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(text[start : end + 1])
    raise ValueError("No JSON object found in model response")


def _response_text(response: Any) -> str:
    text = getattr(response, "text", None)
    if isinstance(text, str) and text.strip():
        return text
    raise RuntimeError("Empty response text from model")


def _model_candidates() -> list[str]:
    candidates: list[str] = []
    preferred = MODEL_NAME.strip()
    if preferred:
        candidates.append(preferred)

    fallback_raw = os.getenv("GEMINI_MODEL_FALLBACKS", "gemini-2.5-flash-lite,gemini-2.0-flash")
    for model in fallback_raw.split(","):
        normalized = model.strip()
        if normalized and normalized not in candidates:
            candidates.append(normalized)

    return candidates


def _is_model_not_found_error(exc: Exception) -> bool:
    text = str(exc)
    return (
        "NOT_FOUND" in text
        and "models/" in text
        and "generateContent" in text
    )


def _generate_json_content(contents: Any, temperature: float) -> Dict[str, Any]:
    client = _configure_client()
    errors: list[str] = []

    for model_name in _model_candidates():
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=contents,
                config={"temperature": temperature, "response_mime_type": "application/json"},
            )
            return _extract_json(_response_text(response))
        except Exception as exc:
            errors.append(f"{model_name}: {exc}")
            if _is_model_not_found_error(exc):
                continue
            raise

    raise RuntimeError(
        "No compatible Gemini model was found for generateContent. "
        f"Tried: {', '.join(_model_candidates())}. "
        f"Errors: {' | '.join(errors)}"
    )


def _audio_contents(prompt: str, audio_bytes: bytes, mime_type: str) -> Any:
    if hasattr(genai, "types") and hasattr(genai.types, "Part"):
        return [prompt, genai.types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)]
    return [prompt, {"mime_type": mime_type, "data": audio_bytes}]


def _extract_plate_aaa999(value: str) -> str | None:
    match = re.search(r"\b([A-Z]{3})[- ]?(\d{3})\b", value.upper())
    if not match:
        return None
    return f"{match.group(1)}{match.group(2)}"


def _mock_extract(raw_text: str) -> Dict[str, Any]:
    upper = raw_text.upper()
    plate_match = re.search(r"\b([A-Z]{2,4}[- ]?\d{2,4})\b", upper)
    plate = plate_match.group(1).replace("-", "").replace(" ", "") if plate_match else None

    severity = 3
    severity_match = re.search(r"\b([1-5])\b", raw_text)
    if severity_match:
        severity = int(severity_match.group(1))
    elif any(word in upper for word in ["URGENTE", "CRITICO", "CRÍTICO", "GRAVE"]):
        severity = 5
    elif any(word in upper for word in ["LEVE", "MINOR", "BAJO"]):
        severity = 2

    category = "Other"
    keyword_map = {
        "ENGINE": ["MOTOR", "ENGINE", "ACEITE", "HUMO", "TEMPERATURA"],
        "TYRES": ["LLANTA", "NEUMATICO", "NEUMÁTICO", "TYRE", "TIRE"],
        "LIGHTS": ["LUZ", "LUCES", "FARO", "LIGHT"],
        "BRAKES": ["FRENO", "FRENOS", "BRAKE"],
        "TRANSMISSION": ["CAJA", "TRANSMISION", "TRANSMISIÓN", "EMBRAGUE"],
        "SUSPENSION": ["SUSPENSION", "SUSPENSIÓN", "AMORTIGUADOR"],
        "ELECTRICAL": ["BATERIA", "BATERÍA", "ELECTRICO", "ELÉCTRICO", "ALTERNADOR"],
    }
    for key, keywords in keyword_map.items():
        if any(keyword in upper for keyword in keywords):
            category = key.title() if key != "TYRES" else "Tyres"
            break

    payload = {
        "plate": plate or "PENDIENTE",
        "issue_description": raw_text.strip(),
        "severity_level": severity,
        "system_category": category,
    }

    if not plate:
        payload["missing_info"] = "Placa no encontrada en el reporte."

    return payload


def _mock_recover(raw_text: str, error_message: str, previous_json: Dict[str, Any]) -> Dict[str, Any]:
    recovered = _mock_extract(raw_text)
    if error_message:
        recovered["missing_info"] = f"Corregido en mock: {error_message[:160]}"
    for key in ["plate", "issue_description", "severity_level", "system_category"]:
        if key in previous_json and previous_json[key]:
            recovered[key] = previous_json[key]
    return recovered


def extract_report_from_audio(audio_bytes: bytes, mime_type: str) -> Dict[str, Any]:
    if _should_mock():
        return _mock_extract("Reporte de audio - transcripcion no disponible en modo mock")

    prompt = (
        "You are a maintenance specialist at Navitrans. "
        "Listen to the driver's audio report and extract a JSON object. "
        "Required keys: plate, issue_description, severity_level (1-5), system_category. "
        "system_category must be one of: Engine, Tyres, Lights, Brakes, Transmission, Suspension, Electrical, Other. "
        "If information is missing, add a missing_info field with a brief note. "
        "Return only valid JSON."
    )
    try:
        return _generate_json_content(_audio_contents(prompt, audio_bytes, mime_type), temperature=0.2)
    except Exception as exc:
        raise RuntimeError(f"Audio extraction failed: {exc}") from exc


def extract_report_l1(raw_text: str) -> Dict[str, Any]:
    if _should_mock():
        return _mock_extract(raw_text)
    prompt = (
        "You are a maintenance specialist at Navitrans. "
        "Extract a JSON object from the driver's report. "
        "Required keys: plate, issue_description, severity_level (1-5), system_category. "
        "If information is missing, add a missing_info field with a brief note. "
        "Return only valid JSON.\n\n"
        f"Driver report: {raw_text}"
    )
    try:
        return _generate_json_content(prompt, temperature=0.2)
    except Exception as exc:
        raise RuntimeError(f"L1 extraction failed: {exc}") from exc


def recover_report_l2(raw_text: str, error_message: str, previous_json: Dict[str, Any]) -> Dict[str, Any]:
    if _should_mock():
        return _mock_recover(raw_text, error_message, previous_json)
    prompt = (
        "You are an auditor AI. The API rejected the previous JSON with error: "
        f"{error_message}. Based on the original report, fix the JSON. "
        "Return only valid JSON with keys: plate, issue_description, severity_level (1-5), system_category, "
        "and missing_info if needed.\n\n"
        f"Original report: {raw_text}\n"
        f"Previous JSON: {json.dumps(previous_json)}"
    )
    try:
        return _generate_json_content(prompt, temperature=0.1)
    except Exception as exc:
        raise RuntimeError(f"L2 recovery failed: {exc}") from exc


def _to_bool(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "si", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
    return value


def _sanitize_issue_updates(raw: Dict[str, Any]) -> Dict[str, Any]:
    sanitized: Dict[str, Any] = {}
    for key, value in raw.items():
        if key not in ISSUE_KEYS:
            continue
        if isinstance(value, str):
            value = value.strip()
            if not value:
                continue
        if key in {"reportedById", "responsibleId", "associatedLaborId"}:
            if isinstance(value, str) and value.isdigit():
                value = int(value)
        if key == "odometer":
            if isinstance(value, str):
                normalized = value.replace(",", ".")
                try:
                    value = float(normalized)
                except ValueError:
                    continue
        if key == "reportedAt":
            if isinstance(value, str):
                normalized_reported_at = normalize_reported_at(value)
                if not normalized_reported_at:
                    continue
                value = normalized_reported_at
        if key == "sendMail":
            value = _to_bool(value)
            if not isinstance(value, bool):
                continue
        if key == "priority" and isinstance(value, str):
            value = value.lower()
        sanitized[key] = value
    return sanitized


def _mock_extract_issue_updates(raw_text: str) -> Dict[str, Any]:
    updates: Dict[str, Any] = {}
    text = raw_text.strip()
    extracted_plate = _extract_plate_aaa999(text)
    if extracted_plate:
        updates["vehicleCode"] = extracted_plate

    normalized_reported_at = normalize_reported_at(text)
    if normalized_reported_at:
        updates["reportedAt"] = normalized_reported_at

    comment_match = re.search(r"(?:comentario|comment|detalle)\s*[:\-]\s*(.+)$", text, re.IGNORECASE)
    if comment_match:
        updates["comment"] = comment_match.group(1).strip()
    elif len(text) >= 12 and not updates.get("vehicleCode") and not updates.get("reportedAt"):
        updates["comment"] = text

    return _sanitize_issue_updates(updates)


def extract_issue_updates(raw_text: str, current_draft: Dict[str, Any]) -> Dict[str, Any]:
    if _should_mock():
        return _mock_extract_issue_updates(raw_text)
    heuristic_updates = _mock_extract_issue_updates(raw_text)

    prompt = (
        "You extract maintenance issue data from a single user message in Spanish. "
        "Be flexible with conversational language. "
        "Never invent values. Only return values explicitly present in this message. "
        "Return only a JSON object with zero or more keys from this allowlist: "
        "vehicleCode, reportedAt, comment. "
        "vehicleCode is a vehicle plate and must be normalized to AAA999 when detected. "
        "reportedAt can be natural language (for example: 'hoy 4:20 pm' or '05/02/2026 16:20'). "
        "If reportedAt is natural language, convert it to ISO8601 UTC before returning JSON. "
        "comment should capture the incident description text when present. "
        "If nothing useful is present, return {}.\n\n"
        f"Current draft (for context only): {json.dumps(current_draft, ensure_ascii=True)}\n"
        f"User message: {raw_text}"
    )
    try:
        parsed = _generate_json_content(prompt, temperature=0)
        sanitized = _sanitize_issue_updates(parsed)
        if "vehicleCode" in sanitized:
            normalized_plate = _extract_plate_aaa999(sanitized["vehicleCode"])
            if normalized_plate:
                sanitized["vehicleCode"] = normalized_plate
            else:
                sanitized.pop("vehicleCode", None)
        return {**heuristic_updates, **sanitized}
    except Exception:
        # Never break the conversation flow because of model quota/errors.
        # Return whatever deterministic parsing could infer (possibly {}).
        return heuristic_updates


def extract_issue_updates_from_audio(audio_bytes: bytes, mime_type: str, current_draft: Dict[str, Any]) -> Dict[str, Any]:
    if _should_mock():
        return {}

    prompt = (
        "You extract maintenance issue data from a driver's audio in Spanish. "
        "Return only JSON with zero or more keys from: vehicleCode, reportedAt, comment. "
        "Do not invent values. "
        "vehicleCode must be normalized to AAA999 when detected. "
        "reportedAt must be ISO8601 UTC when detected. "
        f"Current draft (context only): {json.dumps(current_draft, ensure_ascii=True)}."
    )
    try:
        parsed = _generate_json_content(_audio_contents(prompt, audio_bytes, mime_type), temperature=0.1)
        sanitized = _sanitize_issue_updates(parsed)
        if "vehicleCode" in sanitized:
            normalized_plate = _extract_plate_aaa999(sanitized["vehicleCode"])
            if normalized_plate:
                sanitized["vehicleCode"] = normalized_plate
            else:
                sanitized.pop("vehicleCode", None)
        return sanitized
    except Exception as exc:
        raise RuntimeError(f"Issue audio extraction failed: {exc}") from exc


def _mock_issue_assistant_message(intent: str, missing_fields: List[str], fallback_message: str) -> str:
    if intent == "ask_comment_detail":
        variants = [
            "Entiendo. Tienes algun dato mas para dejar mejor documentada la novedad?",
            "Perfecto. Puedes contarme un poco mas del evento para registrarlo mejor?",
            "Gracias. Si tienes algun detalle adicional, compartemelo para completar la novedad.",
        ]
        return random.choice(variants)
    if intent == "ask_missing_field" and missing_fields:
        field = missing_fields[0]
        if field == "vehicleCode":
            return "Para continuar, comparteme la placa del vehiculo (ejemplo: XYZ123)."
        if field == "reportedAt":
            return "Me ayudas con la fecha y hora del evento? Puede ser en formato natural."
        if field == "comment":
            return "Cuentame un poco mas sobre lo que paso para dejar el comentario completo."
    return fallback_message


def generate_issue_assistant_message(
    *,
    intent: str,
    user_message: str,
    draft: Dict[str, Any],
    missing_fields: List[str],
    fallback_message: str,
    context: Dict[str, Any] | None = None,
) -> str:
    if _should_mock():
        return _mock_issue_assistant_message(intent, missing_fields, fallback_message)

    prompt = (
        "Eres un asistente conversacional para registrar novedades de flota en espanol. "
        "Debes sonar natural, cercano y profesional, como una persona real. "
        "Mantente estricto en el objetivo: solo registrar una novedad y pedir los datos faltantes. "
        "No cambies de tema, no inventes datos, no pidas campos fuera de: placa(vehicleCode), fecha/hora(reportedAt), comentario(comment). "
        "Si intent='ask_comment_detail', pide mas detalle con una pregunta breve y diferente a la anterior si existe. "
        "Si intent='ask_missing_field', pregunta solo por el primer campo faltante. "
        "Devuelve solo JSON con la clave assistant_message.\n\n"
        f"Intent: {intent}\n"
        f"User message: {user_message}\n"
        f"Current draft: {json.dumps(draft, ensure_ascii=True)}\n"
        f"Missing fields: {json.dumps(missing_fields, ensure_ascii=True)}\n"
        f"Extra context: {json.dumps(context or {}, ensure_ascii=True)}\n"
        f"Fallback (si no puedes mejorar): {fallback_message}"
    )
    try:
        parsed = _generate_json_content(prompt, temperature=0.5)
        message = parsed.get("assistant_message")
        if isinstance(message, str) and message.strip():
            return message.strip()
    except Exception:
        pass
    return fallback_message


def _sanitize_next_action(value: Any) -> str:
    if not isinstance(value, str):
        return "ask_missing"
    normalized = value.strip().lower()
    allowed = {"ask_missing", "ask_detail", "confirm", "approved"}
    return normalized if normalized in allowed else "ask_missing"


def orchestrate_issue_turn(
    *,
    user_message: str,
    draft: Dict[str, Any],
    missing_fields: List[str],
    awaiting_comment_detail: bool,
    awaiting_approval: bool,
    comment_followups: int,
    max_comment_followups: int,
    last_assistant_message: str | None = None,
) -> Dict[str, Any]:
    heuristic_updates = _mock_extract_issue_updates(user_message)

    if _should_mock():
        if awaiting_comment_detail:
            assistant_message = _mock_issue_assistant_message("ask_comment_detail", [], "")
            next_action = "ask_detail"
        elif awaiting_approval:
            assistant_message = "Responde 'si' para simular el envio o 'no' para editar."
            next_action = "confirm"
        else:
            assistant_message = _mock_issue_assistant_message("ask_missing_field", missing_fields, "")
            next_action = "ask_missing"
        return {
            "assistant_message": assistant_message,
            "extracted_updates": heuristic_updates,
            "next_action": next_action,
        }

    prompt = (
        "Eres un asistente de novedades de flota en espanol. "
        "Tu tarea en cada turno es: 1) extraer campos, 2) redactar la siguiente respuesta al usuario. "
        "No inventes datos. Mantente en tema. "
        "Campos permitidos: vehicleCode, reportedAt, comment. "
        "vehicleCode debe ser AAA999. reportedAt en ISO8601 UTC. "
        "Devuelve solo JSON con: assistant_message (string), extracted_updates (object), next_action (ask_missing|ask_detail|confirm|approved).\n\n"
        f"user_message: {user_message}\n"
        f"draft: {json.dumps(draft, ensure_ascii=True)}\n"
        f"missing_fields: {json.dumps(missing_fields, ensure_ascii=True)}\n"
        f"awaiting_comment_detail: {awaiting_comment_detail}\n"
        f"awaiting_approval: {awaiting_approval}\n"
        f"comment_followups: {comment_followups}\n"
        f"max_comment_followups: {max_comment_followups}\n"
        f"last_assistant_message: {last_assistant_message or ''}\n"
        "Si ya tienes toda la informacion requerida, usa next_action=confirm."
    )
    try:
        parsed = _generate_json_content(prompt, temperature=0.45)
        extracted_raw = parsed.get("extracted_updates", {})
        if not isinstance(extracted_raw, dict):
            extracted_raw = {}
        extracted_updates = _sanitize_issue_updates(extracted_raw)
        if "vehicleCode" in extracted_updates:
            normalized_plate = _extract_plate_aaa999(extracted_updates["vehicleCode"])
            if normalized_plate:
                extracted_updates["vehicleCode"] = normalized_plate
            else:
                extracted_updates.pop("vehicleCode", None)
        merged_updates = {**heuristic_updates, **extracted_updates}
        assistant_message = parsed.get("assistant_message")
        if not isinstance(assistant_message, str) or not assistant_message.strip():
            assistant_message = _mock_issue_assistant_message("ask_missing_field", missing_fields, "")
        return {
            "assistant_message": assistant_message.strip(),
            "extracted_updates": merged_updates,
            "next_action": _sanitize_next_action(parsed.get("next_action")),
        }
    except Exception:
        return {
            "assistant_message": _mock_issue_assistant_message("ask_missing_field", missing_fields, ""),
            "extracted_updates": heuristic_updates,
            "next_action": "ask_missing",
        }
