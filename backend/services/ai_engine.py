import json
import os
import re
from typing import Any, Dict

import google.generativeai as genai


MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _should_mock() -> bool:
    env_value = os.getenv("MOCK_AI", "")
    if env_value:
        return _truthy(env_value)
    return not os.getenv("GOOGLE_API_KEY", "")


def _configure_client() -> None:
    api_key = os.getenv("GOOGLE_API_KEY", "")
    if not api_key:
        raise RuntimeError("GOOGLE_API_KEY is not set")
    genai.configure(api_key=api_key)


def _extract_json(text: str) -> Dict[str, Any]:
    text = text.strip()
    if text.startswith("{") and text.endswith("}"):
        return json.loads(text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(text[start : end + 1])
    raise ValueError("No JSON object found in model response")


def _model() -> genai.GenerativeModel:
    _configure_client()
    return genai.GenerativeModel(MODEL_NAME)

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
    model = _model()
    response = model.generate_content(
        [prompt, {"mime_type": mime_type, "data": audio_bytes}],
        generation_config={"temperature": 0.2, "response_mime_type": "application/json"},
    )
    return _extract_json(response.text)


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
    model = _model()
    response = model.generate_content(
        prompt,
        generation_config={"temperature": 0.2, "response_mime_type": "application/json"},
    )
    return _extract_json(response.text)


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
    model = _model()
    response = model.generate_content(
        prompt,
        generation_config={"temperature": 0.1, "response_mime_type": "application/json"},
    )
    return _extract_json(response.text)
