async def test_places_autocomplete_without_key_returns_empty(client):
    status = await client.get("/api/places/status")
    assert status.status_code == 200
    assert status.json()["enabled"] is False
    rows = await client.get("/api/places/autocomplete", params={"q": "Bryanston"})
    assert rows.status_code == 200
    assert rows.json()["predictions"] == []
