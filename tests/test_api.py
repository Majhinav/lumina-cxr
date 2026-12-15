import io
import re
import secrets
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import bcrypt
from bson import ObjectId
from fastapi.testclient import TestClient
from PIL import Image

import consult
from api import SCAN_STORAGE_DIR
from app import app, predict_disease
from inference import CLASSES


def png_fixture() -> bytes:
    image = Image.new("L", (224, 224), 96)
    encoded = io.BytesIO()
    image.save(encoded, format="PNG")
    return encoded.getvalue()


class APIAuthAndOwnershipTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app, base_url="https://testserver")
        self.client.__enter__()
        self.database = self.client.app.state.database
        self.email_prefix = f"phase2-{secrets.token_hex(8)}"
        self.user_ids: set[str] = set()

    def tearDown(self) -> None:
        user_ids = list(self.user_ids)
        if user_ids:
            object_ids = [ObjectId(user_id) for user_id in user_ids]
            scans = list(
                self.database["scans"].find({"user_id": {"$in": object_ids}})
            )
            for scan in scans:
                path = Path(scan["image_storage_path"])
                if path.parent == SCAN_STORAGE_DIR and path.is_file():
                    path.unlink()
            self.database["verification_requests"].delete_many(
                {"user_id": {"$in": object_ids}}
            )
            self.database["scans"].delete_many({"user_id": {"$in": object_ids}})
            self.database["users"].delete_many({"_id": {"$in": object_ids}})
        self.client.__exit__(None, None, None)

    def _register(self, suffix: str) -> tuple[str, str, dict[str, Any]]:
        csrf = self.client.get("/api/auth/csrf").json()["csrf_token"]
        response = self.client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={
                "name": f"Test User {suffix}",
                "email": f"{self.email_prefix}-{suffix}@example.test",
                "password": "test-password-for-phase-two",
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        payload = response.json()
        self.user_ids.add(payload["user"]["id"])
        session_cookie = response.cookies.get("lumina_session")
        self.assertIsNotNone(session_cookie)
        return session_cookie, payload["csrf_token"], payload["user"]

    def _select_session(self, cookie_value: str) -> None:
        self.client.cookies.clear()
        self.client.cookies.set("lumina_session", cookie_value)

    def _create_scan(self, csrf_token: str, filename: str) -> dict[str, Any]:
        response = self.client.post(
            "/api/scans",
            headers={"X-CSRF-Token": csrf_token},
            files={"file": (filename, png_fixture(), "image/png")},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertNotIn("image_storage_path", response.json())
        scan = response.json()
        findings = scan["findings"]
        predicted_score = scan["scores"][scan["prediction"]]
        self.assertEqual(findings["condition"]["score_value"], predicted_score)
        self.assertIn(
            findings["condition"]["score_tier"], {"High", "Moderate", "Low"}
        )
        self.assertEqual(
            findings["condition"]["review_status"], "NEEDS CLINICAL REVIEW"
        )
        self.assertEqual(
            findings["emergency_guidance"]["review_status"],
            "NEEDS CLINICAL REVIEW",
        )
        self.assertEqual(
            findings["consult_url"], "/consult?focus=respiratory"
        )
        self.assertEqual(
            findings["emergency_call_link"], "tel:112"
        )
        self.assertIn("threshold", findings["pneumonia_guidance"])
        routing = findings["pneumonia_guidance"]
        routed_classes = [
            label
            for label in ("Viral Pneumonia", "Lung Opacity", "Pneumonia")
            if scan["scores"].get(label, 0) >= routing["threshold"]
        ]
        self.assertEqual(routing["alert"], bool(routed_classes))
        if routed_classes:
            expected_class = max(
                routed_classes, key=lambda label: scan["scores"][label]
            )
            self.assertEqual(routing["model_class"], expected_class)
            self.assertIn(
                f"({routing['model_score']:.1%};",
                routing["message"],
            )
        return scan

    def test_consult_page_explains_location_and_provider_limits(self) -> None:
        response = self.client.get("/consult?focus=respiratory")
        self.assertEqual(response.status_code, 200)
        page_text = re.sub(r"\s+", " ", response.text)
        self.assertIn("Use my current location", response.text)
        self.assertIn("city or PIN", response.text)
        self.assertIn("does not save live GPS coordinates", page_text)
        self.assertIn("cannot verify", page_text)
        self.assertIn("OpenStreetMap", page_text)
        self.assertIn("tel:112", response.text)
        script = self.client.get("/consult-assets/consult.js")
        self.assertEqual(script.status_code, 200)
        self.assertIn("navigator.geolocation.getCurrentPosition", script.text)
        self.assertIn('currentLocationButton.addEventListener("click"', script.text)
        self.assertIn("L.tileLayer", script.text)
        self.assertIn("/api/consult/geocode", script.text)
        self.assertIn("/api/consult/nearby", script.text)
        self.assertIn("Chest &amp; Respiratory Specialty Only", response.text)
        self.assertIn("All Nearby Hospitals &amp; Clinics", response.text)
        self.assertIn('value="specialty" checked', response.text)
        self.assertIn("healthcare_speciality", script.text)
        self.assertIn("toFixed(2)", script.text)
        self.assertIn("No facilities explicitly tagged as chest/pulmonary-only", script.text)
        self.assertNotIn("google.maps", script.text)
        self.assertNotIn("GOOGLE_MAPS_API_KEY", response.text)

    def test_dashboard_assets_and_consult_assets_do_not_conflict(self) -> None:
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("/app-assets/app.css", page.text)
        self.assertIn("/app-assets/app.js", page.text)
        self.assertIn("Overview Dashboard", page.text)
        self.assertIn("Compare scans", page.text)
        self.assertIn("My reports", page.text)
        self.assertNotIn("gradio-app", page.text)
        dashboard_script = self.client.get("/app-assets/app.js")
        consult_script = self.client.get("/consult-assets/consult.js")
        self.assertEqual(dashboard_script.status_code, 200)
        self.assertEqual(consult_script.status_code, 200)
        self.assertIn("javascript", dashboard_script.headers["content-type"])
        self.assertIn("javascript", consult_script.headers["content-type"])

    def test_nominatim_uses_identifying_user_agent_and_geocoding_is_cached(self) -> None:
        consult._GEOCODE_CACHE.clear()
        result = [{
            "lat": "12.97",
            "lon": "77.59",
            "display_name": "Bengaluru, India",
        }]
        with patch.object(consult, "_get_json", return_value=result) as geocode:
            first = self.client.post(
                "/api/consult/geocode", json={"query": "Bengaluru"}
            )
            second = self.client.post(
                "/api/consult/geocode", json={"query": " bengaluru "}
            )

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(geocode.call_count, 1)
        self.assertEqual(
            consult.USER_AGENT,
            "LuminaCXR/1.0 (+https://github.com/Majhinav/lumina-cxr)",
        )
        consult._GEOCODE_CACHE.clear()

    def test_nominatim_http_request_sends_identifying_user_agent(self) -> None:
        client = MagicMock()
        client.__enter__.return_value.get.return_value.json.return_value = []
        with patch("consult.httpx.Client", return_value=client) as client_factory:
            result = consult._get_json(
                consult.NOMINATIM_URL,
                params={"q": "Bengaluru", "format": "jsonv2", "limit": "1"},
            )

        self.assertEqual(result, [])
        self.assertEqual(
            client_factory.call_args.kwargs["headers"]["User-Agent"],
            consult.USER_AGENT,
        )
        client.__enter__.return_value.get.assert_called_once()

    def test_overpass_results_use_only_reported_osm_tags_and_are_cached(self) -> None:
        consult._OVERPASS_CACHE.clear()
        response_data = {
            "elements": [{
                "type": "node",
                "id": 123,
                "lat": 12.97,
                "lon": 77.59,
                "tags": {
                    "amenity": "clinic",
                    "name": "Respiratory Clinic",
                    "healthcare:speciality": "pulmonology",
                    "department": "Chest medicine",
                    "phone": "+91 80 1234 5678",
                },
            }]
        }
        with patch.object(consult, "_post_overpass", return_value=response_data) as query:
            first = self.client.post(
                "/api/consult/nearby",
                json={"lat": 12.97, "lon": 77.59, "radius_m": 15000},
            )
            second = self.client.post(
                "/api/consult/nearby",
                json={"lat": 12.97, "lon": 77.59, "radius_m": 15000},
            )

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(query.call_count, 1)
        facility = first.json()["facilities"][0]
        overpass_query = query.call_args.args[0]
        self.assertEqual(facility["name"], "Respiratory Clinic")
        self.assertEqual(facility["address"], "Not available")
        self.assertEqual(facility["healthcare_speciality"], "pulmonology")
        self.assertEqual(facility["department"], "Chest medicine")
        self.assertEqual(facility["website"], "Not available")
        self.assertTrue(facility["respiratory_match"])
        self.assertEqual(first.json()["radius_m"], 15000)
        self.assertIn("around:15000", overpass_query)
        self.assertIn('["amenity"~"^(hospital|clinic|doctors)$"]', overpass_query)
        self.assertIn('["healthcare"~"^(hospital|clinic)$"]', overpass_query)
        self.assertIn("out center;", overpass_query)
        self.assertIn("openstreetmap.org/node/123", facility["osm_url"])
        consult._OVERPASS_CACHE.clear()

    def test_overpass_specialty_matching_uses_requested_osm_tag_fields(self) -> None:
        for field, value in (
            ("name", "Pulmonary Centre"),
            ("healthcare:speciality", "respiratory medicine"),
            ("description", "Chest and lung care"),
            ("department", "TB and thoracic medicine"),
        ):
            with self.subTest(field=field):
                facility = consult._normalize_overpass_element({
                    "type": "node",
                    "id": 456,
                    "lat": 12.97,
                    "lon": 77.59,
                    "tags": {"amenity": "hospital", field: value},
                })
                self.assertIsNotNone(facility)
                assert facility is not None
                self.assertTrue(facility["respiratory_match"])
                self.assertEqual(
                    facility["healthcare_speciality"],
                    value if field == "healthcare:speciality" else "Not available",
                )
                self.assertEqual(
                    facility["department"],
                    value if field == "department" else "Not available",
                )

    def test_nearby_search_radius_is_limited_to_10_to_15_km(self) -> None:
        for radius_m in (9999, 15001):
            response = self.client.post(
                "/api/consult/nearby",
                json={"lat": 12.97, "lon": 77.59, "radius_m": radius_m},
            )
            self.assertEqual(response.status_code, 422)

    def test_legacy_report_helper_preserves_routing_and_consult_actions(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "report.png"
            Image.new("RGB", (224, 224), (80, 80, 80)).save(path)
            result, education, guidance, actions = predict_disease(
                str(path), "Bengaluru"
            )

        self.assertIn(result["label"], set(CLASSES))
        self.assertIn("Emergency warning signs", education)
        self.assertIn("uncalibrated", guidance)
        self.assertIn("/consult?focus=respiratory", actions)
        self.assertNotIn('target="_blank"', actions)
        self.assertIn("tel:112", actions)

    def test_pdf_exports_and_verification_status_are_account_scoped(self) -> None:
        cookie, csrf, _ = self._register("verification")
        self._select_session(cookie)
        scan = self._create_scan(csrf, "verification.png")

        report = self.client.get(f"/api/scans/{scan['id']}/report.pdf")
        packet = self.client.get(
            f"/api/scans/{scan['id']}/verification-packet.pdf"
        )
        self.assertEqual(report.status_code, 200)
        self.assertEqual(packet.status_code, 200)
        self.assertTrue(report.content.startswith(b"%PDF-1.4"))
        self.assertIn(b"/Im1 Do", packet.content)
        self.assertIn(b"/DCTDecode", packet.content)
        self.assertTrue(packet.content.endswith(b"%%EOF\n"))
        xref_offset = int(packet.content.rsplit(b"startxref\n", 1)[1].splitlines()[0])
        self.assertTrue(packet.content[xref_offset:].startswith(b"xref\n"))
        self.assertIn("attachment;", report.headers["content-disposition"])

        created = self.client.post(
            f"/api/scans/{scan['id']}/verification-requests",
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()["status"], "pending")
        request_id = created.json()["id"]
        duplicate = self.client.post(
            f"/api/scans/{scan['id']}/verification-requests",
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(duplicate.json()["id"], request_id)
        listed = self.client.get(
            f"/api/scans/{scan['id']}/verification-requests"
        )
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()[0]["id"], request_id)
        self.assertEqual(listed.json()[0]["status"], "pending")

        noted = self.client.post(
            f"/api/verification-requests/{request_id}/notes",
            headers={"X-CSRF-Token": csrf},
            json={"external_report": "Clinician reviewed the image in person."},
        )
        self.assertEqual(noted.status_code, 200, noted.text)
        self.assertEqual(noted.json()["status"], "in_review")
        updated_scan = self.client.get("/api/scans").json()[0]
        self.assertEqual(updated_scan["verification_status"], "in_review")

        with patch.dict(
            "os.environ",
            {"VERIFICATION_REVIEW_TOKEN": "test-review-token-with-at-least-32-chars"},
        ):
            denied_review = self.client.patch(
                f"/api/verification-requests/{request_id}/review",
                json={
                    "status": "verified_confirmed",
                    "reviewer_note": "Reviewed by clinician.",
                },
            )
            self.assertEqual(denied_review.status_code, 403)
            reviewed = self.client.patch(
                f"/api/verification-requests/{request_id}/review",
                headers={
                    "Authorization": "Bearer test-review-token-with-at-least-32-chars"
                },
                json={
                    "status": "verified_confirmed",
                    "reviewer_note": "Reviewed by clinician; confirmation recorded.",
                },
            )
        self.assertEqual(reviewed.status_code, 200, reviewed.text)
        self.assertEqual(reviewed.json()["status"], "verified_confirmed")
        updated_scan = self.client.get("/api/scans").json()[0]
        self.assertEqual(updated_scan["verification_status"], "verified_confirmed")
        reviewed_packet = self.client.get(
            f"/api/scans/{scan['id']}/verification-packet.pdf"
        )
        self.assertIn(b"configured reviewer", reviewed_packet.content)
        blocked_note = self.client.post(
            f"/api/verification-requests/{request_id}/notes",
            headers={"X-CSRF-Token": csrf},
            json={"external_report": "Attempt to overwrite review status."},
        )
        self.assertEqual(blocked_note.status_code, 409)

        other_cookie, _, _ = self._register("verification-other")
        self._select_session(other_cookie)
        self.assertEqual(
            self.client.get(f"/api/scans/{scan['id']}/report.pdf").status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                f"/api/scans/{scan['id']}/verification-requests"
            ).status_code,
            404,
        )

    def test_password_hash_and_csrf_protection(self) -> None:
        csrf = self.client.get("/api/auth/csrf").json()["csrf_token"]
        email = f"{self.email_prefix}-auth@example.test"
        registration = {
            "name": "Auth Test",
            "email": email,
            "password": "test-password-for-phase-two",
        }

        rejected = self.client.post("/api/auth/register", json=registration)
        self.assertEqual(rejected.status_code, 403)
        self.assertIsNone(self.database["users"].find_one({"email": email}))

        response = self.client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json=registration,
        )
        self.assertEqual(response.status_code, 201, response.text)
        set_cookie = response.headers["set-cookie"].lower()
        self.assertIn("httponly", set_cookie)
        self.assertIn("secure", set_cookie)
        self.assertIn("samesite=lax", set_cookie)
        user_id = response.json()["user"]["id"]
        self.user_ids.add(user_id)
        record = self.database["users"].find_one({"email": email})
        self.assertIsNotNone(record)
        self.assertNotEqual(
            record["password_hash"], "test-password-for-phase-two"
        )
        self.assertTrue(
            bcrypt.checkpw(
                b"test-password-for-phase-two",
                record["password_hash"].encode("ascii"),
            )
        )
        self.assertNotIn("password_hash", response.json()["user"])

        self.client.cookies.clear()
        csrf = self.client.get("/api/auth/csrf").json()["csrf_token"]
        login = self.client.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": csrf},
            json={"email": email, "password": "test-password-for-phase-two"},
        )
        self.assertEqual(login.status_code, 200, login.text)
        self.assertEqual(self.client.get("/api/auth/me").json()["email"], email)
        logout = self.client.post(
            "/api/auth/logout",
            headers={"X-CSRF-Token": login.json()["csrf_token"]},
        )
        self.assertEqual(logout.status_code, 204)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

    def test_users_cannot_read_or_delete_each_others_scans(self) -> None:
        cookie_a, csrf_a, user_a = self._register("a")
        scan_a = self._create_scan(csrf_a, "owner-a.png")

        logout_a = self.client.post(
            "/api/auth/logout", headers={"X-CSRF-Token": csrf_a}
        )
        self.assertEqual(logout_a.status_code, 204)
        cookie_b, csrf_b, user_b = self._register("b")
        scan_b = self._create_scan(csrf_b, "owner-b.png")
        record_b = self.database["scans"].find_one(
            {"_id": ObjectId(scan_b["id"])}
        )
        self.assertTrue(Path(record_b["image_storage_path"]).is_file())
        self.assertEqual(
            Path(record_b["image_storage_path"]).stat().st_mode & 0o777, 0o600
        )
        self.assertEqual(SCAN_STORAGE_DIR.stat().st_mode & 0o777, 0o700)

        self._select_session(cookie_a)
        denied_read = self.client.get(f"/api/scans/{scan_b['id']}")
        denied_image = self.client.get(f"/api/scans/{scan_b['id']}/image")
        denied_delete = self.client.delete(
            f"/api/scans/{scan_b['id']}",
            headers={"X-CSRF-Token": csrf_a},
        )
        self.assertEqual(denied_read.status_code, 404)
        self.assertEqual(denied_image.status_code, 404)
        self.assertEqual(denied_delete.status_code, 404)
        self.assertEqual(
            [scan["id"] for scan in self.client.get("/api/scans").json()],
            [scan_a["id"]],
        )
        self.assertEqual(
            self.database["scans"].count_documents(
                {"user_id": ObjectId(user_b["id"])}
            ),
            1,
        )

        self._select_session(cookie_b)
        self.assertEqual(
            self.client.get(f"/api/scans/{scan_b['id']}").status_code, 200
        )
        image_response = self.client.get(f"/api/scans/{scan_b['id']}/image")
        self.assertEqual(image_response.status_code, 200)
        self.assertEqual(image_response.content, png_fixture())

        deleted_scan = self.client.delete(
            f"/api/scans/{scan_b['id']}",
            headers={"X-CSRF-Token": csrf_b},
        )
        self.assertEqual(deleted_scan.status_code, 204)
        self.assertFalse(Path(record_b["image_storage_path"]).exists())
        self.assertIsNone(
            self.database["scans"].find_one({"_id": ObjectId(scan_b["id"])})
        )

        self._select_session(cookie_a)
        account_scan = self.database["scans"].find_one(
            {"_id": ObjectId(scan_a["id"])}
        )
        self.database["verification_requests"].insert_one(
            {
                "scan_id": ObjectId(scan_a["id"]),
                "user_id": ObjectId(user_a["id"]),
                "request_status": "submitted",
                "external_report": None,
                "created_at": account_scan["created_at"],
            }
        )
        deleted_account = self.client.delete(
            "/api/account",
            headers={"X-CSRF-Token": csrf_a},
        )
        self.assertEqual(deleted_account.status_code, 204)
        self.assertFalse(Path(account_scan["image_storage_path"]).exists())
        self.assertEqual(
            self.database["scans"].count_documents(
                {"user_id": ObjectId(user_a["id"])}
            ),
            0,
        )
        self.assertEqual(
            self.database["verification_requests"].count_documents(
                {"user_id": ObjectId(user_a["id"])}
            ),
            0,
        )
        self.assertIsNone(
            self.database["users"].find_one({"_id": ObjectId(user_a["id"])})
        )


if __name__ == "__main__":
    unittest.main()
