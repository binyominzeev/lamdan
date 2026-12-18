import re
import json
from datetime import timedelta
from io import BytesIO

import pytest
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from PIL import Image
from pywebpush import WebPushException
from werkzeug.security import generate_password_hash

from app import (Analysis, Assignment, Group, Journal, Membership, Message, ShortExplanation, Source,
                 PushSubscription, User, Vocabulary, VocabularyEvent, create_app, db, digest,
                 encode_key, generate_short_explanations, now)


@pytest.fixture
def application(tmp_path):
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-secret-key-with-at-least-32-characters",
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
        "APP_BASE_URL": "http://localhost",
        "OPENAI_API_KEY": None,
        "VAPID_PUBLIC_KEY": "",
        "VAPID_PRIVATE_KEY": "",
    })
    with app.app_context():
        db.create_all()
        db.session.add(User(name="Tanár", username="tanar", role="teacher",
                            password_hash=generate_password_hash("teacher-password")))
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(application):
    return application.test_client()


def post(client, url, data=None, follow=False):
    with client.session_transaction() as session:
        token = session.setdefault("csrf", "test-csrf-token")
    return client.post(url, data={"csrf_token": token, **(data or {})}, follow_redirects=follow)


def login(client, username, password):
    return post(client, "/bejelentkezes", {"username": username, "password": password}, follow=True)


def test_complete_workflow_and_ownership(application, client):
    assert "TANÁRI FELÜLET" in login(client, "tanar", "teacher-password").get_data(as_text=True)
    response = post(client, "/tanar/tanulo", {"name": "Anna", "username": "anna"})
    assert response.status_code == 200
    token = re.search(r"/meghivo/([A-Za-z0-9_-]+)", response.get_data(as_text=True)).group(1)
    with application.app_context():
        student = User.query.filter_by(username="anna").one()
        student_id = student.id
        assert student.invite_hash == digest(token)
        assert token not in student.invite_hash
    post(client, "/tanar/csoport", {"name": "Kezdők"})
    with application.app_context():
        group_id = Group.query.one().id
    post(client, f"/tanar/csoport/{group_id}/tag", {"student_id": str(student_id)})
    post(client, "/tanar/forras", {"title": "Első forrás", "text": "בְּרֵאשִׁית־ברא׃"})
    with application.app_context():
        source_id = Source.query.one().id
    post(client, "/tanar/kiosztas", {"source_id": str(source_id), "target": f"group:{group_id}", "instructions": "Olvasd el!"})
    post(client, "/tanar/kiosztas", {"source_id": str(source_id), "target": f"group:{group_id}"})
    post(client, "/tanar/uzenet", {"student_id": str(student_id), "text": "Jó munkát!"})
    post(client, "/tanar/elemzes", {"word": "ברא", "translation": "teremtett",
                                    "dictionary": "ige", "grammar": "múlt idő"})
    with application.app_context():
        assignment_id = Assignment.query.one().id
        assert Message.query.count() == 2
        assert Membership.query.count() == 1
    post(client, "/kilepes")
    response = post(client, f"/meghivo/{token}", {"password": "student-password", "confirm": "student-password"}, follow=True)
    assert "Jó munkát!" in response.get_data(as_text=True)
    assert client.get(f"/meghivo/{token}").status_code == 404
    page = client.get(f"/feladat/{assignment_id}").get_data(as_text=True)
    assert 'dir="rtl"' in page and "בְּרֵאשִׁית" in page
    assert 'name="word" value="ברא"' in page
    assert post(client, f"/feladat/{assignment_id}/szo", {"word": "שלום"}).status_code == 400
    response = post(client, f"/feladat/{assignment_id}/szo", {"word": "ברא"}, follow=True)
    assert "teremtett" in response.get_data(as_text=True)
    with application.app_context():
        vocab_id = Vocabulary.query.one().id
    post(client, f"/szotar/{vocab_id}", {"level": "3"})
    post(client, f"/feladat/{assignment_id}/naplo", {
        "translation": "Kezdetben teremtett", "summary": "A teremtésről szól.",
        "questions": "Miért?", "self_rating": "4",
    })
    assert "Kezdetben teremtett" in client.get(f"/feladat/{assignment_id}").get_data(as_text=True)
    assert client.get("/tanar").status_code == 403
    post(client, "/kilepes")
    login(client, "tanar", "teacher-password")
    report = client.get(f"/tanar/tanulo/{student_id}").get_data(as_text=True)
    assert "Kezdetben teremtett" in report and "Miért?" in report and "Ismeri" in report
    group_report = client.get(f"/tanar/csoport/{group_id}").get_data(as_text=True)
    assert "Anna" in group_report and "1 napló" in group_report and "1 ismert szó" in group_report
    with application.app_context():
        assert Journal.query.one().self_rating == 4
        assert Vocabulary.query.one().level == 3
        assert [event.level for event in VocabularyEvent.query.order_by(VocabularyEvent.id).all()] == [0, 3]


def test_teacher_dashboard_shows_journal_completion(application, client):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        other_teacher = User(name="Másik tanár", username="masik", role="teacher",
                             password_hash=generate_password_hash("other-password"))
        db.session.add(other_teacher)
        db.session.flush()
        anna = User(name="Anna", username="anna", role="student", teacher_id=teacher.id,
                    password_hash=generate_password_hash("student-password"))
        bela = User(name="Béla", username="bela", role="student", teacher_id=teacher.id)
        no_assignment = User(name="Csilla", username="csilla", role="student", teacher_id=teacher.id)
        foreign = User(name="Idegen", username="idegen", role="student", teacher_id=other_teacher.id)
        first = Source(teacher_id=teacher.id, title="Első szöveg", text="שלום")
        second = Source(teacher_id=teacher.id, title="Második szöveg", text="עולם")
        foreign_source = Source(teacher_id=other_teacher.id, title="Idegen szöveg", text="שלום")
        db.session.add_all([anna, bela, no_assignment, foreign, first, second, foreign_source])
        db.session.flush()
        anna_first = Assignment(student_id=anna.id, source_id=first.id)
        anna_second = Assignment(student_id=anna.id, source_id=second.id)
        bela_first = Assignment(student_id=bela.id, source_id=first.id)
        foreign_assignment = Assignment(student_id=foreign.id, source_id=foreign_source.id)
        db.session.add_all([anna_first, anna_second, bela_first, foreign_assignment])
        db.session.flush()
        db.session.add_all([
            Journal(assignment_id=bela_first.id, translation="", summary="Béla gondolata",
                    questions="", self_rating=2),
            Journal(assignment_id=foreign_assignment.id, translation="Másik tanár titka",
                    summary="", questions="", self_rating=3),
        ])
        db.session.commit()
        assignment_id = anna_first.id

    login(client, "anna", "student-password")
    post(client, f"/feladat/{assignment_id}/naplo", {
        "translation": "Első változat", "summary": "Megértettem", "questions": "Miért?", "self_rating": "4",
    })
    post(client, f"/feladat/{assignment_id}/naplo", {
        "translation": "Új <fordítás>\nmásodik sor", "summary": "  ", "questions": "Miért?", "self_rating": "5",
    })
    post(client, "/kilepes")
    login(client, "tanar", "teacher-password")
    page = client.get("/tanar").get_data(as_text=True)
    anna_section, bela_section, csilla_section = page.split('<div class="student-overview">')[1:]
    assert "Anna" in anna_section and "Első szöveg" in anna_section and "Második szöveg" in anna_section
    anna_rows = re.findall(r'<div class="student-journal">(.*?)</div></div>', anna_section, re.DOTALL)
    first_row = next(row for row in anna_rows if "Első szöveg" in row)
    second_row = next(row for row in anna_rows if "Második szöveg" in row)
    assert 'aria-label="Fordítás: kitöltve"' in first_row and "Fordítás ✓" in first_row
    assert 'aria-label="Megértés: nincs kitöltve"' in first_row and "Megértés –" in first_row
    assert 'aria-label="Kérdések: kitöltve"' in first_row and "Kérdések ✓" in first_row
    assert second_row.count(': nincs kitöltve"') == 3 and "✓" not in second_row
    assert "Fordítás –" in bela_section and "Megértés ✓" in bela_section and "Kérdések –" in bela_section
    assert f'aria-describedby="journal-{assignment_id}-1"' in first_row
    assert f'role="tooltip" id="journal-{assignment_id}-1">Új &lt;fordítás&gt;\nmásodik sor</span>' in first_row
    assert f'role="tooltip" id="journal-{assignment_id}-2">Még nincs kitöltve.</span>' in first_row
    assert f'role="tooltip" id="journal-{assignment_id}-3">Miért?</span>' in first_row
    assert "Béla gondolata" in bela_section
    assert "Még nincs kiosztott feladat." in csilla_section
    assert "Másik tanár titka" not in page
    with application.app_context():
        anna_id = User.query.filter_by(username="anna").one().id
    report = client.get(f"/tanar/tanulo/{anna_id}").get_data(as_text=True)
    assert "Új &lt;fordítás&gt;" in report and "Miért?" in report and "5/5" in report
    post(client, "/kilepes")
    login(client, "masik", "other-password")
    other_page = client.get("/tanar").get_data(as_text=True)
    assert "Idegen szöveg" in other_page and "Fordítás ✓" in other_page
    assert "Anna" not in other_page and "Béla" not in other_page


def test_privacy_csrf_and_invite_expiry(application, client):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        other_teacher = User(name="Másik tanár", username="masik", role="teacher", password_hash=generate_password_hash("other-password"))
        db.session.add(other_teacher)
        db.session.flush()
        first = User(name="Első", username="elso", role="student", teacher_id=teacher.id,
                     password_hash=generate_password_hash("student-password"))
        second = User(name="Második", username="masodik", role="student", teacher_id=teacher.id,
                      password_hash=generate_password_hash("student-password"), invite_hash=digest("expired"),
                      invite_expires=now() - timedelta(seconds=1))
        source = Source(teacher_id=teacher.id, title="Titkos", text="שלום")
        group = Group(name="Titkos csoport", teacher_id=teacher.id)
        db.session.add_all([first, second, source, group])
        db.session.flush()
        assignment = Assignment(source_id=source.id, student_id=second.id)
        db.session.add(assignment)
        db.session.commit()
        first_id, second_id, assignment_id, group_id = first.id, second.id, assignment.id, group.id
    assert client.post("/bejelentkezes", data={"username": "elso"}).status_code == 400
    assert client.get("/meghivo/expired").status_code == 404
    login(client, "elso", "student-password")
    assert client.get(f"/feladat/{assignment_id}").status_code == 404
    assert post(client, f"/feladat/{assignment_id}/naplo", {"self_rating": "3"}).status_code == 404
    post(client, "/kilepes")
    login(client, "masik", "other-password")
    assert client.get(f"/tanar/tanulo/{first_id}").status_code == 404
    assert client.get(f"/tanar/csoport/{group_id}").status_code == 404
    assert post(client, "/tanar/uzenet", {"student_id": str(second_id), "text": "nem"}).status_code == 404


def test_ai_cache_review_and_unavailable(application, client, monkeypatch):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        student = User(name="Diák", username="diak", role="student", teacher_id=teacher.id,
                       password_hash=generate_password_hash("student-password"))
        source = Source(teacher_id=teacher.id, title="Szöveg", text="שלום עולם")
        db.session.add_all([student, source])
        db.session.flush()
        assignment = Assignment(source_id=source.id, student_id=student.id)
        db.session.add(assignment)
        db.session.commit()
        assignment_id = assignment.id
    login(client, "diak", "student-password")
    response = post(client, f"/feladat/{assignment_id}/szo", {"word": "שלום"}, follow=True)
    assert "nincs elemzés" in response.get_data(as_text=True)
    calls = []
    def fake_ai(word, key, model):
        calls.append(word)
        return {"translation": "béke", "dictionary": "főnév", "grammar": "hímnem"}
    monkeypatch.setattr("app.generate_analysis", fake_ai)
    application.config["OPENAI_API_KEY"] = "test-key"
    response = post(client, f"/feladat/{assignment_id}/szo", {"word": "שלום"}, follow=True)
    assert "ellenőrzésre vár" in response.get_data(as_text=True)
    post(client, f"/feladat/{assignment_id}/szo", {"word": "שלום"})
    assert calls == ["שלום"]
    with application.app_context():
        analysis_id = Analysis.query.one().id
        vocab_id = Vocabulary.query.one().id
    post(client, "/kilepes")
    login(client, "tanar", "teacher-password")
    post(client, f"/tanar/elemzes/{analysis_id}", {"translation": "béke, üdv", "dictionary": "főnév", "grammar": "hímnem"})
    post(client, "/kilepes")
    login(client, "diak", "student-password")
    page = client.get(f"/szotar/{vocab_id}").get_data(as_text=True)
    assert "béke, üdv" in page and "Tanár által ellenőrzött" in page


def test_ai_failure_is_visible_without_saving(application, client, monkeypatch):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        student = User(name="Diák", username="diak", role="student", teacher_id=teacher.id,
                       password_hash=generate_password_hash("student-password"))
        source = Source(teacher_id=teacher.id, title="Szöveg", text="שלום")
        db.session.add_all([student, source])
        db.session.flush()
        assignment = Assignment(source_id=source.id, student_id=student.id)
        db.session.add(assignment)
        db.session.commit()
        assignment_id = assignment.id
    login(client, "diak", "student-password")
    application.config["OPENAI_API_KEY"] = "test-key"

    def failing_ai(*args):
        raise requests.Timeout("timeout")

    monkeypatch.setattr("app.generate_analysis", failing_ai)
    response = post(client, f"/feladat/{assignment_id}/szo", {"word": "שלום"}, follow=True)
    assert "Az AI-elemzés nem sikerült" in response.get_data(as_text=True)
    with application.app_context():
        assert Analysis.query.count() == 0
        assert Vocabulary.query.count() == 0


def test_short_explanations_are_batched_cached_and_rendered(application, client, monkeypatch):
    calls = []

    def fake_short(words, key, model):
        calls.append(words)
        return {word: "jelentés" for word in words}

    monkeypatch.setattr("app.generate_short_explanations", fake_short)
    application.config["OPENAI_API_KEY"] = "test-key"
    login(client, "tanar", "teacher-password")
    response = post(client, "/tanar/forras", {"title": "Első", "text": "שלום עולם שלום"}, follow=True)
    assert "rövid magyarázatokat mentettük" in response.get_data(as_text=True)
    post(client, "/tanar/forras", {"title": "Második", "text": "שלום אור"})
    assert calls == [["עולם", "שלום"], ["אור"]]
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        source = Source.query.filter_by(title="Első").one()
        student = User(name="Diák", username="diak", role="student", teacher_id=teacher.id,
                       password_hash=generate_password_hash("student-password"))
        db.session.add(student)
        db.session.flush()
        assignment = Assignment(source_id=source.id, student_id=student.id)
        db.session.add(assignment)
        db.session.commit()
        source_id, assignment_id = source.id, assignment.id
        assert ShortExplanation.query.count() == 3
        assert Analysis.query.count() == 0
    page = client.get(f"/tanar/forras/{source_id}").get_data(as_text=True)
    assert 'role="tooltip" lang="hu">jelentés</span>' in page
    assert 'aria-label="Tovább a részletes elemzéshez">→</button>' in page
    assert 'title="Még nincs elemzés"' not in page
    post(client, "/kilepes")
    login(client, "diak", "student-password")
    page = client.get(f"/feladat/{assignment_id}").get_data(as_text=True)
    assert 'role="tooltip" lang="hu">jelentés</span>' in page
    assert 'aria-label="Tovább a részletes elemzéshez">→</button>' in page
    assert 'title="Még nincs elemzés"' not in page
    assert calls == [["עולם", "שלום"], ["אור"]]


def test_short_explanation_backfill_resumes_after_failure(application, client, monkeypatch):
    application.config["OPENAI_API_KEY"] = "test-key"
    words = [chr(0x05d0 + i // 22) + chr(0x05d0 + i % 22) for i in range(41)]
    calls = []

    def fake_short(batch, key, model):
        calls.append(batch)
        if len(calls) == 2:
            raise requests.Timeout()
        return {word: "jelentés" for word in batch}

    monkeypatch.setattr("app.generate_short_explanations", fake_short)
    login(client, "tanar", "teacher-password")
    response = post(client, "/tanar/forras", {"title": "Forrás", "text": " ".join(words)}, follow=True)
    assert "nem készült el minden rövid magyarázat" in response.get_data(as_text=True)
    with application.app_context():
        assert Source.query.count() == 1
        assert ShortExplanation.query.count() == 40
    result = application.test_cli_runner().invoke(args=["backfill-short-explanations"])
    assert result.exit_code == 0
    assert "Elkészült rövid fordítások: 1." in result.output
    assert calls[1] == calls[2]
    with application.app_context():
        assert ShortExplanation.query.count() == 41


def test_backfill_replaces_only_non_single_word_translations(application, client, monkeypatch):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        db.session.add_all([
            Source(teacher_id=teacher.id, title="Szöveg", text="שלום עולם אור"),
            ShortExplanation(word="שלום", explanation="béke vagy üdvözlés"),
            ShortExplanation(word="עולם", explanation="világ"),
        ])
        db.session.commit()
        source_id = Source.query.one().id
    login(client, "tanar", "teacher-password")
    page = client.get(f"/tanar/forras/{source_id}").get_data(as_text=True)
    assert "béke vagy üdvözlés" not in page
    assert "Rövid fordítás még nem érhető el." in page
    assert 'role="tooltip" lang="hu">világ</span>' in page
    application.config["OPENAI_API_KEY"] = "test-key"
    calls = []

    def fake_short(words, key, model):
        calls.append(words)
        return {word: "béke" for word in words}

    monkeypatch.setattr("app.generate_short_explanations", fake_short)
    runner = application.test_cli_runner()
    assert runner.invoke(args=["backfill-short-explanations"]).exit_code == 0
    assert calls == [["אור", "שלום"]]
    with application.app_context():
        assert db.session.get(ShortExplanation, "שלום").explanation == "béke"
        assert db.session.get(ShortExplanation, "עולם").explanation == "világ"
    assert runner.invoke(args=["backfill-short-explanations"]).exit_code == 0
    assert len(calls) == 1


def test_backfill_does_not_overwrite_concurrent_translation(application, monkeypatch):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        db.session.add_all([
            Source(teacher_id=teacher.id, title="Szöveg", text="שלום"),
            ShortExplanation(word="שלום", explanation="béke vagy üdvözlés"),
        ])
        db.session.commit()
    application.config["OPENAI_API_KEY"] = "test-key"

    def fake_short(words, key, model):
        db.session.get(ShortExplanation, "שלום").explanation = "üdv"
        db.session.commit()
        return {"שלום": "béke"}

    monkeypatch.setattr("app.generate_short_explanations", fake_short)
    assert application.test_cli_runner().invoke(args=["backfill-short-explanations"]).exit_code == 0
    with application.app_context():
        assert db.session.get(ShortExplanation, "שלום").explanation == "üdv"


@pytest.mark.parametrize("translation", ["béke vagy üdv", "béke, üdv", "שלום", ""])
def test_short_explanation_rejects_non_single_word_ai_response(monkeypatch, translation):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": json.dumps({"explanations": [
                {"word": "שלום", "explanation": translation},
            ]})}}]}

    monkeypatch.setattr("app.requests.post", lambda *args, **kwargs: Response())
    assert generate_short_explanations(["שלום"], "key", "model") == {}


def test_short_explanation_rejects_incomplete_or_duplicate_ai_response(monkeypatch):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": json.dumps({"explanations": [
                {"word": "שלום", "explanation": "béke"},
                {"word": "שלום", "explanation": "üdv"},
            ]})}}]}

    monkeypatch.setattr("app.requests.post", lambda *args, **kwargs: Response())
    assert generate_short_explanations(["שלום", "עולם"], "key", "model") == {}


@pytest.mark.parametrize("payload", [
    {"translations": [{"id": 0, "translation": "„be\u0301ke”"}, {"id": 1, "translation": "világ."}]},
    {"translations": {"0": "béke", "1": "világ"}},
    {"explanations": [{"word": "שלום", "explanation": "béke"}, {"word": "עולם", "explanation": "világ"}]},
    {"שלום": "béke", "עולם": "világ"},
])
def test_short_explanation_accepts_identifiable_response_shapes(monkeypatch, payload):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": json.dumps(payload)}}]}

    def fake_post(url, **kwargs):
        assert json.loads(kwargs["json"]["messages"][1]["content"]) == [
            {"id": 0, "word": "שלום"}, {"id": 1, "word": "עולם"},
        ]
        return Response()

    monkeypatch.setattr("app.requests.post", fake_post)
    assert generate_short_explanations(["שלום", "עולם"], "key", "model") == {
        "שלום": "béke", "עולם": "világ",
    }


def test_short_explanation_retries_only_invalid_entries_and_keeps_progress(application, monkeypatch):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        db.session.add(Source(teacher_id=teacher.id, title="Szöveg", text="שלום עולם אור"))
        db.session.commit()
    application.config["OPENAI_API_KEY"] = "test-key"
    calls = []
    allow_last = False

    def fake_short(words, key, model):
        calls.append(words)
        return {word: "béke" for word in words if word != "שלום" or allow_last}

    monkeypatch.setattr("app.generate_short_explanations", fake_short)
    runner = application.test_cli_runner()
    result = runner.invoke(args=["backfill-short-explanations"])
    assert result.exit_code != 0
    assert "Elkészült: 2, hiányzik: 1." in result.output
    assert calls == [["אור", "עולם", "שלום"], ["שלום"], ["שלום"]]
    with application.app_context():
        assert ShortExplanation.query.count() == 2
    allow_last = True
    result = runner.invoke(args=["backfill-short-explanations"])
    assert result.exit_code == 0
    assert calls[-1] == ["שלום"]
    with application.app_context():
        assert ShortExplanation.query.count() == 3


def test_backfill_recovers_from_missing_response_fields(application, monkeypatch):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        db.session.add(Source(teacher_id=teacher.id, title="Szöveg", text="שלום עולם אור"))
        db.session.commit()
    application.config["OPENAI_API_KEY"] = "test-key"
    calls = []

    class Response:
        def __init__(self, content):
            self.content = content

        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": json.dumps(self.content)}}]}

    def fake_post(url, **kwargs):
        words = json.loads(kwargs["json"]["messages"][1]["content"])
        calls.append([item["word"] for item in words])
        items = [{"id": item["id"], "translation": "béke"} for item in words]
        if len(calls) == 1:
            items[1].pop("translation")
        return Response({"translations": items})

    monkeypatch.setattr("app.requests.post", fake_post)
    result = application.test_cli_runner().invoke(args=["backfill-short-explanations"])
    assert result.exit_code == 0
    assert calls == [["אור", "עולם", "שלום"], ["עולם"]]
    with application.app_context():
        assert ShortExplanation.query.count() == 3


def test_backfill_continues_after_unresolved_word_in_earlier_batch(application, monkeypatch):
    words = [chr(0x05d0 + i // 22) + chr(0x05d0 + i % 22) for i in range(41)]
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        db.session.add(Source(teacher_id=teacher.id, title="Szöveg", text=" ".join(words)))
        db.session.commit()
    application.config["OPENAI_API_KEY"] = "test-key"

    def fake_short(batch, key, model):
        return {word: "jelentés" for word in batch if word != words[0]}

    monkeypatch.setattr("app.generate_short_explanations", fake_short)
    result = application.test_cli_runner().invoke(args=["backfill-short-explanations"])
    assert result.exit_code != 0
    assert "Elkészült: 40, hiányzik: 1." in result.output
    with application.app_context():
        assert ShortExplanation.query.count() == 40
        assert db.session.get(ShortExplanation, words[-1]) is not None


def test_backfill_limits_retries_for_invalid_answers(application, monkeypatch):
    words = [chr(0x05d0 + i // 22) + chr(0x05d0 + i % 22) for i in range(40)]
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        db.session.add(Source(teacher_id=teacher.id, title="Szöveg", text=" ".join(words)))
        db.session.commit()
    application.config["OPENAI_API_KEY"] = "test-key"
    calls = []

    def fake_short(batch, key, model):
        calls.append(batch)
        return {}

    monkeypatch.setattr("app.generate_short_explanations", fake_short)
    result = application.test_cli_runner().invoke(args=["backfill-short-explanations"])
    assert result.exit_code != 0
    assert "Elkészült: 0, hiányzik: 40." in result.output
    assert len(calls) == 12


def test_backfill_reports_http_status(application, monkeypatch):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        db.session.add(Source(teacher_id=teacher.id, title="Szöveg", text="שלום"))
        db.session.commit()
    application.config["OPENAI_API_KEY"] = "test-key"

    def fake_short(words, key, model):
        response = requests.Response()
        response.status_code = 429
        raise requests.HTTPError(response=response)

    monkeypatch.setattr("app.generate_short_explanations", fake_short)
    result = application.test_cli_runner().invoke(args=["backfill-short-explanations"])
    assert result.exit_code != 0
    assert "HTTP 429" in result.output


def test_short_explanation_reports_repeated_malformed_response(application, monkeypatch):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        db.session.add(Source(teacher_id=teacher.id, title="Szöveg", text="שלום עולם"))
        db.session.commit()
    application.config["OPENAI_API_KEY"] = "test-key"
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            calls.append(1)
            return {"choices": [{"message": {"content": '{"unexpected": []}'}}]}

    monkeypatch.setattr("app.requests.post", lambda *args, **kwargs: Response())
    result = application.test_cli_runner().invoke(args=["backfill-short-explanations"])
    assert result.exit_code != 0
    assert "Elkészült: 0, hiányzik: 2." in result.output
    assert "hiányzik a fordítások listája" in result.output
    assert len(calls) == 2


def test_new_invite_revokes_existing_sessions(application, client):
    login(client, "tanar", "teacher-password")
    response = post(client, "/tanar/tanulo", {"name": "Anna", "username": "anna"})
    token = re.search(r"/meghivo/([A-Za-z0-9_-]+)", response.get_data(as_text=True)).group(1)
    student_client = application.test_client()
    post(student_client, f"/meghivo/{token}", {"password": "student-password", "confirm": "student-password"})
    other_session = application.test_client()
    login(other_session, "anna", "student-password")
    with application.app_context():
        student_id = User.query.filter_by(username="anna").one().id
    response = post(client, f"/tanar/tanulo/{student_id}/meghivo")
    token = re.search(r"/meghivo/([A-Za-z0-9_-]+)", response.get_data(as_text=True)).group(1)
    post(student_client, f"/meghivo/{token}", {"password": "new-student-password", "confirm": "new-student-password"})
    assert other_session.get("/tanulo").status_code == 302
    assert login(other_session, "anna", "student-password").status_code == 200
    with other_session.session_transaction() as state:
        assert "user_id" not in state


def test_short_passwords_and_empty_password_rejection(application, client):
    runner = application.test_cli_runner()
    result = runner.invoke(args=["create-teacher", "--username", "uj", "--name", "Új tanár", "--password", "abc"])
    assert result.exit_code == 0
    result = runner.invoke(args=["create-teacher", "--username", "ures", "--name", "Üres", "--password", " "])
    assert result.exit_code != 0
    assert "nem üres" in result.output

    login(client, "uj", "abc")
    response = post(client, "/tanar/tanulo", {"name": "Diák", "username": "diak"})
    token = re.search(r"/meghivo/([A-Za-z0-9_-]+)", response.get_data(as_text=True)).group(1)
    post(client, "/kilepes")
    response = post(client, f"/meghivo/{token}", {"password": " ", "confirm": " "})
    assert "nem üres" in response.get_data(as_text=True)
    response = post(client, f"/meghivo/{token}", {"password": "a", "confirm": "a"}, follow=True)
    assert "A fiókod elkészült" in response.get_data(as_text=True)
    post(client, "/kilepes")
    assert "A TE TANULÓTERED" in login(client, "diak", "a").get_data(as_text=True)


def test_browser_and_home_screen_icons(client):
    page = client.get("/bejelentkezes").get_data(as_text=True)
    assert 'rel="icon" type="image/svg+xml" href="/static/favicon.svg"' in page
    assert 'rel="apple-touch-icon" sizes="180x180" href="/static/apple-touch-icon.png"' in page
    assert 'rel="manifest" href="/static/manifest.webmanifest"' in page

    manifest_response = client.get("/static/manifest.webmanifest")
    assert manifest_response.status_code == 200
    manifest = manifest_response.get_json()
    assert manifest["start_url"] == "/"
    assert manifest["display"] == "standalone"
    for icon in manifest["icons"]:
        response = client.get(icon["src"])
        assert response.status_code == 200 and response.mimetype == "image/png"
        size = int(icon["sizes"].split("x")[0])
        assert Image.open(BytesIO(response.data)).size == (size, size)
    apple_icon = client.get("/static/apple-touch-icon.png")
    assert apple_icon.status_code == 200
    assert Image.open(BytesIO(apple_icon.data)).size == (180, 180)
    assert client.get("/static/favicon.svg").status_code == 200


def test_notification_badge_is_transparent_and_monochrome(client):
    worker = client.get("/service-worker.js").get_data(as_text=True)
    assert 'badge: "/static/notification-badge.png?v=2"' in worker
    response = client.get("/static/notification-badge.png")
    assert response.status_code == 200 and response.mimetype == "image/png"
    badge = Image.open(BytesIO(response.data)).convert("RGBA")
    assert badge.size == (192, 192)
    assert badge.getpixel((0, 0))[3] == 0
    left, top, right, bottom = badge.getchannel("A").getbbox()
    assert bottom - top >= badge.height * 0.7
    assert left > 0 and top > 0 and right < badge.width and bottom < badge.height
    assert all(badge.getchannel(channel).getextrema() == (255, 255) for channel in "RGB")


def test_assignment_push_for_new_group_members_only(application, client, monkeypatch):
    application.config["VAPID_PRIVATE_KEY"] = "test-key"
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        students = [User(name=name, username=name, role="student", teacher_id=teacher.id)
                    for name in ("existing", "new", "unsubscribed", "outside")]
        source = Source(teacher_id=teacher.id, title="Feladat", text="שלום")
        group = Group(name="Csoport", teacher_id=teacher.id)
        db.session.add_all([*students, source, group])
        db.session.flush()
        db.session.add_all([Membership(group_id=group.id, student_id=student.id) for student in students[:3]])
        db.session.add(Assignment(source_id=source.id, student_id=students[0].id))
        for student, suffix in ((students[0], "existing"), (students[1], "new"),
                                (students[1], "expired"), (students[3], "outside")):
            db.session.add(PushSubscription(student_id=student.id, endpoint=f"https://fcm.googleapis.com/{suffix}",
                                            p256dh="test", auth="test"))
        db.session.commit()
        source_id, group_id = source.id, group.id
        new_id = students[1].id
    calls = []

    def fake_push(**kwargs):
        calls.append(kwargs)
        if kwargs["subscription_info"]["endpoint"].endswith("/expired"):
            response = requests.Response()
            response.status_code = 410
            raise WebPushException("expired", response=response)

    monkeypatch.setattr("app.webpush", fake_push)
    login(client, "tanar", "teacher-password")
    data = {"source_id": str(source_id), "target": f"group:{group_id}"}
    response = post(client, "/tanar/kiosztas", data, follow=True).get_data(as_text=True)
    assert "2 tanuló kapta meg a feladatot" in response
    assert "1 tanulónak nincs bekapcsolt push értesítése" in response
    assert "1 eszközre nem sikerült push értesítést küldeni" in response
    assert {call["subscription_info"]["endpoint"] for call in calls} == {
        "https://fcm.googleapis.com/new", "https://fcm.googleapis.com/expired"}
    assert all(call["data"] == "{}" for call in calls)
    with application.app_context():
        assert Assignment.query.count() == 3
        assert Message.query.count() == 2
        assert Message.query.filter_by(student_id=new_id).one().text == "Új feladatot kaptál: Feladat"
        assert PushSubscription.query.count() == 3
    response = post(client, "/tanar/kiosztas", data, follow=True).get_data(as_text=True)
    assert "0 tanuló kapta meg a feladatot" in response
    assert len(calls) == 2


def test_new_group_member_receives_existing_group_assignments(application, client):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        existing_students = [
            User(name=name, username=name, role="student", teacher_id=teacher.id)
            for name in ("elso", "masodik")
        ]
        new_student = User(name="uj", username="uj", role="student", teacher_id=teacher.id)
        preassigned_student = User(name="mar_kapta", username="mar_kapta", role="student", teacher_id=teacher.id)
        group_source = Source(teacher_id=teacher.id, title="Csoportfeladat", text="שלום")
        individual_source = Source(teacher_id=teacher.id, title="Egyéni feladat", text="עולם")
        group = Group(name="Csoport", teacher_id=teacher.id)
        db.session.add_all([
            *existing_students, new_student, preassigned_student, group_source, individual_source, group
        ])
        db.session.flush()
        db.session.add_all([
            Membership(group_id=group.id, student_id=student.id) for student in existing_students
        ])
        db.session.add_all([
            Assignment(source_id=group_source.id, student_id=student.id, instructions="Olvassátok el!")
            for student in existing_students
        ])
        db.session.add(Assignment(
            source_id=individual_source.id, student_id=existing_students[0].id, instructions="Csak neki"
        ))
        db.session.add(Assignment(source_id=group_source.id, student_id=preassigned_student.id))
        group_id, new_student_id, preassigned_student_id = group.id, new_student.id, preassigned_student.id
        db.session.commit()

    login(client, "tanar", "teacher-password")
    response = post(
        client, f"/tanar/csoport/{group_id}/tag", {"student_id": str(new_student_id)}, follow=True
    )
    assert "1 korábbi feladatot is megkapott" in response.get_data(as_text=True)
    with application.app_context():
        assignment = Assignment.query.filter_by(student_id=new_student_id).one()
        assert assignment.source.title == "Csoportfeladat"
        assert assignment.instructions == "Olvassátok el!"
        assert Message.query.filter_by(student_id=new_student_id).one().text == "Új feladatot kaptál: Csoportfeladat"

    post(client, f"/tanar/csoport/{group_id}/tag", {"student_id": str(new_student_id)})
    with application.app_context():
        assert Assignment.query.filter_by(student_id=new_student_id).count() == 1
        assert Message.query.filter_by(student_id=new_student_id).count() == 1

    post(client, f"/tanar/csoport/{group_id}/tag", {"student_id": str(preassigned_student_id)})
    with application.app_context():
        assert Assignment.query.filter_by(student_id=preassigned_student_id).count() == 1
        assert Message.query.filter_by(student_id=preassigned_student_id).count() == 0


def test_assignment_without_push_configuration_is_saved(application, client):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        student = User(name="Diák", username="diak", role="student", teacher_id=teacher.id)
        source = Source(teacher_id=teacher.id, title="Feladat", text="שלום")
        db.session.add_all([student, source])
        db.session.commit()
        student_id, source_id = student.id, source.id
    login(client, "tanar", "teacher-password")
    response = post(client, "/tanar/kiosztas", {
        "source_id": str(source_id), "target": f"student:{student_id}"}, follow=True)
    assert "push értesítések nincsenek beállítva" in response.get_data(as_text=True)
    with application.app_context():
        assert Assignment.query.count() == 1
        assert Message.query.count() == 1


def test_push_subscription_message_and_logout(application, client, monkeypatch):
    private = ec.generate_private_key(ec.SECP256R1())
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    application.config["VAPID_PRIVATE_KEY"] = encode_key(private.private_numbers().private_value.to_bytes(32, "big"))
    application.config["VAPID_PUBLIC_KEY"] = encode_key(public)
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        student = User(name="Diák", username="diak", role="student", teacher_id=teacher.id,
                       password_hash=generate_password_hash("a"))
        other = User(name="Másik", username="masik-diak", role="student", teacher_id=teacher.id,
                     password_hash=generate_password_hash("a"))
        db.session.add_all([student, other])
        db.session.commit()
        student_id = student.id
    student_client = application.test_client()
    login(student_client, "diak", "a")
    subscription = {
        "endpoint": "https://fcm.googleapis.com/fcm/send/test",
        "keys": {"p256dh": encode_key(public), "auth": encode_key(b"a" * 16)},
    }
    bad = {**subscription, "endpoint": "https://127.0.0.1/admin"}
    assert post(student_client, "/tanulo/push", {"subscription": json.dumps(bad)}).status_code == 400
    assert post(student_client, "/tanulo/push", {"subscription": json.dumps(subscription)}).status_code == 204
    assert post(student_client, "/tanulo/push/allapot", {"endpoint": subscription["endpoint"]}).get_json() == {"enabled": True}
    other_client = application.test_client()
    login(other_client, "masik-diak", "a")
    assert post(other_client, "/tanulo/push/allapot", {"endpoint": subscription["endpoint"]}).get_json() == {"enabled": False}
    post(other_client, "/tanulo/push/kikapcsolas", {"endpoint": subscription["endpoint"]})
    calls = []
    monkeypatch.setattr("app.webpush", lambda **kwargs: calls.append(kwargs))
    login(client, "tanar", "teacher-password")
    response = post(client, "/tanar/uzenet", {"student_id": str(student_id), "text": "Bizalmas üzenet"}, follow=True)
    assert "átadtuk a push szolgáltatásnak" in response.get_data(as_text=True)
    assert len(calls) == 1 and calls[0]["subscription_info"]["endpoint"] == subscription["endpoint"]
    assert calls[0]["data"] == "{}" and "Bizalmas üzenet" not in json.dumps(calls[0])
    with application.app_context():
        assert Message.query.one().text == "Bizalmas üzenet"
        assert PushSubscription.query.count() == 1
    post(student_client, "/kilepes")
    with application.app_context():
        assert PushSubscription.query.count() == 0


def test_real_webpush_encryption_without_external_network(application, client, monkeypatch):
    private = ec.generate_private_key(ec.SECP256R1())
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    application.config["VAPID_PRIVATE_KEY"] = encode_key(private.private_numbers().private_value.to_bytes(32, "big"))
    application.config["VAPID_PUBLIC_KEY"] = encode_key(public)
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        student = User(name="Diák", username="diak", role="student", teacher_id=teacher.id)
        db.session.add(student)
        db.session.flush()
        db.session.add(PushSubscription(student_id=student.id, endpoint="https://fcm.googleapis.com/test",
                                        p256dh=encode_key(public), auth=encode_key(b"a" * 16)))
        db.session.commit()
        student_id = student.id
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        response = requests.Response()
        response.status_code = 201
        response._content = b""
        return response

    monkeypatch.setattr("pywebpush.requests.post", fake_post)
    login(client, "tanar", "teacher-password")
    response = post(client, "/tanar/uzenet", {"student_id": str(student_id), "text": "Személyes üzenet"}, follow=True)
    assert "átadtuk a push szolgáltatásnak" in response.get_data(as_text=True)
    assert len(calls) == 1
    payload = calls[0][1]
    assert payload["headers"]["Content-Encoding"] == "aes128gcm"
    assert payload["headers"]["Authorization"].startswith("vapid ")
    assert payload["data"] != b"{}" and "Személyes üzenet".encode() not in payload["data"]


@pytest.mark.parametrize("expired", [False, True])
def test_push_failure_keeps_message(application, client, monkeypatch, expired):
    application.config["VAPID_PRIVATE_KEY"] = "test-key"
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        student = User(name="Diák", username="diak", role="student", teacher_id=teacher.id)
        db.session.add(student)
        db.session.flush()
        db.session.add(PushSubscription(student_id=student.id, endpoint="https://fcm.googleapis.com/test",
                                        p256dh="test", auth="test"))
        db.session.commit()
        student_id = student.id

    def failing_push(**kwargs):
        if expired:
            response = requests.Response()
            response.status_code = 410
            raise WebPushException("expired", response=response)
        raise requests.Timeout("timeout")

    monkeypatch.setattr("app.webpush", failing_push)
    login(client, "tanar", "teacher-password")
    response = post(client, "/tanar/uzenet", {"student_id": str(student_id), "text": "Mentett üzenet"}, follow=True)
    assert "nem sikerült push értesítést küldeni" in response.get_data(as_text=True)
    with application.app_context():
        assert Message.query.one().text == "Mentett üzenet"
        assert PushSubscription.query.count() == (0 if expired else 1)


def test_word_states_in_reader(application, client):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        student = User(name="Diák", username="diak", role="student", teacher_id=teacher.id,
                       password_hash=generate_password_hash("a"))
        other = User(name="Másik", username="masik-diak", role="student", teacher_id=teacher.id)
        source = Source(teacher_id=teacher.id, title="Szöveg", text="שלום עולם ברא")
        db.session.add_all([student, other, source])
        mine = Analysis(word="שלום", translation="béke", dictionary="d", grammar="g")
        shared = Analysis(word="עולם", translation="világ", dictionary="d", grammar="g")
        db.session.add_all([mine, shared])
        db.session.flush()
        db.session.add(Vocabulary(student_id=student.id, analysis_id=mine.id))
        db.session.add(Vocabulary(student_id=other.id, analysis_id=shared.id))
        assignment = Assignment(source_id=source.id, student_id=student.id)
        db.session.add(assignment)
        db.session.commit()
        assignment_id = assignment.id
    login(client, "diak", "a")
    page = client.get(f"/feladat/{assignment_id}").get_data(as_text=True)
    assert re.search(r'word-mine"[^>]*>שלום<', page)
    assert re.search(r'word-shared"[^>]*>עולם<', page)
    assert re.search(r'word-new"[^>]*>ברא<', page)


def test_teacher_sees_word_counts(application, client):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        students = [User(name=f"Diák{i}", username=f"d{i}", role="student", teacher_id=teacher.id) for i in range(2)]
        foreign = User(name="Idegen", username="idegen", role="student", teacher_id=None)
        entry = Analysis(word="שלום", translation="béke", dictionary="d", grammar="g")
        db.session.add_all(students + [foreign, entry])
        db.session.flush()
        for user in students + [foreign]:
            db.session.add(Vocabulary(student_id=user.id, analysis_id=entry.id))
        db.session.commit()
    login(client, "tanar", "teacher-password")
    page = client.get("/tanar/elemzesek").get_data(as_text=True)
    assert "2 tanuló szótárában" in page and "Idegen" not in page


def test_teacher_can_click_source_words(application, client):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        source = Source(teacher_id=teacher.id, title="Szöveg", text="שלום עולם")
        second = User(name="Másik tanár", username="masik-tanar", role="teacher")
        db.session.add(second)
        db.session.flush()
        foreign = Source(teacher_id=second.id, title="Idegen", text="שלום")
        db.session.add_all([source, foreign, Analysis(word="שלום", translation="béke", dictionary="d", grammar="g", reviewed=True)])
        db.session.commit()
        source_id, foreign_id = source.id, foreign.id
    login(client, "tanar", "teacher-password")
    page = client.get(f"/tanar/forras/{source_id}").get_data(as_text=True)
    assert re.search(r'word-mine"[^>]*>שלום<', page) and re.search(r'word-new"[^>]*>עולם<', page)
    assert client.get(f"/tanar/forras/{foreign_id}").status_code == 404
    response = post(client, f"/tanar/forras/{source_id}/szo", {"word": "שלום"})
    assert response.status_code == 302 and "#elemzes-" in response.headers["Location"]


def test_teacher_sees_sent_messages(application, client):
    login(client, "tanar", "teacher-password")
    post(client, "/tanar/tanulo", {"name": "Anna", "username": "anna"})
    with application.app_context():
        student_id = User.query.filter_by(username="anna").one().id
    post(client, "/tanar/uzenet", {"student_id": student_id, "text": "Jó munkát!"})
    assert "Jó munkát!" in client.get("/tanar").get_data(as_text=True)
    assert "Jó munkát!" in client.get(f"/tanar/tanulo/{student_id}").get_data(as_text=True)


def test_word_page_back_link_returns_to_text(application, client):
    with application.app_context():
        teacher = User.query.filter_by(username="tanar").one()
        student = User(name="Diák", username="diak", role="student", teacher_id=teacher.id,
                       password_hash=generate_password_hash("a"))
        source = Source(teacher_id=teacher.id, title="Szöveg", text="שלום")
        entry = Analysis(word="שלום", translation="béke", dictionary="d", grammar="g")
        db.session.add_all([student, source, entry])
        db.session.flush()
        assignment = Assignment(source_id=source.id, student_id=student.id)
        db.session.add(assignment)
        db.session.commit()
        assignment_id = assignment.id
    login(client, "diak", "a")
    response = post(client, f"/feladat/{assignment_id}/szo", {"word": "שלום"})
    assert response.headers["Location"].endswith(f"feladat={assignment_id}")
    page = client.get(response.headers["Location"]).get_data(as_text=True)
    assert f'href="/feladat/{assignment_id}"' in page and "Vissza a szöveghez" in page
    assert "Vissza a tanulótérbe" in client.get(response.headers["Location"].split("?")[0]).get_data(as_text=True)
