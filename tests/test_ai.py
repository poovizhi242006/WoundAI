import json
import os
import tempfile
from io import BytesIO

import cv2

from app import ai, create_app
from scripts.synthetic import synthetic_wound

FAKE = {
    "summary": "Granulating wound, improving.", "segmentation_check": {"outline_accurate": True, "comment": "ok"},
    "wound_bed": "Red granulation", "tissue_estimate_pct": {"granulation": 90, "slough": 10, "necrotic": 0, "epithelial": 0},
    "exudate": "low", "wound_edges": "attached", "periwound_skin": "intact", "infection_risk": "low",
    "infection_indicators": [], "healing_stage": "proliferative", "scaffold_response": "good",
    "recommendations": ["Continue scaffold"], "red_flags": [], "image_quality": {"usable": True, "issues": []},
}


def _setup(monkeypatch):
    sent = []

    def fake_chat(messages, **kw):
        sent.append(messages)
        if isinstance(messages[-1]["content"], list):  # image analysis
            return "```json\n" + json.dumps(FAKE) + "\n```", "test/model"
        return "Healing is on track.", "test/model"

    monkeypatch.setattr(ai, "_chat", fake_chat)
    tmp = tempfile.mkdtemp()
    app = create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                     CSRF_DISABLED=True, OPENROUTER_API_KEY="test-key")
    c = app.test_client()
    c.post("/register", data=dict(name="Dr T", email="t@x.io", password="password1", role="doctor"))
    pid = int(c.post("/patients", data=dict(mrn="SECRET-MRN", name="Secret Name")).headers["Location"].rsplit("/", 1)[-1])
    wid = int(c.post(f"/patients/{pid}", data=dict(label="Heel")).headers["Location"].rsplit("/", 1)[-1])
    img, _ = synthetic_wound(5.0, 60, seed=1)
    buf = cv2.imencode(".jpg", img)[1].tobytes()
    c.post(f"/wounds/{wid}/scans/new", data=dict(image=(BytesIO(buf), "w.jpg"), px_per_cm="60"),
           content_type="multipart/form-data")
    return c, wid, sent


def test_scan_ai_analysis_and_assistant(monkeypatch):
    c, wid, sent = _setup(monkeypatch)
    r = c.post("/scans/1/ai")
    assert r.status_code == 200 and r.get_json()["model"] == "test/model"
    page = c.get("/scans/1").get_data(as_text=True)
    assert "Granulating wound, improving." in page and "Continue scaffold" in page
    assert "Granulating wound" in c.get(f"/wounds/{wid}/report").get_data(as_text=True)

    r = c.post(f"/wounds/{wid}/ask", json={"question": "Is it healing?", "history": []})
    assert r.get_json()["answer"] == "Healing is on track."

    # Identifiers never leave the app
    blob = json.dumps(sent, default=str)
    assert "Secret Name" not in blob and "SECRET-MRN" not in blob
    # The vision request includes two images
    parts = sent[0][-1]["content"]
    assert sum(1 for p in parts if p["type"] == "image_url") == 2


def test_ai_errors_are_reported(monkeypatch):
    c, wid, _ = _setup(monkeypatch)

    def boom(*a, **k):
        raise ai.AIError("OpenRouter error 401: bad key")

    monkeypatch.setattr(ai, "_chat", boom)
    r = c.post("/scans/1/ai")
    assert r.status_code == 502 and "401" in r.get_json()["error"]
    assert c.post(f"/wounds/{wid}/ask", json={"question": ""}).status_code == 400


# --------------------------------------------------------------------------- upstream timeouts (OpenRouter 504)
class _Resp:
    def __init__(self, status, payload):
        self.status_code, self._p, self.text = status, payload, json.dumps(payload)

    def json(self):
        return self._p


def _ok(text="fine"):
    return _Resp(200, {"model": "m", "choices": [{"message": {"content": text}}]})


def _timeout_app(fallbacks=("backup/model:free",)):
    tmp = tempfile.mkdtemp()
    return create_app(SQLALCHEMY_DATABASE_URI=f"sqlite:///{os.path.join(tmp, 't.db')}", UPLOAD_FOLDER=tmp,
                      OPENROUTER_API_KEY="k", OPENROUTER_MODEL="main/model:free",
                      OPENROUTER_FALLBACK_MODELS=list(fallbacks))


def test_504_is_retried_once_on_the_backup_model(monkeypatch):
    import requests
    sent = []
    replies = [_Resp(504, {"error": {"code": 504, "message": "The operation was aborted"}}), _ok("answer")]
    monkeypatch.setattr(requests, "post", lambda url, **kw: (sent.append(kw["json"]), replies.pop(0))[1])
    with _timeout_app().app_context():
        assert ai._chat([{"role": "user", "content": "hi"}])[0] == "answer"
    assert len(sent) == 2 and sent[1]["model"] == "backup/model:free" and "models" not in sent[1]


def test_repeated_timeouts_give_a_plain_message_not_the_raw_code(monkeypatch):
    import pytest, requests
    calls = []
    monkeypatch.setattr(requests, "post", lambda url, **kw: (calls.append(1),
                        _Resp(504, {"error": {"code": 504, "message": "The operation was aborted"}}))[1])
    with _timeout_app(()).app_context():
        with pytest.raises(ai.AIError) as e:
            ai._chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 2 and str(e.value) == ai.BUSY_MESSAGE and "504" not in str(e.value)

    def slow(url, **kw):
        raise requests.Timeout()
    monkeypatch.setattr(requests, "post", slow)
    with _timeout_app().app_context():
        with pytest.raises(ai.AIError) as e:
            ai._chat([{"role": "user", "content": "hi"}])
    assert str(e.value) == ai.BUSY_MESSAGE


def test_key_errors_are_not_retried(monkeypatch):
    import pytest, requests
    calls = []
    monkeypatch.setattr(requests, "post", lambda url, **kw: (calls.append(1), _Resp(401, {"error": {"code": 401, "message": "x"}}))[1])
    with _timeout_app().app_context():
        with pytest.raises(ai.AIError) as e:
            ai._chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 1 and "API key" in str(e.value)


def test_rate_limit_tries_the_backup_models_then_gives_a_plain_message(monkeypatch):
    import pytest, requests
    monkeypatch.setattr(ai, "RATE_LIMIT_PAUSE", 0)
    sent = []
    limited = _Resp(429, {"error": {"code": 429, "message": "Rate limit exceeded: free-models-per-min"}})
    replies = [limited, limited, _ok("from backup 2")]
    monkeypatch.setattr(requests, "post", lambda url, **kw: (sent.append(kw["json"]["model"]), replies.pop(0))[1])
    with _timeout_app(("backup/one:free", "backup/two:free")).app_context():
        assert ai._chat([{"role": "user", "content": "hi"}])[0] == "from backup 2"
    assert sent == ["main/model:free", "backup/one:free", "backup/two:free"]
    monkeypatch.setattr(requests, "post", lambda url, **kw: limited)
    with _timeout_app().app_context():
        with pytest.raises(ai.AIError) as e:
            ai._chat([{"role": "user", "content": "hi"}])
    assert "busy right now" in str(e.value) and "Run again" in str(e.value) and "429" not in str(e.value)


def test_a_model_that_timed_out_is_not_waited_on_again(monkeypatch):
    # Seen live: main model 504, both backups rate-limited, then the main model was tried again and hung ~2 min.
    import pytest, requests
    monkeypatch.setattr(ai, "RATE_LIMIT_PAUSE", 0)
    sent = []
    timeout = _Resp(504, {"error": {"code": 504, "message": "The operation was aborted"}})
    limited = _Resp(429, {"error": {"code": 429, "message": "Rate limit exceeded: free-models-per-min"}})
    replies = [timeout, limited, limited]
    monkeypatch.setattr(requests, "post", lambda url, **kw: (sent.append(kw["json"]["model"]), replies.pop(0))[1])
    with _timeout_app(("backup/one:free", "backup/two:free")).app_context():
        with pytest.raises(ai.AIError) as e:
            ai._chat([{"role": "user", "content": "hi"}])
    assert sent == ["main/model:free", "backup/one:free", "backup/two:free"]
    assert str(e.value) == ai.BUSY_MESSAGE
