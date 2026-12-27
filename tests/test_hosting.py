from fastapi.testclient import TestClient
from aurora_derma.api import app

def test_pages_and_staff():
    client = TestClient(app)
    assert client.get("/test-chat").status_code == 200
    for route in ("/chat", "/confirm", "/verify", "/reset"):
        headers = {"origin":"https://stone-crest.github.io", "access-control-request-method":"POST",
                   "access-control-request-headers":"content-type"}
        result = client.options(route,headers=headers)
        assert result.headers["access-control-allow-origin"] == headers["origin"]
        headers["origin"] = "https://unlisted.example"
        assert "access-control-allow-origin" not in client.options(route,headers=headers).headers
    assert client.get("/admin/appointments",headers={"origin":"https://stone-crest.github.io"}).status_code==403
