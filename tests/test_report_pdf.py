import unittest

from report_pdf import _wrap_report_lines


class ReportPdfTests(unittest.TestCase):
    def test_report_uses_predicted_class_name_and_its_percentage(self) -> None:
        lines = _wrap_report_lines(
            {
                "prediction": "Viral Pneumonia",
                "scores": {
                    "Lung Opacity": 0.1,
                    "Normal": 0.08,
                    "Viral Pneumonia": 0.82,
                },
                "findings": {
                    "condition": {
                        "score_tier": "High",
                        "plain_language_meaning": "A screening label.",
                        "action_title": "Prompt clinical review",
                        "action_guidance": "Consider clinician review.",
                    },
                    "emergency_guidance": {"message": "Emergency signs."},
                },
            },
            packet=False,
        )

        report_text = " ".join(lines)
        self.assertIn("Top predicted class: Viral Pneumonia", report_text)
        self.assertIn("82.0% (uncalibrated)", report_text)
        self.assertIn("Score tier: High", report_text)
        self.assertNotIn("Pneumonia score:", report_text)


if __name__ == "__main__":
    unittest.main()
