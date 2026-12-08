"""Checkpoint 12 tests: the HTTP API, end to end, offline (scripted fake LLM, temp storage)."""

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

import api
from auth import Auth
from history import History
from llm import ToolCall, Turn

CSV = b"region,amount\nnorth,10\nsouth,20\n"


class Scripted:
    def __init__(self, turns):
        self.turns = list(turns)

    def send(self, message, allow_tools=True):
        return self.turns.pop(0)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "store", History(tmp_path / "h.db", tmp_path / "data", shared_datasets=()))
    monkeypatch.setattr(api, "auth", Auth(tmp_path / "h.db"))
    return TestClient(api.app)


def signup(client, email="ann@example.com", password="correct horse"):
    r = client.post("/api/auth/register", json={"email": email, "password": password, "name": "Ann"})
    assert r.status_code == 200, r.text
    return r.json()


def upload(client, name="sales.csv", content=CSV):
    r = client.post("/api/datasets/upload", files=[("files", (name, content, "text/csv"))], data={"name": ""})
    assert r.status_code == 200, r.text
    return r.json()


# --- accounts ------------------------------------------------------------------

def guest_with_chat(client):
    assert client.post("/api/auth/guest").json()["guest"] is True
    ds = upload(client)
    chat = client.post("/api/chats", json={"dataset_id": ds["id"]}).json()
    return ds, chat


def test_signup_login_logout(client):
    assert client.get("/api/auth/me").status_code == 401                 # nothing without a session
    user = signup(client)
    assert client.get("/api/auth/me").json()["email"] == "ann@example.com"
    cookie = client.cookies.get(api.COOKIE)
    assert client.post("/api/auth/logout").status_code == 200
    client.cookies.set(api.COOKIE, cookie)                                # replay the old cookie:
    assert client.get("/api/auth/me").status_code == 401                 # revoked server-side
    client.cookies.clear()
    r = client.post("/api/auth/login", json={"email": "ANN@example.com ", "password": "correct horse"})
    assert r.status_code == 200 and r.json()["id"] == user["id"]


def test_auth_errors_reveal_nothing(client):
    signup(client)
    client.cookies.clear()
    wrong_pw = client.post("/api/auth/login", json={"email": "ann@example.com", "password": "nope-nope"})
    no_user = client.post("/api/auth/login", json={"email": "bob@example.com", "password": "nope-nope"})
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()                              # same message either way
    dup = client.post("/api/auth/register", json={"email": "ann@example.com", "password": "another one"})
    assert dup.status_code == 400
    short = client.post("/api/auth/register", json={"email": "c@example.com", "password": "short"})
    assert short.status_code == 400 and "8 characters" in short.json()["detail"]


def test_password_is_never_stored_in_clear(client, tmp_path):
    signup(client, password="my secret pass")
    assert b"my secret pass" not in (tmp_path / "h.db").read_bytes()


def test_login_is_throttled(client):
    signup(client)
    client.cookies.clear()
    for _ in range(8):
        client.post("/api/auth/login", json={"email": "ann@example.com", "password": "wrong-pass"})
    r = client.post("/api/auth/login", json={"email": "ann@example.com", "password": "correct horse"})
    assert r.status_code == 401 and "Too many" in r.json()["detail"]


# --- users never see each other's data ---------------------------------------------

def test_users_are_isolated(client):
    signup(client, "ann@example.com")
    ds = upload(client)
    chat = client.post("/api/chats", json={"dataset_id": ds["id"]}).json()
    client.cookies.clear()
    signup(client, "bob@example.com")
    assert client.get("/api/datasets").json() == []
    assert client.get("/api/chats").json()["items"] == []
    for method, url in [("get", f"/api/datasets/{ds['id']}"), ("get", f"/api/datasets/{ds['id']}/preview?table=sales"),
                        ("delete", f"/api/datasets/{ds['id']}"), ("get", f"/api/chats/{chat['id']}"),
                        ("delete", f"/api/chats/{chat['id']}")]:
        assert getattr(client, method)(url).status_code == 404, url   # 404, not 403: ids can't be probed
    assert client.post("/api/chats", json={"dataset_id": ds["id"]}).status_code == 404
    assert client.post(f"/api/chats/{chat['id']}/ask", json={"question": "sum?"}).status_code == 404


def test_upload_guards(client):
    signup(client)
    ds = upload(client, name="../../evil.csv")                        # path traversal attempt
    assert ds["label"] == "evil.csv"
    bad = client.post("/api/datasets/upload", files=[("files", ("x.exe", b"MZ", "application/octet-stream"))])
    assert bad.status_code == 400
    assert client.get(f"/api/datasets/{ds['id']}/preview?table=sqlite_master").status_code == 404


def test_dataset_detail_rename_delete(client):
    signup(client)
    ds = upload(client)
    detail = client.get(f"/api/datasets/{ds['id']}").json()
    assert detail["table_list"][0]["name"] == "sales" and detail["rows"] == 2 and detail["suggestions"]
    assert client.get(f"/api/datasets/{ds['id']}/preview?table=sales").json()["rows"] == [["north", 10], ["south", 20]]
    assert client.patch(f"/api/datasets/{ds['id']}", json={"name": "Q3 sales"}).json()["label"] == "Q3 sales"
    assert client.delete(f"/api/datasets/{ds['id']}").status_code == 200
    assert client.get("/api/datasets").json() == []


# --- chats: paged history ----------------------------------------------------------

def test_chat_history_is_paged(client):
    signup(client)
    ds = upload(client)
    ids = [client.post("/api/chats", json={"dataset_id": ds["id"]}).json()["id"] for _ in range(25)]
    first = client.get("/api/chats?limit=20").json()
    assert len(first["items"]) == 20 and first["has_more"]
    assert first["items"][0]["id"] == ids[-1]                          # newest first
    rest = client.get("/api/chats?limit=20&offset=20").json()
    assert len(rest["items"]) == 5 and not rest["has_more"]
    assert {c["id"] for c in first["items"] + rest["items"]} == set(ids)
    assert first["items"][0]["dataset_label"] == "sales.csv"


# --- asking: the loop, streamed --------------------------------------------------------

def events(text):
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_ask_streams_steps_and_persists(client, monkeypatch):
    turns = [Turn("", [ToolCall("1", "run_sql", {"sql": "SELECT nope FROM sales"})]),
             Turn("", [ToolCall("2", "run_sql", {"sql": "SELECT SUM(amount) AS total FROM sales"})]),
             Turn("Total sales are 30.")]
    monkeypatch.setattr(api, "_factory", lambda provider: (lambda prompt, tools: Scripted(turns)))
    signup(client)
    ds = upload(client)
    chat = client.post("/api/chats", json={"dataset_id": ds["id"]}).json()

    r = client.post(f"/api/chats/{chat['id']}/ask", json={"question": "What are total sales?"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    evs = events(r.text)
    assert [e for e, _ in evs] == ["retrieval", "step", "step", "step", "result"]
    assert evs[1][1]["ok"] is False and "nope" in evs[1][1]["message"]      # the error, live
    assert evs[2][1]["tables"] == ["sales"] and evs[2][1]["row_count"] == 1
    result = evs[-1][1]
    assert result["answer"] == "Total sales are 30." and result["self_corrected"] == 1
    assert result["result"]["rows"] == [[30]] and result["grounded"]

    saved = client.get(f"/api/chats/{chat['id']}").json()
    assert saved["chat"]["title"] == "What are total sales?"
    assert [m["role"] for m in saved["messages"]] == ["user", "assistant"]
    assert saved["messages"][1]["result"]["answer"] == "Total sales are 30."
    assert "SUM(amount)" in client.get(f"/api/chats/{chat['id']}/report").text


def test_off_topic_question_streams_a_decline(client, monkeypatch):
    turns = [Turn("", [ToolCall("1", "decline", {"reason": "off_topic"})])]
    monkeypatch.setattr(api, "_factory", lambda provider: (lambda prompt, tools: Scripted(turns)))
    signup(client)
    chat = client.post("/api/chats", json={"dataset_id": upload(client)["id"]}).json()
    result = events(client.post(f"/api/chats/{chat['id']}/ask", json={"question": "write a poem"}).text)[-1][1]
    assert result["stop_reason"] == "out_of_scope" and result["result"] is None


# --- guest mode ----------------------------------------------------------------

def test_guest_can_use_the_app_without_an_account(client):
    me = client.post("/api/auth/guest").json()
    assert me["guest"] and me["email"] == ""                          # no fake email shown to the UI
    assert client.post("/api/auth/guest").json()["id"] == me["id"]    # calling again keeps the session
    ds = upload(client)
    assert client.get(f"/api/datasets/{ds['id']}").status_code == 200
    guest_login = client.post("/api/auth/login", json={"email": f"guest-{me['id'][:12]}@guest.invalid", "password": "!"})
    assert guest_login.status_code == 401                             # a guest account can't be logged into


def test_signup_from_guest_mode_keeps_the_chats(client):
    ds, chat = guest_with_chat(client)
    guest_cookie = client.cookies.get(api.COOKIE)
    user = signup(client)
    assert user["guest"] is False
    assert [c["id"] for c in client.get("/api/chats").json()["items"]] == [chat["id"]]
    assert client.get(f"/api/datasets/{ds['id']}").status_code == 200
    client.cookies.clear()
    client.cookies.set(api.COOKIE, guest_cookie)                      # the old guest token is dead
    assert client.get("/api/auth/me").status_code == 401


def test_login_from_guest_mode_moves_the_chats(client):
    signup(client, email="bob@example.com")
    client.post("/api/datasets/demo")                                 # Bob already has a Demo entry
    client.post("/api/auth/logout")
    _, chat = guest_with_chat(client)
    client.post("/api/datasets/demo")                                 # ...and so does the guest
    demo_chat = client.post("/api/chats", json={"dataset_id": client.get("/api/datasets").json()[0]["id"]}).json()
    r = client.post("/api/auth/login", json={"email": "bob@example.com", "password": "correct horse"})
    assert r.status_code == 200 and r.json()["moved_chats"] == 2
    ids = {c["id"] for c in client.get("/api/chats").json()["items"]}
    assert ids == {chat["id"], demo_chat["id"]}
    kinds = [d["kind"] for d in client.get("/api/datasets").json()]
    assert kinds.count("demo") == 1                                   # demos merged, not duplicated


def test_leaving_guest_mode_deletes_its_data(client, tmp_path):
    ds, _ = guest_with_chat(client)
    folder = next((tmp_path / "data" / "datasets").iterdir())
    client.post("/api/auth/logout")
    assert not folder.exists()
    signup(client)
    assert client.get(f"/api/datasets/{ds['id']}").status_code == 404


def test_expired_guests_are_purged(client, tmp_path):
    guest_with_chat(client)
    with api.auth._conn() as conn:                                     # simulate an expired session
        conn.execute("UPDATE sessions SET expires_at = 0")
    client.cookies.clear()
    client.post("/api/auth/guest")                                    # next guest triggers housekeeping
    assert list((tmp_path / "data" / "datasets").iterdir()) == []


def test_guests_have_a_smaller_question_budget(client, monkeypatch):
    monkeypatch.setattr(api, "settings", replace(api.settings, guest_questions_per_hour=1))
    _, chat = guest_with_chat(client)
    monkeypatch.setattr(api, "_factory", lambda provider: (lambda prompt, tools: Scripted([Turn(text="hi")])))
    client.post(f"/api/chats/{chat['id']}/ask", json={"question": "total amount?"})
    r = client.post(f"/api/chats/{chat['id']}/ask", json={"question": "total amount?"})
    assert r.status_code == 429 and "free account" in r.json()["detail"]


def test_responses_identify_the_api(client):
    assert client.get("/api/health").headers["X-T2S-API"] == "1"
