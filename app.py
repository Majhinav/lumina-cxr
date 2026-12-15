import os
from pathlib import Path

import uvicorn
from fastapi.responses import FileResponse, HTMLResponse
from starlette.staticfiles import StaticFiles

from api import api_app
from doctor_guidance import format_pneumonia_guidance, generate_pneumonia_guidance
from inference import predict_uploaded_file
from medical_content import format_condition_text


STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_PATH = STATIC_DIR / "index.html"
api_app.mount(
    "/app-assets",
    StaticFiles(directory=STATIC_DIR),
    name="app-assets",
)


@api_app.get("/", response_class=HTMLResponse)
def dashboard() -> FileResponse:
    return FileResponse(INDEX_PATH, media_type="text/html")


def predict_disease(
    file_path: str | None, user_city: str | None
) -> tuple[dict[str, object], str, str, str]:
    result = predict_uploaded_file(file_path)
    guidance = generate_pneumonia_guidance(
        result["label"],
        result["scores_per_class"],
        user_city=user_city,
    )
    consult_label = (
        "Consult Nearby Chest Hospital"
        if guidance["urgent"]
        else "Consult nearby specialist"
    )
    report_actions = f"""<p>
      <a href="/consult?focus=respiratory" role="button"
         style="display:inline-block;padding:.65rem 1rem;border-radius:.35rem;background:#1d4ed8;color:#fff;text-decoration:none">
        {consult_label}
      </a>
    </p>
    <p><strong>Severe symptoms?</strong>
      <a href="tel:112">Call 112 in India</a> or your local emergency number.
    </p>"""
    return (
        result,
        format_condition_text(
            result["label"], result["scores_per_class"][result["label"]]
        ),
        format_pneumonia_guidance(guidance),
        report_actions,
    )


def configured_port() -> int:
    raw_port = os.getenv("PORT", "8080")
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise RuntimeError("PORT must be an integer between 1 and 65535.") from exc
    if not 1 <= port <= 65535:
        raise RuntimeError("PORT must be an integer between 1 and 65535.")
    return port


app = api_app


if __name__ == "__main__":
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=configured_port(),
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
