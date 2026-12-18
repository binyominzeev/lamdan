import base64
import binascii
import hashlib
import io
import json
import os
import re
import secrets
import unicodedata
from collections import deque
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from urllib.parse import urlparse

import click
import qrcode
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from dotenv import dotenv_values, set_key
from flask import Flask, abort, flash, redirect, render_template, request, send_from_directory, session, url_for
from flask_sqlalchemy import SQLAlchemy
from pywebpush import WebPushException, webpush
from sqlalchemy import UniqueConstraint, event
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()
DOTENV_PATH = Path(__file__).resolve().parent / ".env"
HEBREW_WORD = r"[\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7\u05d0-\u05ea\u05f0-\u05f2]+"


@event.listens_for(Engine, "connect")
def enable_sqlite_foreign_keys(connection, _):
    if connection.__class__.__module__.startswith("sqlite3"):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255))
    role = db.Column(db.String(10), nullable=False)
    teacher_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    invite_hash = db.Column(db.String(64), unique=True)
    invite_expires = db.Column(db.DateTime)
    auth_version = db.Column(db.Integer, nullable=False, default=0)


class Group(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    teacher_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)


class Membership(db.Model):
    group_id = db.Column(db.Integer, db.ForeignKey("group.id"), primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)


class Source(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    teacher_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    text = db.Column(db.Text, nullable=False)


class Assignment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    source_id = db.Column(db.Integer, db.ForeignKey("source.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    instructions = db.Column(db.Text, nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    source = db.relationship(Source)
    student = db.relationship(User)
    __table_args__ = (UniqueConstraint("source_id", "student_id"),)


class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    teacher_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    text = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=now)


class PushSubscription(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    endpoint = db.Column(db.String(2048), unique=True, nullable=False)
    p256dh = db.Column(db.String(128), nullable=False)
    auth = db.Column(db.String(128), nullable=False)


class Analysis(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    word = db.Column(db.String(200), unique=True, nullable=False)
    translation = db.Column(db.Text, nullable=False)
    dictionary = db.Column(db.Text, nullable=False)
    grammar = db.Column(db.Text, nullable=False)
    reviewed = db.Column(db.Boolean, nullable=False, default=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=now)


class ShortExplanation(db.Model):
    word = db.Column(db.String(200), primary_key=True)
    explanation = db.Column(db.String(500), nullable=False)


class Vocabulary(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    analysis_id = db.Column(db.Integer, db.ForeignKey("analysis.id"), nullable=False)
    level = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(db.DateTime, nullable=False, default=now)
    analysis = db.relationship(Analysis)
    __table_args__ = (UniqueConstraint("student_id", "analysis_id"),)


class VocabularyEvent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    vocabulary_id = db.Column(db.Integer, db.ForeignKey("vocabulary.id"), nullable=False)
    level = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    vocabulary = db.relationship(Vocabulary)


class Journal(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    assignment_id = db.Column(db.Integer, db.ForeignKey("assignment.id"), unique=True, nullable=False)
    translation = db.Column(db.Text, nullable=False, default="")
    summary = db.Column(db.Text, nullable=False, default="")
    questions = db.Column(db.Text, nullable=False, default="")
    self_rating = db.Column(db.Integer, nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=now)


class LoginAttempt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    address = db.Column(db.String(100), nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=now)


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def encode_key(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def decode_key(value, length):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("Érvénytelen kulcs.")
    try:
        decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Érvénytelen kulcs.") from exc
    if len(decoded) != length or encode_key(decoded) != value:
        raise ValueError("Érvénytelen kulcsméret.")
    return decoded


def allowed_push_endpoint(endpoint):
    if not isinstance(endpoint, str) or len(endpoint) > 2048:
        return False
    try:
        url = urlparse(endpoint)
        hostname = url.hostname or ""
        return (url.scheme == "https" and url.username is None and url.password is None
                and url.port in (None, 443) and not url.fragment
                and (hostname in ("fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com")
                     or hostname.endswith(".push.apple.com")))
    except ValueError:
        return False


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    config = {**dotenv_values(DOTENV_PATH), **os.environ}
    app.config.from_mapping(
        SECRET_KEY=config.get("SECRET_KEY"),
        SQLALCHEMY_DATABASE_URI=config.get("DATABASE_URL", "sqlite:///lamdan.db"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=config.get("SESSION_COOKIE_SECURE") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        MAX_CONTENT_LENGTH=256 * 1024,
        APP_BASE_URL=config.get("APP_BASE_URL", "http://127.0.0.1:5000").rstrip("/"),
        OPENAI_API_KEY=config.get("OPENAI_API_KEY"),
        OPENAI_MODEL=config.get("OPENAI_MODEL", "gpt-4o-mini"),
        VAPID_PUBLIC_KEY=config.get("VAPID_PUBLIC_KEY") or "",
        VAPID_PRIVATE_KEY=config.get("VAPID_PRIVATE_KEY") or "",
        VAPID_SUBJECT=config.get("VAPID_SUBJECT") or "",
    )
    if test_config:
        app.config.update(test_config)
    if not app.config["SECRET_KEY"] or len(app.config["SECRET_KEY"]) < 32:
        raise RuntimeError("Állíts be legalább 32 karakteres SECRET_KEY értéket a .env fájlban vagy környezeti változóként.")
    base = urlparse(app.config["APP_BASE_URL"])
    if base.scheme not in ("http", "https") or not base.netloc or base.path not in ("", "/") or base.query or base.fragment:
        raise RuntimeError("Az APP_BASE_URL teljes, útvonal nélküli http(s) eredet legyen.")
    public_key = app.config["VAPID_PUBLIC_KEY"]
    private_key = app.config["VAPID_PRIVATE_KEY"]
    if public_key or private_key:
        try:
            private_value = int.from_bytes(decode_key(private_key, 32), "big")
            private = ec.derive_private_key(private_value, ec.SECP256R1())
            expected_public = private.public_key().public_bytes(
                serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
            if decode_key(public_key, 65) != expected_public:
                raise ValueError("A kulcsok nem tartoznak össze.")
        except ValueError as exc:
            raise RuntimeError("A VAPID-kulcspár hiányzik vagy érvénytelen.") from exc
    subject = app.config["VAPID_SUBJECT"] or (app.config["APP_BASE_URL"] if base.scheme == "https" else "mailto:admin@localhost")
    parsed_subject = urlparse(subject)
    if not ((parsed_subject.scheme == "https" and parsed_subject.netloc) or
            (parsed_subject.scheme == "mailto" and parsed_subject.path)):
        raise RuntimeError("A VAPID_SUBJECT értéke https:// cím vagy mailto: cím legyen.")
    app.config["VAPID_SUBJECT"] = subject
    os.makedirs(app.instance_path, exist_ok=True)
    db.init_app(app)

    @app.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self'; form-action 'self'; frame-ancestors 'none'"
        return response

    @app.before_request
    def protect_forms():
        if request.method == "POST":
            token = session.get("csrf")
            if not token or not secrets.compare_digest(token, request.form.get("csrf_token", "")):
                abort(400, "Érvénytelen űrlap. Frissítsd az oldalt.")
        if "user_id" in session:
            user = db.session.get(User, session["user_id"])
            if not user or session.get("auth_version") != user.auth_version:
                session.clear()

    @app.context_processor
    def globals_for_templates():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return {"csrf_token": session["csrf"], "current_user": db.session.get(User, session.get("user_id")) if session.get("user_id") else None}

    def require_role(role):
        def decorator(fn):
            @wraps(fn)
            def wrapped(*args, **kwargs):
                user = db.session.get(User, session.get("user_id")) if session.get("user_id") else None
                if not user:
                    return redirect(url_for("login"))
                if user.role != role:
                    abort(403)
                return fn(user, *args, **kwargs)
            return wrapped
        return decorator

    def required(name, max_length):
        value = request.form.get(name, "").strip()
        if not value or len(value) > max_length:
            abort(400, f"Hiányzó vagy túl hosszú mező: {name}")
        return value

    def optional(name, max_length):
        value = request.form.get(name, "").strip()
        if len(value) > max_length:
            abort(400, f"Túl hosszú mező: {name}")
        return value

    def owned_student(teacher, student_id):
        student = db.session.get(User, student_id)
        if not student or student.role != "student" or student.teacher_id != teacher.id:
            abort(404)
        return student

    def get_assignment(student, assignment_id):
        assignment = db.session.get(Assignment, assignment_id)
        if not assignment or assignment.student_id != student.id:
            abort(404)
        return assignment

    def issue_invite(student):
        token = secrets.token_urlsafe(32)
        student.invite_hash = digest(token)
        student.invite_expires = now() + timedelta(days=7)
        db.session.commit()
        invite_url = app.config["APP_BASE_URL"] + url_for("invite", token=token)
        image = qrcode.make(invite_url)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return render_template("invite_created.html", student=student, token=token, invite_url=invite_url,
                               qr=base64.b64encode(buffer.getvalue()).decode("ascii"))

    def send_push_notifications(student_ids):
        subscriptions = PushSubscription.query.filter(PushSubscription.student_id.in_(student_ids)).all()
        subscribed = {subscription.student_id for subscription in subscriptions}
        failures = 0
        for subscription in subscriptions:
            try:
                webpush(
                    subscription_info={"endpoint": subscription.endpoint,
                                       "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth}},
                    data="{}",
                    vapid_private_key=app.config["VAPID_PRIVATE_KEY"],
                    vapid_claims={"sub": app.config["VAPID_SUBJECT"]},
                    timeout=5, ttl=86400,
                )
            except (WebPushException, requests.RequestException, ValueError) as exc:
                status = exc.response.status_code if isinstance(exc, WebPushException) and exc.response is not None else None
                if status in (404, 410):
                    db.session.delete(subscription)
                failures += 1
                app.logger.warning("Push értesítés sikertelen, HTTP státusz: %s", status or "nincs")
        db.session.commit()
        return subscribed, failures

    @app.cli.command("init-db")
    def init_db():
        db.create_all()
        click.echo("Az adatbázis elkészült.")

    @app.cli.command("backfill-short-explanations")
    def backfill_short_explanations():
        if not app.config["OPENAI_API_KEY"]:
            raise click.ClickException("Az OPENAI_API_KEY nincs beállítva.")
        words = set()
        for source in Source.query.yield_per(100):
            words.update(source_words(source.text))
        try:
            count = save_short_explanations(words, app.config["OPENAI_API_KEY"], app.config["OPENAI_MODEL"])
        except ShortExplanationIncomplete as exc:
            app.logger.warning("Rövid fordítások feldolgozása hiányos: %s", exc.reason)
            raise click.ClickException(
                f"Elkészült: {exc.saved}, hiányzik: {exc.remaining}. {exc.reason} "
                "A parancs újraindítható; az elkészült fordítások megmaradnak."
            ) from exc
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "ismeretlen"
            app.logger.warning("Rövid fordítások AI-kérése sikertelen: HTTP %s", status)
            raise click.ClickException(
                f"Az AI-szolgáltatás elutasította a kérést (HTTP {status}). "
                "A már elkészült fordítások megmaradnak."
            ) from exc
        except requests.RequestException as exc:
            app.logger.warning("Rövid magyarázatok készítése sikertelen: %s", type(exc).__name__)
            raise click.ClickException(
                "Az AI-szolgáltatás nem érhető el. "
                "A már elkészült fordítások megmaradnak; a parancs újraindítható."
            ) from exc
        click.echo(f"Elkészült rövid fordítások: {count}.")

    @app.cli.command("create-teacher")
    @click.option("--username", prompt="Felhasználónév")
    @click.option("--name", prompt="Név")
    @click.password_option(prompt="Jelszó", confirmation_prompt=True)
    def create_teacher(username, name, password):
        username, name = username.strip().lower(), name.strip()
        if not username or len(username) > 80 or not name or len(name) > 100 or not password.strip() or len(password) > 1024:
            raise click.ClickException("Érvényes név, felhasználónév és nem üres, legfeljebb 1024 karakteres jelszó szükséges.")
        if User.query.filter_by(username=username).first():
            raise click.ClickException("A felhasználónév már foglalt.")
        db.session.add(User(username=username, name=name, role="teacher", password_hash=generate_password_hash(password)))
        db.session.commit()
        click.echo("A tanári fiók elkészült.")

    @app.cli.command("generate-vapid-keys")
    def generate_vapid_keys():
        if not DOTENV_PATH.is_file():
            raise click.ClickException("Először hozd létre a .env fájlt.")
        saved = dotenv_values(DOTENV_PATH)
        if (app.config["VAPID_PUBLIC_KEY"] or app.config["VAPID_PRIVATE_KEY"] or
                saved.get("VAPID_PUBLIC_KEY") or saved.get("VAPID_PRIVATE_KEY")):
            raise click.ClickException("Már van VAPID-kulcs beállítva; a meglévő kulcsokat nem írjuk felül.")
        private = ec.generate_private_key(ec.SECP256R1())
        private_bytes = private.private_numbers().private_value.to_bytes(32, "big")
        public_bytes = private.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        set_key(str(DOTENV_PATH), "VAPID_PRIVATE_KEY", encode_key(private_bytes))
        set_key(str(DOTENV_PATH), "VAPID_PUBLIC_KEY", encode_key(public_bytes))
        click.echo("A VAPID-kulcspárt elmentettük a .env fájlba. Indítsd újra az alkalmazást.")

    @app.get("/service-worker.js")
    def service_worker():
        return send_from_directory(app.static_folder, "service-worker.js", mimetype="application/javascript")

    @app.route("/")
    def index():
        user = db.session.get(User, session.get("user_id")) if session.get("user_id") else None
        return redirect(url_for("teacher_dashboard" if user and user.role == "teacher" else "student_dashboard" if user else "login"))

    @app.route("/bejelentkezes", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            address = request.remote_addr or "unknown"
            cutoff = now() - timedelta(minutes=15)
            LoginAttempt.query.filter(LoginAttempt.created_at < cutoff).delete()
            attempts = LoginAttempt.query.filter_by(address=address).count()
            if attempts >= 10:
                db.session.commit()
                abort(429, "Túl sok belépési kísérlet. Próbáld újra később.")
            username = request.form.get("username", "").strip().lower()
            password = request.form.get("password", "")
            user = User.query.filter_by(username=username).first()
            if user and user.password_hash and len(password) <= 1024 and check_password_hash(user.password_hash, password):
                LoginAttempt.query.filter_by(address=address).delete()
                db.session.commit()
                session.clear()
                session["user_id"] = user.id
                session["auth_version"] = user.auth_version
                session.permanent = True
                return redirect(url_for("index"))
            db.session.add(LoginAttempt(address=address))
            db.session.commit()
            flash("Hibás felhasználónév vagy jelszó.", "error")
        return render_template("login.html")

    @app.post("/kilepes")
    def logout():
        subscription_id = session.get("push_subscription_id")
        if subscription_id and session.get("user_id"):
            subscription = db.session.get(PushSubscription, subscription_id)
            if subscription and subscription.student_id == session["user_id"]:
                db.session.delete(subscription)
                db.session.commit()
        session.clear()
        return redirect(url_for("login"))

    @app.route("/meghivo", methods=["GET", "POST"])
    def invite_code():
        if request.method == "POST":
            return redirect(url_for("invite", token=required("code", 128)))
        return render_template("invite_code.html")

    @app.route("/meghivo/<token>", methods=["GET", "POST"])
    def invite(token):
        if len(token) > 128:
            abort(404)
        student = User.query.filter_by(invite_hash=digest(token), role="student").first()
        if not student or not student.invite_expires or student.invite_expires < now():
            abort(404, "A meghívó érvénytelen vagy lejárt.")
        if request.method == "POST":
            password = request.form.get("password", "")
            if not password.strip() or len(password) > 1024 or password != request.form.get("confirm"):
                flash("Adj meg egy nem üres, legfeljebb 1024 karakteres jelszót, és ismételd meg pontosan.", "error")
            else:
                updated = User.query.filter_by(id=student.id, invite_hash=digest(token)).filter(
                    User.invite_expires >= now()).update({
                        User.password_hash: generate_password_hash(password),
                        User.invite_hash: None,
                        User.invite_expires: None,
                        User.auth_version: User.auth_version + 1,
                    }, synchronize_session=False)
                if updated != 1:
                    db.session.rollback()
                    abort(404, "A meghívó érvénytelen vagy lejárt.")
                db.session.commit()
                db.session.refresh(student)
                session.clear()
                session["user_id"] = student.id
                session["auth_version"] = student.auth_version
                session.permanent = True
                flash("A fiókod elkészült.")
                return redirect(url_for("student_dashboard"))
        return render_template("invite.html", student=student)

    @app.get("/tanar")
    @require_role("teacher")
    def teacher_dashboard(teacher):
        students = User.query.filter_by(teacher_id=teacher.id, role="student").order_by(User.name).all()
        groups = Group.query.filter_by(teacher_id=teacher.id).order_by(Group.name).all()
        sources = Source.query.filter_by(teacher_id=teacher.id).order_by(Source.id.desc()).all()
        assignments = Assignment.query.join(Source).filter(Source.teacher_id == teacher.id).order_by(Assignment.created_at.desc()).all()
        memberships = Membership.query.join(Group).filter(Group.teacher_id == teacher.id).all()
        sent = Message.query.filter_by(teacher_id=teacher.id).order_by(Message.created_at.desc(), Message.id.desc()).limit(10).all()
        names = {student.id: student.name for student in students}
        student_assignments = {student.id: [] for student in students}
        for assignment in assignments:
            if assignment.student_id in student_assignments:
                student_assignments[assignment.student_id].append(assignment)
        journals = {journal.assignment_id: journal for journal in
                    Journal.query.join(Assignment).join(Source).join(User, User.id == Assignment.student_id)
                    .filter(Source.teacher_id == teacher.id, User.teacher_id == teacher.id, User.role == "student").all()}
        return render_template("teacher.html", students=students, groups=groups, sources=sources,
                               assignments=assignments, memberships=memberships, sent=sent, names=names,
                               student_assignments=student_assignments, journals=journals)

    @app.post("/tanar/tanulo")
    @require_role("teacher")
    def create_student(teacher):
        name = required("name", 100)
        username = required("username", 80).lower()
        if User.query.filter_by(username=username).first():
            flash("Ez a felhasználónév már foglalt.", "error")
            return redirect(url_for("teacher_dashboard"))
        student = User(name=name, username=username, role="student", teacher_id=teacher.id)
        db.session.add(student)
        return issue_invite(student)

    @app.post("/tanar/tanulo/<int:student_id>/meghivo")
    @require_role("teacher")
    def renew_invite(teacher, student_id):
        student = owned_student(teacher, student_id)
        return issue_invite(student)

    @app.post("/tanar/csoport")
    @require_role("teacher")
    def create_group(teacher):
        db.session.add(Group(name=required("name", 100), teacher_id=teacher.id))
        db.session.commit()
        flash("A csoport elkészült.")
        return redirect(url_for("teacher_dashboard"))

    @app.post("/tanar/csoport/<int:group_id>/tag")
    @require_role("teacher")
    def add_member(teacher, group_id):
        group = db.session.get(Group, group_id)
        if not group or group.teacher_id != teacher.id:
            abort(404)
        student = owned_student(teacher, request.form.get("student_id", type=int))
        if not db.session.get(Membership, (group.id, student.id)):
            existing_student_ids = [
                membership.student_id for membership in Membership.query.filter_by(group_id=group.id).all()
            ]
            assignments_by_source = {}
            if existing_student_ids:
                existing_assignments = Assignment.query.filter(
                    Assignment.student_id.in_(existing_student_ids)
                ).order_by(Assignment.id).all()
                for assignment in existing_assignments:
                    assignments_by_source.setdefault(assignment.source_id, []).append(assignment)
            group_assignments = [
                assignments[0] for assignments in assignments_by_source.values()
                if len({assignment.student_id for assignment in assignments}) == len(existing_student_ids)
            ]
            assigned_source_ids = {
                assignment.source_id for assignment in Assignment.query.filter_by(student_id=student.id).all()
            }
            group_assignments = [
                assignment for assignment in group_assignments if assignment.source_id not in assigned_source_ids
            ]
            db.session.add(Membership(group_id=group.id, student_id=student.id))
            for assignment in group_assignments:
                db.session.add(Assignment(
                    source_id=assignment.source_id,
                    student_id=student.id,
                    instructions=assignment.instructions,
                ))
                db.session.add(Message(
                    teacher_id=teacher.id,
                    student_id=student.id,
                    text=f"Új feladatot kaptál: {assignment.source.title}",
                ))
            db.session.commit()
            if group_assignments:
                flash(f"A csoporttagságot mentettük; {len(group_assignments)} korábbi feladatot is megkapott.")
                if not app.config["VAPID_PRIVATE_KEY"]:
                    flash("A feladatokat mentettük, de a push értesítések nincsenek beállítva.", "error")
                else:
                    subscribed, failures = send_push_notifications([student.id])
                    if student.id not in subscribed:
                        flash("A tanulónak nincs bekapcsolt push értesítése.")
                    if failures:
                        flash(f"A feladatokat mentettük, de {failures} eszközre nem sikerült push értesítést küldeni.", "error")
            else:
                flash("A csoporttagságot mentettük.")
        else:
            flash("A csoporttagságot mentettük.")
        return redirect(url_for("teacher_dashboard"))

    @app.post("/tanar/forras")
    @require_role("teacher")
    def create_source(teacher):
        source = Source(teacher_id=teacher.id, title=required("title", 200), text=required("text", 30000))
        db.session.add(source)
        db.session.commit()
        words = source_words(source.text)
        if set(words) - short_explanations(words).keys() and not app.config["OPENAI_API_KEY"]:
            flash("A forrást mentettük, de AI-kulcs nélkül a rövid magyarázatok nem készültek el.", "error")
        else:
            try:
                save_short_explanations(words, app.config["OPENAI_API_KEY"], app.config["OPENAI_MODEL"])
            except ShortExplanationIncomplete as exc:
                app.logger.warning("Rövid fordítások feldolgozása hiányos: %s", exc.reason)
                flash(f"A forrást mentettük, de {exc.remaining} szó rövid fordítása hiányzik. Az üzemeltető újraindíthatja a feldolgozást.", "error")
            except requests.RequestException as exc:
                app.logger.warning("Rövid magyarázatok készítése sikertelen: %s", type(exc).__name__)
                flash("A forrást mentettük, de nem készült el minden rövid magyarázat. Az üzemeltető újraindíthatja a feldolgozást.", "error")
            else:
                flash("A forrást és a rövid magyarázatokat mentettük. Most kioszthatod.")
        return redirect(url_for("teacher_dashboard"))

    @app.post("/tanar/kiosztas")
    @require_role("teacher")
    def assign_source(teacher):
        source = db.session.get(Source, request.form.get("source_id", type=int))
        if not source or source.teacher_id != teacher.id:
            abort(404)
        instructions = optional("instructions", 5000)
        target = request.form.get("target", "")
        if target.startswith("student:") and target[8:].isdigit():
            students = [owned_student(teacher, int(target[8:]))]
        elif target.startswith("group:") and target[6:].isdigit():
            group = db.session.get(Group, int(target[6:]))
            if not group or group.teacher_id != teacher.id:
                abort(404)
            students = User.query.join(Membership, Membership.student_id == User.id).filter(
                Membership.group_id == group.id, User.teacher_id == teacher.id, User.role == "student").all()
        else:
            abort(400, "Válassz tanulót vagy csoportot.")
        added = []
        for student in students:
            if not Assignment.query.filter_by(source_id=source.id, student_id=student.id).first():
                db.session.add(Assignment(source_id=source.id, student_id=student.id, instructions=instructions))
                db.session.add(Message(teacher_id=teacher.id, student_id=student.id,
                                       text=f"Új feladatot kaptál: {source.title}"))
                added.append(student.id)
        db.session.commit()
        flash(f"{len(added)} tanuló kapta meg a feladatot. A korábbi kiosztásokat nem módosítottuk.")
        if added:
            if not app.config["VAPID_PRIVATE_KEY"]:
                flash("A feladatot mentettük, de a push értesítések nincsenek beállítva.", "error")
            else:
                subscribed, failures = send_push_notifications(added)
                if len(subscribed) < len(added):
                    flash(f"{len(added) - len(subscribed)} tanulónak nincs bekapcsolt push értesítése.")
                if failures:
                    flash(f"A feladatot mentettük, de {failures} eszközre nem sikerült push értesítést küldeni.", "error")
        return redirect(url_for("teacher_dashboard"))

    @app.post("/tanar/uzenet")
    @require_role("teacher")
    def send_message(teacher):
        student = owned_student(teacher, request.form.get("student_id", type=int))
        db.session.add(Message(student_id=student.id, teacher_id=teacher.id, text=required("text", 5000)))
        db.session.commit()
        if not app.config["VAPID_PRIVATE_KEY"]:
            flash("Az üzenetet mentettük, de a push értesítések nincsenek beállítva.", "error")
        else:
            subscribed, failures = send_push_notifications([student.id])
            if not subscribed:
                flash("Az üzenetet mentettük; a tanulónak nincs bekapcsolt push értesítése.")
            elif failures:
                flash(f"Az üzenetet mentettük, de {failures} eszközre nem sikerült push értesítést küldeni.", "error")
            else:
                flash("Az üzenetet mentettük és az értesítést átadtuk a push szolgáltatásnak.")
        return redirect(url_for("teacher_dashboard"))

    @app.get("/tanar/tanulo/<int:student_id>")
    @require_role("teacher")
    def student_report(teacher, student_id):
        student = owned_student(teacher, student_id)
        assignments = Assignment.query.join(Source).filter(Assignment.student_id == student.id, Source.teacher_id == teacher.id).order_by(Assignment.created_at.desc()).all()
        journals = {j.assignment_id: j for j in Journal.query.join(Assignment).filter(Assignment.student_id == student.id).all()}
        vocab = Vocabulary.query.filter_by(student_id=student.id).order_by(Vocabulary.updated_at.desc()).all()
        events = VocabularyEvent.query.join(Vocabulary).filter(Vocabulary.student_id == student.id).order_by(VocabularyEvent.created_at.desc(), VocabularyEvent.id.desc()).all()
        sent = Message.query.filter_by(student_id=student.id, teacher_id=teacher.id).order_by(Message.created_at.desc(), Message.id.desc()).all()
        return render_template("report.html", student=student, assignments=assignments, journals=journals, vocab=vocab, events=events, sent=sent)

    @app.get("/tanar/csoport/<int:group_id>")
    @require_role("teacher")
    def group_report(teacher, group_id):
        group = db.session.get(Group, group_id)
        if not group or group.teacher_id != teacher.id:
            abort(404)
        students = User.query.join(Membership, Membership.student_id == User.id).filter(
            Membership.group_id == group.id, User.teacher_id == teacher.id, User.role == "student").order_by(User.name).all()
        rows = []
        for student in students:
            assignments = Assignment.query.filter_by(student_id=student.id).count()
            journals = Journal.query.join(Assignment).filter(Assignment.student_id == student.id).count()
            known = Vocabulary.query.filter_by(student_id=student.id, level=3).count()
            rows.append({"student": student, "assignments": assignments, "journals": journals, "known": known})
        return render_template("group_report.html", group=group, rows=rows)

    def owned_source(teacher, source_id):
        source = db.session.get(Source, source_id)
        if not source or source.teacher_id != teacher.id:
            abort(404)
        return source

    @app.get("/tanar/forras/<int:source_id>")
    @require_role("teacher")
    def teacher_source(teacher, source_id):
        source = owned_source(teacher, source_id)
        parts = re.split(f"({HEBREW_WORD})", source.text)
        words = sorted({part for part in parts if is_word(part)})
        entries = {}
        for start in range(0, len(words), 500):
            entries.update({e.word: e for e in Analysis.query.filter(Analysis.word.in_(words[start:start + 500]))})
        states = {w: ("reviewed" if entries[w].reviewed else "shared") if w in entries else "new" for w in words}
        return render_template("teacher_source.html", source=source, parts=parts, is_word=is_word,
                               states=states, explanations=short_explanations(words))

    @app.post("/tanar/forras/<int:source_id>/szo")
    @require_role("teacher")
    def teacher_source_word(teacher, source_id):
        source = owned_source(teacher, source_id)
        word = required("word", 200)
        if not is_word(word) or word not in re.findall(HEBREW_WORD, source.text):
            abort(400, "A szó nem szerepel a forrásban.")
        entry, error = get_or_create_analysis(word)
        if error:
            flash(error, "error")
            return redirect(url_for("teacher_source", source_id=source.id))
        db.session.commit()
        return redirect(url_for("analyses", _anchor=f"elemzes-{entry.id}"))

    @app.get("/tanar/elemzesek")
    @require_role("teacher")
    def analyses(teacher):
        entries = Analysis.query.order_by(Analysis.updated_at.desc()).all()
        users = {}
        rows = (db.session.query(Vocabulary.analysis_id, User.name).join(User, User.id == Vocabulary.student_id)
                .filter(User.teacher_id == teacher.id).order_by(User.name))
        for analysis_id, name in rows:
            users.setdefault(analysis_id, []).append(name)
        entries.sort(key=lambda e: (-len(users.get(e.id, [])), e.word))
        return render_template("analyses.html", entries=entries, users=users)

    @app.post("/tanar/elemzes/<int:analysis_id>")
    @require_role("teacher")
    def edit_analysis(teacher, analysis_id):
        entry = db.get_or_404(Analysis, analysis_id)
        entry.translation = required("translation", 5000)
        entry.dictionary = required("dictionary", 5000)
        entry.grammar = required("grammar", 5000)
        entry.reviewed = True
        entry.updated_at = now()
        db.session.commit()
        flash("Az ellenőrzött elemzést mentettük; minden tanuló ezt látja.")
        return redirect(url_for("analyses"))

    @app.post("/tanar/elemzes")
    @require_role("teacher")
    def create_analysis(teacher):
        word = required("word", 200)
        if not is_word(word):
            abort(400, "Adj meg egy héber szót.")
        if Analysis.query.filter_by(word=word).first():
            flash("Ez a szó már szerepel; a meglévő elemzés javítható.", "error")
            return redirect(url_for("analyses"))
        db.session.add(Analysis(word=word, translation=required("translation", 5000),
                                dictionary=required("dictionary", 5000), grammar=required("grammar", 5000),
                                reviewed=True))
        db.session.commit()
        flash("A szótári elemzést mentettük.")
        return redirect(url_for("analyses"))

    @app.get("/tanulo")
    @require_role("student")
    def student_dashboard(student):
        assignments = Assignment.query.filter_by(student_id=student.id).order_by(Assignment.created_at.desc()).all()
        messages = Message.query.filter_by(student_id=student.id).order_by(Message.created_at.desc()).all()
        journals = Journal.query.join(Assignment).filter(Assignment.student_id == student.id).all()
        vocab = Vocabulary.query.filter_by(student_id=student.id).order_by(Vocabulary.updated_at.desc()).all()
        events = VocabularyEvent.query.join(Vocabulary).filter(Vocabulary.student_id == student.id).order_by(VocabularyEvent.created_at.desc(), VocabularyEvent.id.desc()).all()
        return render_template("student.html", assignments=assignments, messages=messages, journals=journals,
                               vocab=vocab, events=events, vapid_public_key=app.config["VAPID_PUBLIC_KEY"])

    @app.post("/tanulo/push")
    @require_role("student")
    def subscribe_push(student):
        if not app.config["VAPID_PUBLIC_KEY"]:
            abort(503, "A push értesítések nincsenek beállítva.")
        try:
            data = json.loads(required("subscription", 8192))
            endpoint = data["endpoint"]
            p256dh, auth = data["keys"]["p256dh"], data["keys"]["auth"]
            if not allowed_push_endpoint(endpoint):
                raise ValueError("Érvénytelen push végpont.")
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode_key(p256dh, 65))
            decode_key(auth, 16)
        except (ValueError, KeyError, TypeError):
            abort(400, "Érvénytelen push feliratkozás.")
        subscription = PushSubscription.query.filter_by(endpoint=endpoint).first()
        if subscription and (subscription.p256dh != p256dh or subscription.auth != auth):
            abort(400, "A push feliratkozás kulcsai nem egyeznek.")
        if not subscription:
            subscription = PushSubscription(endpoint=endpoint, p256dh=p256dh, auth=auth, student_id=student.id)
            db.session.add(subscription)
        subscription.student_id = student.id
        db.session.commit()
        session["push_subscription_id"] = subscription.id
        return "", 204

    @app.post("/tanulo/push/allapot")
    @require_role("student")
    def push_status(student):
        endpoint = required("endpoint", 2048)
        subscription = PushSubscription.query.filter_by(endpoint=endpoint, student_id=student.id).first()
        if subscription:
            session["push_subscription_id"] = subscription.id
        else:
            session.pop("push_subscription_id", None)
        return {"enabled": subscription is not None}

    @app.post("/tanulo/push/kikapcsolas")
    @require_role("student")
    def unsubscribe_push(student):
        endpoint = required("endpoint", 2048)
        subscription = PushSubscription.query.filter_by(endpoint=endpoint, student_id=student.id).first()
        if subscription:
            db.session.delete(subscription)
            db.session.commit()
            if session.get("push_subscription_id") == subscription.id:
                session.pop("push_subscription_id", None)
        return "", 204

    def get_or_create_analysis(word):
        entry = Analysis.query.filter_by(word=word).first()
        if entry:
            return entry, None
        if not app.config["OPENAI_API_KEY"]:
            return None, "Ehhez a szóhoz még nincs elemzés. Kérd meg a tanárt, vagy állítsatok be AI-szolgáltatást."
        try:
            data = generate_analysis(word, app.config["OPENAI_API_KEY"], app.config["OPENAI_MODEL"])
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
            app.logger.warning("AI-elemzés sikertelen: %s", type(exc).__name__)
            return None, "Az AI-elemzés nem sikerült. Próbáld újra később, vagy kérj tanári elemzést."
        entry = Analysis(word=word, **data)
        db.session.add(entry)
        db.session.flush()
        return entry, None

    @app.get("/feladat/<int:assignment_id>")
    @require_role("student")
    def assignment_view(student, assignment_id):
        assignment = get_assignment(student, assignment_id)
        journal = Journal.query.filter_by(assignment_id=assignment.id).first()
        # Preserve whitespace and punctuation while making Hebrew words clickable.
        parts = re.split(f"({HEBREW_WORD})", assignment.source.text)
        words = sorted({part for part in parts if is_word(part)})
        known, analyzed = set(), set()
        for start in range(0, len(words), 500):
            chunk = words[start:start + 500]
            analyzed.update(w for (w,) in db.session.query(Analysis.word).filter(Analysis.word.in_(chunk)))
            known.update(w for (w,) in db.session.query(Analysis.word).join(
                Vocabulary, Vocabulary.analysis_id == Analysis.id).filter(
                Vocabulary.student_id == student.id, Analysis.word.in_(chunk)))
        states = {w: "mine" if w in known else "shared" if w in analyzed else "new" for w in words}
        return render_template("assignment.html", assignment=assignment, journal=journal, parts=parts,
                               is_word=is_word, states=states, explanations=short_explanations(words))

    @app.post("/feladat/<int:assignment_id>/szo")
    @require_role("student")
    def word_analysis(student, assignment_id):
        assignment = get_assignment(student, assignment_id)
        word = required("word", 200)
        if not is_word(word) or word not in re.findall(HEBREW_WORD, assignment.source.text):
            abort(400, "A szó nem szerepel a forrásban.")
        entry, error = get_or_create_analysis(word)
        if error:
            flash(error, "error")
            return redirect(url_for("assignment_view", assignment_id=assignment.id))
        vocab = Vocabulary.query.filter_by(student_id=student.id, analysis_id=entry.id).first()
        if not vocab:
            vocab = Vocabulary(student_id=student.id, analysis_id=entry.id)
            db.session.add(vocab)
            db.session.flush()
            db.session.add(VocabularyEvent(vocabulary_id=vocab.id, level=0))
        db.session.commit()
        return redirect(url_for("vocabulary_word", vocab_id=vocab.id, feladat=assignment.id))

    @app.route("/szotar/<int:vocab_id>", methods=["GET", "POST"])
    @require_role("student")
    def vocabulary_word(student, vocab_id):
        vocab = db.session.get(Vocabulary, vocab_id)
        if not vocab or vocab.student_id != student.id:
            abort(404)
        back_id = request.args.get("feladat", type=int)
        back = db.session.get(Assignment, back_id) if back_id else None
        if not back or back.student_id != student.id:
            back_id = None
        if request.method == "POST":
            level = request.form.get("level", type=int)
            if level not in range(4):
                abort(400, "Érvénytelen ismereti szint.")
            if vocab.level != level:
                vocab.level = level
                vocab.updated_at = now()
                db.session.add(VocabularyEvent(vocabulary_id=vocab.id, level=level))
            db.session.commit()
            flash("Az ismereti szintet mentettük.")
            return redirect(url_for("vocabulary_word", vocab_id=vocab.id, feladat=back_id))
        return render_template("word.html", vocab=vocab, back_id=back_id)

    @app.post("/feladat/<int:assignment_id>/naplo")
    @require_role("student")
    def save_journal(student, assignment_id):
        assignment = get_assignment(student, assignment_id)
        rating = request.form.get("self_rating", type=int)
        if rating not in range(1, 6):
            abort(400, "Az önértékelés 1 és 5 közé essen.")
        journal = Journal.query.filter_by(assignment_id=assignment.id).first()
        if not journal:
            journal = Journal(assignment_id=assignment.id, self_rating=rating)
            db.session.add(journal)
        journal.translation = optional("translation", 20000)
        journal.summary = optional("summary", 10000)
        journal.questions = optional("questions", 10000)
        journal.self_rating = rating
        journal.updated_at = now()
        db.session.commit()
        flash("A naplóbejegyzést mentettük.")
        return redirect(url_for("assignment_view", assignment_id=assignment.id))

    return app


def is_word(value):
    return bool(re.fullmatch(HEBREW_WORD, value)) and bool(re.search(r"[\u05d0-\u05ea\u05f0-\u05f2]", value))


def source_words(text):
    return {word for word in re.findall(HEBREW_WORD, text) if is_word(word)}


def stored_short_explanations(words):
    result = {}
    words = sorted(words)
    for start in range(0, len(words), 500):
        for entry in ShortExplanation.query.filter(ShortExplanation.word.in_(words[start:start + 500])):
            result[entry.word] = entry.explanation
    return result


def short_explanations(words):
    return {word: value for word, value in stored_short_explanations(words).items()
            if is_short_translation(value)}


def is_short_translation(value):
    return isinstance(value, str) and len(value) <= 100 and bool(
        re.fullmatch(r"[a-záéíóöőúüű]+(?:[-‑][a-záéíóöőúüű]+)*", value, re.IGNORECASE))


class ShortExplanationResponseError(ValueError):
    pass


class ShortExplanationIncomplete(ValueError):
    def __init__(self, saved, remaining, reason):
        self.saved = saved
        self.remaining = remaining
        self.reason = reason
        super().__init__(reason)


def save_short_explanations(words, api_key, model):
    stored = stored_short_explanations(words)
    missing = sorted(word for word in set(words) if not is_short_translation(stored.get(word)))
    count = 0
    default_reason = "Az AI nem adott minden szóhoz érvényes egyszavas fordítást."
    reason = default_reason
    malformed = 0
    stop = False
    for start in range(0, len(missing), 40):
        batch = missing[start:start + 40]
        queue = deque([(batch, 0)])
        attempts = 0
        while queue and attempts < 12:
            group, retries = queue.popleft()
            attempts += 1
            try:
                explanations = generate_short_explanations(group, api_key, model)
                malformed = 0
                reason = default_reason
            except ShortExplanationResponseError as exc:
                explanations = {}
                reason = str(exc)
                malformed += 1
                if malformed >= 2:
                    stop = True
                    break
            for word, explanation in explanations.items():
                statement = sqlite_insert(ShortExplanation).values(word=word, explanation=explanation)
                if word in stored:
                    statement = statement.on_conflict_do_update(
                        index_elements=["word"], set_={"explanation": statement.excluded.explanation},
                        where=ShortExplanation.explanation == stored[word])
                else:
                    statement = statement.on_conflict_do_nothing(index_elements=["word"])
                count += db.session.execute(statement).rowcount
            db.session.commit()
            remaining = [word for word in group if word not in explanations]
            if len(remaining) == 1:
                if len(group) > 1 or retries < 1:
                    queue.append((remaining, retries + 1 if len(group) == 1 else 0))
            elif remaining:
                midpoint = len(remaining) // 2
                queue.extend([(remaining[:midpoint], 0), (remaining[midpoint:], 0)])
        if stop:
            break
    remaining = len(set(missing) - short_explanations(missing).keys())
    if remaining:
        raise ShortExplanationIncomplete(count, remaining, reason)
    return count


def generate_short_explanations(words, api_key, model):
    response = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": model, "response_format": {"type": "json_object"},
              "messages": [
                  {"role": "system", "content": "Minden bemeneti héber szóhoz adj egyetlen magyar szóból álló legvalószínűbb fordítást, magyarázat nélkül. Kizárólag JSON objektumot adj: {\"translations\":[{\"id\":0,\"translation\":\"példa\"}]}. Minden bemeneti id pontosan egyszer szerepeljen, változatlan egész számként."},
                  {"role": "user", "content": json.dumps(
                      [{"id": index, "word": word} for index, word in enumerate(words)], ensure_ascii=False)},
              ]},
        timeout=30,
    )
    response.raise_for_status()
    try:
        data = json.loads(response.json()["choices"][0]["message"]["content"])
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ShortExplanationResponseError("Az AI válasza nem tartalmaz feldolgozható JSON-t.") from exc
    if not isinstance(data, dict):
        raise ShortExplanationResponseError("Az AI válasza nem JSON objektum.")
    items = data.get("translations", data.get("explanations"))
    if items is None and any(word in data for word in words):
        items = data
    if isinstance(items, dict):
        items = [
            {"id": key, "translation": value} if key.isascii() and key.isdigit()
            else {"word": key, "translation": value}
            for key, value in items.items()
        ]
    if not isinstance(items, list):
        raise ShortExplanationResponseError("Az AI válaszából hiányzik a fordítások listája.")
    result = {}
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        index = item.get("id")
        if isinstance(index, str) and index.isascii() and index.isdigit() and len(index) <= 6:
            index = int(index)
        if type(index) is int and 0 <= index < len(words):
            word = words[index]
            if "word" in item and item["word"] != word:
                continue
        elif isinstance(item.get("word"), str) and item["word"] in words:
            word = item["word"]
        else:
            continue
        if word in seen:
            result.pop(word, None)
            continue
        seen.add(word)
        explanation = item.get("translation", item.get("explanation"))
        if not isinstance(explanation, str):
            continue
        explanation = unicodedata.normalize("NFC", explanation.strip().strip("\"'„“”«»()[]{}.,;:!?…").strip())
        if is_short_translation(explanation):
            result[word] = explanation
    return result


def generate_analysis(word, api_key, model):
    response = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": model, "response_format": {"type": "json_object"},
              "messages": [
                  {"role": "system", "content": "Héber szót elemzel magyarul. Adj JSON objektumot pontosan három szöveges mezővel: translation, dictionary, grammar. Jelezd a lehetséges többértelműséget; kontextus hiányában ne állíts bizonyosságot."},
                  {"role": "user", "content": word},
              ]},
        timeout=30,
    )
    response.raise_for_status()
    data = json.loads(response.json()["choices"][0]["message"]["content"])
    result = {}
    for key in ("translation", "dictionary", "grammar"):
        value = data[key]
        if not isinstance(value, str) or not value.strip() or len(value) > 5000:
            raise ValueError("Érvénytelen AI-válasz")
        result[key] = value.strip()
    return result
