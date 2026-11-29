"""Cadastro, login, sessão e isolamento dos projetos entre usuários."""

import io

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.core.time import utc_iso_after, utc_now_iso  # noqa: E402
from app.db.database import Database  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.audios import AudioService  # noqa: E402
from app.workers import users as users_cli  # noqa: E402
from tests.conftest import PASSWORD, WAV_BYTES, create_user, login_headers  # noqa: E402

API = "/api/v1"


@pytest.fixture
def anon(container):
    with TestClient(create_app(container=container), raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def other_headers(container):
    create_user(container, "bia", "bia@exemplo.com")
    return login_headers(container, "bia@exemplo.com")


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["erro"]["codigo"] == code


def test_password_hash_is_salted_and_verifies():
    first, second = security.hash_password("segredo-1"), security.hash_password("segredo-1")
    assert first != second and first.startswith("scrypt$")
    assert security.verify_password("segredo-1", first) and security.verify_password("segredo-1", second)
    assert not security.verify_password("segredo-2", first)
    assert not security.verify_password("segredo-1", "formato-desconhecido")


def test_register_logs_in_and_rejects_duplicate_email(anon):
    body = {"nome": "Carla", "email": "  Carla@Exemplo.com ", "senha": "12345678"}
    created = anon.post(f"{API}/auth/cadastro", json=body)
    assert created.status_code == 201
    session = created.json()
    assert session["usuario"]["email"] == "carla@exemplo.com" and session["tipo"] == "bearer"
    me = anon.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {session['token']}"})
    assert me.status_code == 200 and me.json()["nome"] == "Carla" and "senha_hash" not in me.json()
    assert_error(anon.post(f"{API}/auth/cadastro", json={**body, "email": "carla@exemplo.com"}), 409, "conflito")


@pytest.mark.parametrize("body", [
    {"nome": "Carla", "email": "sem-arroba", "senha": "12345678"},
    {"nome": "Carla", "email": "carla@exemplo.com", "senha": "curta"},
    {"nome": " ", "email": "carla@exemplo.com", "senha": "12345678"},
    {"nome": "Carla", "email": "carla@exemplo.com", "senha": "12345678", "admin": True},
])
def test_register_validates_input(anon, body):
    assert_error(anon.post(f"{API}/auth/cadastro", json=body), 422, "entrada_invalida")


def test_login_with_wrong_credentials_gives_same_generic_error(anon, user):
    wrong_password = anon.post(f"{API}/auth/login", json={"email": user["email"], "senha": "errada"})
    unknown_email = anon.post(f"{API}/auth/login", json={"email": "ninguem@exemplo.com", "senha": PASSWORD})
    assert_error(wrong_password, 401, "nao_autenticado")
    assert wrong_password.json()["erro"]["mensagem"] == unknown_email.json()["erro"]["mensagem"]
    ok = anon.post(f"{API}/auth/login", json={"email": "ANA@exemplo.com", "senha": PASSWORD})
    assert ok.status_code == 200 and ok.json()["usuario"]["id"] == user["id"]


def test_inactive_account_cannot_log_in_or_use_session(anon, container, user, auth_headers):
    with container.uow() as uow:
        uow.users.update(user["id"], {"ativo": 0})
    assert_error(anon.post(f"{API}/auth/login", json={"email": user["email"], "senha": PASSWORD}), 401, "nao_autenticado")
    assert_error(anon.get(f"{API}/projetos", headers=auth_headers), 401, "nao_autenticado")


def test_logout_revokes_token(anon, auth_headers):
    assert anon.get(f"{API}/projetos", headers=auth_headers).status_code == 200
    assert anon.post(f"{API}/auth/logout", headers=auth_headers).status_code == 204
    assert_error(anon.get(f"{API}/projetos", headers=auth_headers), 401, "nao_autenticado")


def test_expired_session_is_rejected(anon, container, auth_headers):
    with container.uow() as uow:
        uow.conn.execute("UPDATE sessoes SET expira_em = ?", ("2000-01-01T00:00:00+00:00",))
    assert_error(anon.get(f"{API}/auth/me", headers=auth_headers), 401, "nao_autenticado")


def test_session_expiration_follows_settings(anon, container, user):
    container.settings.session_hours = 1
    session = anon.post(f"{API}/auth/login", json={"email": user["email"], "senha": PASSWORD}).json()
    assert utc_now_iso() < session["expira_em"] <= utc_iso_after(1)


def test_protected_routes_require_token_and_health_is_public(anon, project_id):
    assert anon.get(f"{API}/health").status_code == 200
    for path in ("/projetos", f"/projetos/{project_id}", f"/projetos/{project_id}/historias", "/auth/me"):
        assert_error(anon.get(f"{API}{path}"), 401, "nao_autenticado")
    assert_error(anon.get(f"{API}/projetos", headers={"Authorization": "Bearer invalido"}), 401, "nao_autenticado")


def test_projects_are_isolated_between_users(anon, container, project_id, auth_headers, other_headers):
    audio = upload(container, project_id)
    assert [p["id"] for p in anon.get(f"{API}/projetos", headers=auth_headers).json()["itens"]] == [project_id]
    assert anon.get(f"{API}/projetos", headers=other_headers).json()["total"] == 0
    for method, path in (("get", f"/projetos/{project_id}"), ("patch", f"/projetos/{project_id}"),
                         ("delete", f"/projetos/{project_id}"), ("get", f"/projetos/{project_id}/historias"),
                         ("get", f"/audios/{audio}"), ("delete", f"/audios/{audio}")):
        kwargs = {"json": {"titulo": "x"}} if method == "patch" else {}
        assert_error(getattr(anon, method)(f"{API}{path}", headers=other_headers, **kwargs), 404, "nao_encontrado")
    assert anon.get(f"{API}/projetos/{project_id}", headers=auth_headers).status_code == 200

    created = anon.post(f"{API}/projetos", json={"titulo": "Da Bia"}, headers=other_headers)
    assert created.status_code == 201
    assert_error(anon.get(f"{API}/projetos/{created.json()['id']}", headers=auth_headers), 404, "nao_encontrado")


def test_actor_is_the_logged_user(anon, project_id, auth_headers):
    created = anon.post(f"{API}/projetos/{project_id}/historias", headers={**auth_headers, "X-Usuario": "outro"},
                        json={"titulo": "Boletim", "perfil": "coordenador", "funcionalidade": "emitir o boletim",
                              "beneficio": "acompanhar as notas"})
    assert created.status_code == 201, created.text
    assert created.json()["versoes"][0]["responsavel"] == "ana"


def test_query_token_only_accepted_for_audio_file(anon, container, project_id, auth_headers):
    audio = upload(container, project_id)
    token = auth_headers["Authorization"].removeprefix("Bearer ")
    assert anon.get(f"{API}/audios/{audio}/arquivo", params={"token": token}).status_code == 200
    assert_error(anon.get(f"{API}/audios/{audio}/arquivo"), 401, "nao_autenticado")
    assert_error(anon.get(f"{API}/audios/{audio}", params={"token": token}), 401, "nao_autenticado")


def test_verification_codes_table_returns_latest_valid_code(container, user):
    with container.uow() as uow:
        base = {"usuario_id": user["id"], "finalidade": "recuperacao_senha", "criado_em": utc_now_iso()}
        uow.verification_codes.insert({**base, "codigo_hash": "velho", "expira_em": "2000-01-01T00:00:00+00:00"})
        uow.verification_codes.insert({**base, "codigo_hash": security.hash_token("123456"),
                                       "expira_em": utc_iso_after(1)})
        code = uow.verification_codes.latest_valid(user["id"], "recuperacao_senha", utc_now_iso())
        assert code["codigo_hash"] == security.hash_token("123456")
        assert uow.verification_codes.latest_valid(user["id"], "autenticacao_email", utc_now_iso()) is None


def test_cli_creates_user_and_assigns_orphan_projects(tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    database = Database(settings.db_path)
    database.initialize()
    conn = database.connect()
    conn.execute("INSERT INTO projetos (titulo, criado_em, atualizado_em) VALUES ('Antigo', 'x', 'x')")
    conn.commit()
    conn.close()

    monkeypatch.setattr(users_cli, "Settings", lambda: settings)
    monkeypatch.setattr("sys.stdin", io.StringIO("Senh@123\n"))
    code = users_cli.main(["--nome", "Graziela", "--email", "G@Exemplo.com", "--senha-stdin",
                           "--atribuir-projetos-sem-dono"])
    assert code == 0
    conn = database.connect()
    user = conn.execute("SELECT id, email, senha_hash FROM usuarios").fetchone()
    owner = conn.execute("SELECT usuario_id FROM projetos").fetchone()[0]
    conn.close()
    assert user["email"] == "g@exemplo.com" and owner == user["id"]
    assert security.verify_password("Senh@123", user["senha_hash"])

    monkeypatch.setattr("sys.stdin", io.StringIO("Senh@123\n"))
    assert users_cli.main(["--nome", "Outra", "--email", "g@exemplo.com", "--senha-stdin"]) == 1  # e-mail repetido
    monkeypatch.setattr("sys.stdin", io.StringIO("curta\n"))
    assert users_cli.main(["--nome", "Outra", "--email", "o@exemplo.com", "--senha-stdin"]) == 1


def upload(container, project_id):
    with container.uow() as uow:
        return AudioService(uow, container).upload(project_id, "reuniao.wav", "audio/wav", io.BytesIO(WAV_BYTES))["id"]
