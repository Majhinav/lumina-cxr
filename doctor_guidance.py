import json
import math
import os
import re
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote

from medical_content import score_tier_for_score


DOCTORS_PATH = Path(__file__).resolve().with_name("doctors.json")


def _configured_threshold() -> float:
    raw_threshold = os.getenv("PNEUMONIA_ROUTING_THRESHOLD", "0.5")
    try:
        threshold = float(raw_threshold)
    except ValueError as exc:
        raise RuntimeError(
            "PNEUMONIA_ROUTING_THRESHOLD must be a number from 0 to 1."
        ) from exc
    if not math.isfinite(threshold) or not 0 <= threshold <= 1:
        raise RuntimeError(
            "PNEUMONIA_ROUTING_THRESHOLD must be a number from 0 to 1."
        )
    return threshold


PNEUMONIA_ROUTING_THRESHOLD = _configured_threshold()
REQUIRED_DOCTOR_FIELDS = {
    "id",
    "name",
    "specialty",
    "qualification",
    "experience_years",
    "hospital",
    "city",
    "locality",
    "focus_areas",
    "booking_url",
    "teleconsult_available",
}
MARKDOWN_SPECIAL_CHARS = re.compile(r"([\\`*_{}\[\]()#+.!|>])")


def load_doctors(filepath: str | Path = DOCTORS_PATH) -> list[dict[str, Any]]:
    with Path(filepath).open(encoding="utf-8") as doctors_file:
        doctors = json.load(doctors_file)
    if not isinstance(doctors, list) or any(
        not isinstance(doctor, dict)
        or not REQUIRED_DOCTOR_FIELDS.issubset(doctor)
        or not isinstance(doctor.get("booking_url"), str)
        or not doctor["booking_url"].startswith("https://")
        for doctor in doctors
    ):
        raise RuntimeError("The curated doctors directory has an invalid entry.")
    return doctors


def generate_pneumonia_guidance(
    predicted_class: str,
    scores_per_class: dict[str, float],
    threshold: float = PNEUMONIA_ROUTING_THRESHOLD,
    user_city: str | None = "Bengaluru",
) -> dict[str, Any]:
    if not math.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError("Routing threshold must be between 0 and 1.")
    if predicted_class not in scores_per_class:
        raise ValueError("The predicted class must have a model score.")
    for label, score in scores_per_class.items():
        if not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError(f"Model score for {label!r} must be between 0 and 1.")

    predicted_score = scores_per_class[predicted_class]
    routing_classes = ("Viral Pneumonia", "Lung Opacity", "Pneumonia")
    eligible_classes = [
        (label, scores_per_class[label])
        for label in routing_classes
        if label in scores_per_class and scores_per_class[label] >= threshold
    ]
    if not eligible_classes:
        score_tier = score_tier_for_score(predicted_score)
        return {
            "alert": False,
            "urgent": False,
            "model_class": predicted_class,
            "model_score": predicted_score,
            "score_tier": score_tier,
            "threshold": threshold,
            "message": (
                f"### {predicted_class} model class "
                f"({predicted_score:.1%}; {score_tier} score tier; uncalibrated)\n"
                "No Viral Pneumonia or Lung Opacity score met the app's "
                f"specialist-routing threshold ({threshold:.1%}; uncalibrated). "
                "A lower score or Normal class does not rule out disease. "
                "Discuss persistent symptoms or concerns with a qualified "
                "healthcare professional."
            ),
            "doctors": [],
        }

    model_class, model_score = max(eligible_classes, key=lambda item: item[1])
    score_tier = score_tier_for_score(model_score)
    urgent = score_tier == "High"
    city = user_city.strip() if user_city else ""
    matched_doctors = (
        [
            doctor
            for doctor in load_doctors()
            if city and doctor["city"].strip().casefold() == city.casefold()
        ]
        if urgent
        else []
    )
    safe_city = MARKDOWN_SPECIAL_CHARS.sub(
        r"\\\1", escape(city or "your area")
    )
    if urgent:
        action = (
            "Consider prompt specialist consultation within 24–48 hours. "
            "This uncalibrated score is not a diagnosis or individualized "
            "medical triage."
        )
    else:
        action = (
            "Schedule a clinical review with a physician or Pulmonologist. "
            "Consider the Clinical Verification Packet for a second opinion; "
            "this score is not a diagnosis."
        )
    lines = [
        f"### {model_class} screening indicator "
        f"({model_score:.1%}; {score_tier} score tier; uncalibrated)",
        f"This meets the app's specialist-routing threshold "
        f"({threshold:.1%}; uncalibrated). {action}",
        "",
    ]
    if urgent:
        lines.append(
            "The following directory entries were supplied by the project and "
            "have not been independently verified. They are not confirmed as "
            "nearby or suitable for a specific condition; call to confirm "
            "qualifications, availability, and booking details."
        )

    if matched_doctors:
        lines.append(f"\n#### Project directory entries for {safe_city}")
        for doctor in matched_doctors[:3]:
            booking_label = (
                "Open Practo (general site; not a provider-specific booking link)"
                if doctor["booking_url"].rstrip("/") == "https://practo.com"
                else "Open supplied booking link"
            )
            teleconsult = (
                "Directory lists teleconsultation"
                if doctor["teleconsult_available"]
                else "Directory does not list teleconsultation"
            )
            lines.append(
                f"- **{doctor['name']}** ({doctor['qualification']}) — "
                f"{doctor['hospital']}, {doctor['locality']}. {teleconsult}. "
                f"[{booking_label}]({doctor['booking_url']})"
            )
    elif urgent and city:
        city_slug = quote(city.casefold().replace(" ", "-"), safe="-")
        fallback_url = f"https://www.practo.com/{city_slug}/pulmonologist"
        lines.append(
            f"\nNo project directory entries match {safe_city}. "
            f"[Search Practo for pulmonologists in {safe_city}]({fallback_url}) "
            "(external search link; confirm provider details directly)."
        )
    elif urgent:
        lines.append(
            "\nNo directory city was selected. Use the Consult map to search "
            "nearby or enter a city to view matching directory entries."
        )

    return {
        "alert": True,
        "urgent": urgent,
        "model_class": model_class,
        "model_score": model_score,
        "score_tier": score_tier,
        "threshold": threshold,
        "message": "\n".join(lines),
        "doctors": matched_doctors[:3],
    }


def format_pneumonia_guidance(guidance: dict[str, Any]) -> str:
    return guidance["message"]
