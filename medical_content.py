import json
import math
from pathlib import Path
from typing import Any

from inference import CLASSES


CONTENT_PATH = Path(__file__).resolve().parent / "content" / "conditions.json"
HIGH_SCORE_THRESHOLD = 0.75
MODERATE_SCORE_THRESHOLD = 0.50
ABNORMAL_LABELS = {"Pneumonia", "Viral Pneumonia", "Lung Opacity"}
REQUIRED_CONDITION_FIELDS = {
    "review_status",
    "result_message",
    "plain_language_meaning",
    "common_symptoms",
    "when_to_seek_care",
    "what_to_consider_next",
    "specialist_type",
    "source_url",
}

with CONTENT_PATH.open(encoding="utf-8") as content_file:
    CONTENT: dict[str, Any] = json.load(content_file)

conditions = CONTENT.get("conditions")
if not isinstance(conditions, dict) or not set(CLASSES).issubset(conditions):
    raise RuntimeError("Medical content must include every model class.")

for class_name in CLASSES:
    condition = conditions[class_name]
    if not REQUIRED_CONDITION_FIELDS.issubset(condition):
        raise RuntimeError(f"Medical content for {class_name!r} is incomplete.")
    if condition["review_status"] != "NEEDS CLINICAL REVIEW":
        raise RuntimeError(f"Medical content for {class_name!r} needs review.")
    if not condition["source_url"].startswith("https://"):
        raise RuntimeError(f"Medical content for {class_name!r} needs an HTTPS source.")

emergency_guidance = CONTENT.get("emergency_guidance")
if (
    not isinstance(emergency_guidance, dict)
    or emergency_guidance.get("review_status") != "NEEDS CLINICAL REVIEW"
    or not emergency_guidance.get("source_urls")
    or any(not url.startswith("https://") for url in emergency_guidance["source_urls"])
):
    raise RuntimeError("Emergency guidance needs review and valid HTTPS sources.")


def condition_for_label(label: str) -> dict[str, Any]:
    try:
        return conditions[label]
    except KeyError as exc:
        raise RuntimeError(f"No reviewed-content entry exists for {label!r}.") from exc


def score_tier_for_score(score: float) -> str:
    if not math.isfinite(score) or not 0 <= score <= 1:
        raise ValueError("Model score must be between 0 and 1.")
    if score >= HIGH_SCORE_THRESHOLD:
        return "High"
    if score >= MODERATE_SCORE_THRESHOLD:
        return "Moderate"
    return "Low"


def _action_for_result(label: str, score_tier: str) -> dict[str, Any]:
    if label not in ABNORMAL_LABELS:
        return {
            "action_title": "Routine follow-up",
            "action_guidance": (
                "The model did not flag strong patterns in this class. An AI "
                "screening score cannot rule out early or subtle conditions. "
                "Consult a doctor if respiratory symptoms persist or concern you."
            ),
            "when_to_seek_care": (
                "Arrange routine medical follow-up for persistent or concerning "
                "respiratory symptoms. Seek emergency care for the warning signs "
                "shown below."
            ),
            "show_specialist_directory": False,
            "show_verification_option": False,
        }

    if score_tier == "High":
        return {
            "action_title": "Prompt clinical review (within 24–48 hours)",
            "action_guidance": (
                "Consider prompt review by the listed specialist type within "
                "24–48 hours. This is an uncalibrated AI screening indicator, "
                "not a diagnosis or individualized medical triage."
            ),
            "when_to_seek_care": (
                "For a high screening-score tier, consider prompt specialist "
                "review within 24–48 hours. Seek emergency care immediately for "
                "the warning signs shown below."
            ),
            "show_specialist_directory": True,
            "show_verification_option": False,
        }
    if score_tier == "Moderate":
        return {
            "action_title": "Schedule a clinical review",
            "action_guidance": (
                "Arrange a review with a physician or Pulmonologist. You can "
                "also request a second opinion using the Clinical Verification "
                "Packet; this score is not a diagnosis."
            ),
            "when_to_seek_care": (
                "Schedule a clinical review with a physician or Pulmonologist, "
                "particularly if symptoms are present or persistent. Seek "
                "emergency care for the warning signs shown below."
            ),
            "show_specialist_directory": False,
            "show_verification_option": True,
        }
    return {
        "action_title": "Routine follow-up",
        "action_guidance": (
            "This lower model-score tier does not rule out a condition. Discuss "
            "persistent, worsening, or concerning symptoms with a doctor."
        ),
        "when_to_seek_care": (
            "Arrange routine follow-up if symptoms persist or concern you; a "
            "lower model score cannot rule out disease. Seek emergency care for "
            "the warning signs shown below."
        ),
        "show_specialist_directory": False,
        "show_verification_option": False,
    }


def education_for_label(
    label: str, score: float | None = None
) -> dict[str, Any]:
    condition = dict(condition_for_label(label))
    if score is None:
        score_tier = "Not available"
    else:
        score_tier = score_tier_for_score(score)
    condition["score_tier"] = score_tier
    condition["score_value"] = score
    condition.update(_action_for_result(label, score_tier))
    return {
        "condition": condition,
        "emergency_guidance": CONTENT["emergency_guidance"],
        "consult_url": "/consult?focus=respiratory",
        "emergency_call_link": "tel:112",
    }


def format_condition_text(label: str, score: float | None = None) -> str:
    condition = education_for_label(label, score)["condition"]
    emergency = CONTENT["emergency_guidance"]
    sources = [condition["source_url"], *condition.get("additional_source_urls", [])]
    source_links = ", ".join(f"[source]({url})" for url in sources)
    emergency_sources = ", ".join(
        f"[source]({url})" for url in emergency["source_urls"]
    )

    return f"""### {condition['result_message']}

**What this means:** {condition['plain_language_meaning']}

**Common symptoms:** {condition['common_symptoms']}

**When to seek care:** {condition['when_to_seek_care']}

**What to consider next:** {condition['what_to_consider_next']}

**Clinician type:** {condition['specialist_type']}

**Model score tier:** {condition['score_tier']}
**Recommended action:** {condition['action_title']}. {condition['action_guidance']}

> **{emergency['title']}:** {emergency['message']}

**Content status:** {condition['review_status']}.  
**Sources:** {source_links}  
**Emergency guidance sources:** {emergency_sources}

A low model score or a Normal top class does not rule out disease. Model scores
are not verified as calibrated probabilities.
"""
