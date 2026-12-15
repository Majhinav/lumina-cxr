from __future__ import annotations

import math
import textwrap
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps


PAGE_WIDTH = 595
PAGE_HEIGHT = 842


def _format_score(value: Any) -> str:
    if not isinstance(value, (int, float)):
        return "Not available"
    score = float(value)
    if not math.isfinite(score) or not 0 <= score <= 1:
        return "Not available"
    return f"{score:.1%} (uncalibrated)"


def _pdf_text(value: str) -> str:
    safe = value.replace("–", "-").replace("—", "-").encode(
        "ascii", "replace"
    ).decode("ascii")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _text_commands(lines: list[str], image_width: int, image_height: int) -> bytes:
    commands = ["BT /F1 18 Tf 40 794 Td (Lumina CXR) Tj ET"]
    y = 758
    for line in lines:
        commands.append(
            f"BT /F1 10 Tf 330 {y} Td ({_pdf_text(line)}) Tj ET"
        )
        y -= 14
    scale = min(270 / image_width, 440 / image_height)
    display_width = image_width * scale
    display_height = image_height * scale
    display_x = 40 + (270 - display_width) / 2
    display_y = 85 + (440 - display_height) / 2
    commands.extend(
        [
            "q",
            (
                f"{display_width:.2f} 0 0 {display_height:.2f} "
                f"{display_x:.2f} {display_y:.2f} cm"
            ),
            "/Im1 Do",
            "Q",
            "BT /F1 9 Tf 40 62 Td (Original uploaded image) Tj ET",
        ]
    )
    return ("\n".join(commands) + "\n").encode("ascii")


def _wrap_report_lines(scan: dict[str, Any], packet: bool) -> list[str]:
    findings = scan.get("findings", {})
    condition = findings.get("condition", {})
    scores = scan.get("scores", {})
    title = "Clinical Verification Packet" if packet else "X-ray Screening Report"
    prediction = scan.get("prediction", "Not available")
    score_summary = ", ".join(
        f"{label} {float(score):.1%}"
        for label, score in scores.items()
        if isinstance(score, (int, float))
        and math.isfinite(float(score))
        and 0 <= float(score) <= 1
    )
    content = [
        title,
        f"Date: {scan.get('created_at', 'Not available')}",
        f"Top predicted class: {prediction} ({_format_score(scores.get(prediction))})",
        f"Scores by class: {score_summary or 'Not available'}",
        f"Score tier: {condition.get('score_tier', 'Not available')}",
        f"Review status: {scan.get('verification_status', 'not requested')}",
        "Scores are uncalibrated screening indicators, not a diagnosis.",
        "Have the image reviewed by a qualified clinician.",
    ]
    external_report = scan.get("external_report")
    if external_report:
        source = scan.get("external_report_source", "user_submitted")
        content.extend(
            [
                "",
                f"External note ({source.replace('_', ' ')}; not independently verified):",
                str(external_report)[:240],
            ]
        )
    content.extend(
        [
            "",
            "Plain-language context:",
            condition.get("plain_language_meaning", "Not available"),
            f"Recommended action: {condition.get('action_title', 'Not available')}.",
            "",
            "Emergency warning signs:",
            findings.get("emergency_guidance", {}).get(
                "message", "Seek emergency care for severe symptoms."
            ),
            "Emergency number in India: 112",
            "",
            "This report is not a diagnosis or treatment plan.",
            "Clinical content status: NEEDS CLINICAL REVIEW.",
        ]
    )
    wrapped: list[str] = []
    for line in content:
        wrapped.extend(textwrap.wrap(line, width=36) or [""])
    return wrapped[:44]


def _jpeg_data(image_path: Path) -> tuple[bytes, int, int]:
    with Image.open(image_path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=95, optimize=True)
    return buffer.getvalue(), image.width, image.height


def create_scan_pdf(
    scan: dict[str, Any], image_path: Path, *, packet: bool = False
) -> bytes:
    jpeg, image_width, image_height = _jpeg_data(image_path)
    content = _text_commands(
        _wrap_report_lines(scan, packet), image_width, image_height
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 "
            + f"{PAGE_WIDTH} {PAGE_HEIGHT}".encode("ascii")
            + b"] /Resources << /Font << /F1 4 0 R >> "
            b"/XObject << /Im1 5 0 R >> >> /Contents 6 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        (
            b"<< /Type /XObject /Subtype /Image /Width "
            + str(image_width).encode("ascii")
            + b" /Height "
            + str(image_height).encode("ascii")
            + b" /ColorSpace /DeviceRGB /BitsPerComponent 8 "
            + b"/Filter /DCTDecode /Length "
            + str(len(jpeg)).encode("ascii")
            + b" >>\nstream\n"
            + jpeg
            + b"\nendstream"
        ),
        (
            b"<< /Length "
            + str(len(content)).encode("ascii")
            + b" >>\nstream\n"
            + content
            + b"endstream"
        ),
    ]

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode("ascii"))
        output.extend(body)
        output.extend(b"\nendobj\n")

    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(output)
