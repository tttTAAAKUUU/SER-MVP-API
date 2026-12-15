
import os
import uuid
import httpx

VERIFYNOW_API_KEY = os.getenv("VERIFYNOW_API_KEY")
VERIFYNOW_BASE_URL = os.getenv(
    "VERIFYNOW_BASE_URL",
    "https://www.verifynow.co.za/api/external"
)

VERIFYNOW_MODE = os.getenv("VERIFYNOW_MODE", "sandbox")


async def face_match(id_number: str, selfie_base64: str):

    if not VERIFYNOW_API_KEY:
        raise RuntimeError("VerifyNow API key is missing")

    payload = {
        "bundle": "facematch",
        "mode": VERIFYNOW_MODE,
        "id_number": id_number,
        "selfie_image_base64": selfie_base64,
    }

    headers = {
        "x-api-key": VERIFYNOW_API_KEY,
        "Content-Type": "application/json",
    }

    # Unique key per verification attempt.
    # Persist and reuse the same key if retrying
    # an identical production request.
    headers["Idempotency-Key"] = str(uuid.uuid4())

    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(
            f"{VERIFYNOW_BASE_URL}/facematch",
            json=payload,
            headers=headers,
        )

    if response.status_code == 429:
        raise RuntimeError("VerifyNow sandbox cooldown. Retry shortly.")

    response.raise_for_status()
    return response.json()