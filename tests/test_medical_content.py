import unittest

from inference import CLASSES
from medical_content import (
    CONTENT,
    condition_for_label,
    education_for_label,
    format_condition_text,
)


class MedicalContentTests(unittest.TestCase):
    def test_entries_match_model_classes_and_are_marked_for_review(self) -> None:
        self.assertTrue(set(CLASSES).issubset(CONTENT["conditions"]))

        for label in CLASSES:
            condition = condition_for_label(label)
            self.assertEqual(condition["review_status"], "NEEDS CLINICAL REVIEW")
            self.assertTrue(condition["source_url"].startswith("https://"))

    def test_opacity_and_viral_pneumonia_are_not_presented_as_diagnoses(self) -> None:
        opacity = condition_for_label("Lung Opacity")
        viral_pneumonia = condition_for_label("Viral Pneumonia")
        self.assertIn("not a diagnosis", opacity["result_message"])
        self.assertIn("does not by itself establish an infection", opacity["plain_language_meaning"])
        self.assertIn("not a diagnosis", viral_pneumonia["result_message"])
        self.assertIn("cannot confirm", viral_pneumonia["plain_language_meaning"])

    def test_education_includes_emergency_guidance_for_api_and_ui(self) -> None:
        education = education_for_label("Normal")
        self.assertIn("condition", education)
        self.assertIn("emergency_guidance", education)

        rendered = format_condition_text("Normal")
        self.assertIn("Emergency warning signs", rendered)
        self.assertIn("low model score", rendered)
        self.assertIn("does not rule out disease", rendered)
        self.assertIn("NEEDS CLINICAL REVIEW", rendered)

    def test_class_profiles_and_score_tiers_drive_patient_actions(self) -> None:
        viral = condition_for_label("Viral Pneumonia")
        self.assertIn("lower respiratory tract", viral["plain_language_meaning"])
        self.assertIn("Pulmonologist or General Physician", viral["when_to_seek_care"])
        self.assertIn("pulse oximetry", viral["what_to_consider_next"])

        opacity = condition_for_label("Lung Opacity")
        for cause in ("fluid", "inflammation", "infection", "other pulmonary changes"):
            self.assertIn(cause, opacity["plain_language_meaning"])
        self.assertIn("Pulmonologist or Radiologist", opacity["specialist_type"])

        high = education_for_label("Viral Pneumonia", 0.75)["condition"]
        moderate = education_for_label("Lung Opacity", 0.50)["condition"]
        low = education_for_label("Lung Opacity", 0.49)["condition"]
        normal = education_for_label("Normal", 0.95)["condition"]

        self.assertEqual(high["score_tier"], "High")
        self.assertTrue(high["show_specialist_directory"])
        self.assertIn("24–48 hours", high["action_guidance"])
        self.assertEqual(moderate["score_tier"], "Moderate")
        self.assertTrue(moderate["show_verification_option"])
        self.assertIn("Clinical Verification Packet", moderate["action_guidance"])
        self.assertEqual(low["score_tier"], "Low")
        self.assertFalse(low["show_specialist_directory"])
        self.assertEqual(normal["score_tier"], "High")
        self.assertEqual(normal["action_title"], "Routine follow-up")
        self.assertFalse(normal["show_specialist_directory"])


if __name__ == "__main__":
    unittest.main()
