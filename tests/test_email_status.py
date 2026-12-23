from tests.helpers import register


async def test_provider_register_reports_when_verification_email_is_skipped(client):
    data = await register(client, "partner-mail@example.com", role="PROVIDER", first_name="Nia", last_name="Mokoena")
    assert data["user"]["email_verified"] is False
    assert data["email_status"] == "skipped"
    assert data.get("verify_url") in (None, "")

    resent = await client.post("/auth/resend-verification", json={"email": "partner-mail@example.com"})
    assert resent.status_code == 200, resent.text
    assert resent.json()["email_status"] == "skipped"
