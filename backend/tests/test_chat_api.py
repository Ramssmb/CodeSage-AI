import json
import uuid
from datetime import UTC, datetime, timedelta

import numpy as np

from app.models.processing import CodeChunk, RepositoryVectorIndex
from app.models.users import Repository, RepositoryMembership
from app.models.workflows import ChatMessage, ChatSession
from app.services.llm_service import LLMCompletion


class FakeEmbeddingProvider:
    model_name = "test/query"
    model_version = "1"

    def __init__(self, vector: tuple[float, float] = (1.0, 0.0)) -> None:
        self.vector = vector

    def embed_documents(self, texts):
        return np.tile(np.asarray([self.vector], dtype=np.float32), (len(texts), 1))

    def embed_query(self, query):
        return np.asarray([self.vector], dtype=np.float32)


class FakeLLMProvider:
    def __init__(self, chunk_id: uuid.UUID, *, mermaid: str | None = None) -> None:
        self.chunk_id = chunk_id
        self.mermaid = mermaid
        self.messages = []

    async def complete(self, messages, *, max_tokens):
        self.messages.append(messages)
        return LLMCompletion(
            content=json.dumps(
                {
                    "direct_answer": "The selected source shows an active-user check.",
                    "explanation": "The function returns the boolean status.",
                    "cited_chunk_ids": [str(self.chunk_id)],
                    "limitations": [],
                    "mermaid": self.mermaid,
                }
            ),
            provider="test",
            model="mock-model",
            prompt_tokens=50,
            completion_tokens=20,
        )


def _register(client, email: str) -> dict:
    response = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "a-secure-test-password",
            "display_name": email.split("@")[0],
        },
    )
    assert response.status_code == 201
    return response.json()


def _seed_index(application, *, vector=(1.0, 0.0)):
    repository_id = uuid.uuid4()
    chunk_id = uuid.uuid4()
    with application.state.session_factory() as session:
        session.add(
            Repository(
                id=repository_id,
                github_repo_id=int(repository_id.int % 1_000_000_000),
                full_name="octo/chat-demo",
                url="https://github.com/octo/chat-demo",
                visibility="public",
                default_branch="main",
            )
        )
        session.flush()
        session.add(
            CodeChunk(
                id=chunk_id,
                repository_id=repository_id,
                commit_sha="a" * 40,
                file_path="src/auth.py",
                language="Python",
                start_line=4,
                end_line=6,
                vector_ordinal=0,
                source_text="def is_active(user):\n    return user.enabled",
                content_hash="b" * 64,
            )
        )
        session.add(
            RepositoryVectorIndex(
                repository_id=repository_id,
                index_version=1,
                vector_count=1,
                dimensions=2,
                model_name="test/query",
                model_version="1",
                commit_sha="a" * 40,
            )
        )
        session.commit()
    application.state.vector_store_factory().write_repository_index(
        repository_id,
        1,
        np.asarray([vector], dtype=np.float32),
    )
    return repository_id, chunk_id


def test_authentication_chat_persistence_and_session_isolation(application, client) -> None:
    repository_id, chunk_id = _seed_index(application)
    application.state.embedding_provider_factory = lambda: FakeEmbeddingProvider()
    llm = FakeLLMProvider(chunk_id)
    application.state.llm_provider_factory = lambda: llm

    unauthenticated = client.post(
        "/api/chat",
        json={"repository_id": str(repository_id), "message": "Explain authentication."},
    )
    assert unauthenticated.status_code == 401

    alice = _register(client, "alice@example.com")
    bob = _register(client, "bob@example.com")
    with application.state.session_factory() as session:
        session.add(
            RepositoryMembership(
                user_id=uuid.UUID(alice["user"]["id"]),
                repository_id=repository_id,
            )
        )
        session.commit()
    alice_headers = {"Authorization": f"Bearer {alice['access_token']}"}
    bob_headers = {"Authorization": f"Bearer {bob['access_token']}"}

    answer = client.post(
        "/api/chat",
        headers=alice_headers,
        json={
            "repository_id": str(repository_id),
            "message": "How does the active-user check work?",
            "explanation_level": "beginner",
        },
    )
    assert answer.status_code == 200
    body = answer.json()
    assert body["evidence_status"] == "supported"
    assert body["citations"][0]["file_path"] == "src/auth.py"
    assert body["citations"][0]["start_line"] == 4
    assert body["citations"][0]["snippet"].startswith("def is_active")
    assert body["usage"]["prompt_tokens"] == 50
    session_id = body["session_id"]

    history = client.get(
        f"/api/chat/sessions/{session_id}/messages",
        headers=alice_headers,
    )
    assert history.status_code == 200
    assert [message["role"] for message in history.json()["items"]] == ["user", "assistant"]
    assert history.json()["items"][1]["citations"][0]["file_path"] == "src/auth.py"
    assert client.get("/api/chat/sessions", headers=alice_headers).json()["total"] == 1
    assert client.get("/api/chat/sessions", headers=bob_headers).json()["total"] == 0

    assert client.get(f"/api/chat/sessions/{session_id}", headers=bob_headers).status_code == 404
    assert (
        client.get(
            f"/api/chat/sessions/{session_id}/messages",
            headers=bob_headers,
        ).status_code
        == 404
    )
    cross_user_chat = client.post(
        "/api/chat",
        headers=bob_headers,
        json={
            "repository_id": str(repository_id),
            "session_id": session_id,
            "message": "Continue the other user's conversation.",
        },
    )
    assert cross_user_chat.status_code == 404

    delete = client.delete(f"/api/chat/sessions/{session_id}", headers=alice_headers)
    assert delete.status_code == 200
    assert delete.json()["deleted"] is True
    assert client.get("/api/chat/sessions", headers=alice_headers).json()["total"] == 0


def test_auth_validation_explanation_architecture_and_path_safety(application, client) -> None:
    repository_id, chunk_id = _seed_index(application)
    application.state.embedding_provider_factory = lambda: FakeEmbeddingProvider()
    llm = FakeLLMProvider(chunk_id, mermaid="flowchart LR\n  API --> Service")
    application.state.llm_provider_factory = lambda: llm
    auth = _register(client, "reader@example.com")
    with application.state.session_factory() as session:
        session.add(
            RepositoryMembership(
                user_id=uuid.UUID(auth["user"]["id"]),
                repository_id=repository_id,
            )
        )
        session.commit()
    headers = {"Authorization": f"Bearer {auth['access_token']}"}

    login = client.post(
        "/api/auth/login",
        json={"email": "reader@example.com", "password": "a-secure-test-password"},
    )
    assert login.status_code == 200
    assert (
        client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {login.json()['access_token']}"},
        ).json()["email"]
        == "reader@example.com"
    )
    assert (
        client.post(
            "/api/auth/login",
            json={"email": "reader@example.com", "password": "incorrect-password"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/register",
            json={"email": "reader@example.com", "password": "a-secure-test-password"},
        ).status_code
        == 409
    )

    explanation = client.post(
        f"/api/repositories/{repository_id}/explain",
        headers=headers,
        json={"kind": "file", "target": "src/auth.py", "level": "beginner"},
    )
    assert explanation.status_code == 200
    assert explanation.json()["citations"][0]["file_path"] == "src/auth.py"
    traversal = client.post(
        f"/api/repositories/{repository_id}/explain",
        headers=headers,
        json={"kind": "file", "target": "../secrets.txt"},
    )
    assert traversal.status_code == 422

    architecture = client.post(
        f"/api/repositories/{repository_id}/architecture",
        headers=headers,
        json={"level": "advanced"},
    )
    assert architecture.status_code == 200
    assert architecture.json()["mermaid"].startswith("flowchart LR")


def test_low_relevance_returns_insufficient_evidence_without_llm(application, client) -> None:
    repository_id, _chunk_id = _seed_index(application, vector=(0.0, 1.0))
    application.state.embedding_provider_factory = lambda: FakeEmbeddingProvider()
    application.state.llm_provider_factory = lambda: (_ for _ in ()).throw(
        AssertionError("Low-relevance retrieval must not call the model.")
    )
    auth = _register(client, "limited@example.com")
    with application.state.session_factory() as session:
        session.add(
            RepositoryMembership(
                user_id=uuid.UUID(auth["user"]["id"]),
                repository_id=repository_id,
            )
        )
        session.commit()

    response = client.post(
        "/api/chat",
        headers={"Authorization": f"Bearer {auth['access_token']}"},
        json={
            "repository_id": str(repository_id),
            "message": "Tell me about an unrelated topic.",
        },
    )

    assert response.status_code == 200
    assert response.json()["evidence_status"] == "insufficient"
    assert response.json()["citations"] == []


def test_relevant_evidence_requires_a_configured_provider(application, client) -> None:
    repository_id, _chunk_id = _seed_index(application)
    application.state.embedding_provider_factory = lambda: FakeEmbeddingProvider()
    auth = _register(client, "provider@example.com")
    with application.state.session_factory() as session:
        session.add(
            RepositoryMembership(
                user_id=uuid.UUID(auth["user"]["id"]),
                repository_id=repository_id,
            )
        )
        session.commit()

    response = client.post(
        "/api/chat",
        headers={"Authorization": f"Bearer {auth['access_token']}"},
        json={
            "repository_id": str(repository_id),
            "message": "Explain the active-user check.",
        },
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "llm_not_configured"


def test_chat_summarizes_older_history_and_keeps_recent_messages(application, client) -> None:
    repository_id, chunk_id = _seed_index(application)
    application.state.embedding_provider_factory = lambda: FakeEmbeddingProvider()
    llm = FakeLLMProvider(chunk_id)
    application.state.llm_provider_factory = lambda: llm
    auth = _register(client, "history@example.com")
    session_id = uuid.uuid4()

    with application.state.session_factory() as session:
        session.add(
            ChatSession(
                id=session_id,
                repository_id=repository_id,
                user_id=uuid.UUID(auth["user"]["id"]),
                title="Earlier conversation",
            )
        )
        session.add(
            RepositoryMembership(
                user_id=uuid.UUID(auth["user"]["id"]),
                repository_id=repository_id,
            )
        )
        session.flush()
        start = datetime.now(UTC) - timedelta(minutes=2)
        session.add_all(
            ChatMessage(
                session_id=session_id,
                role="user" if offset % 2 == 0 else "assistant",
                content=f"Earlier turn {offset} about a repository module.",
                created_at=start + timedelta(seconds=offset),
            )
            for offset in range(12)
        )
        session.commit()

    response = client.post(
        "/api/chat",
        headers={"Authorization": f"Bearer {auth['access_token']}"},
        json={
            "repository_id": str(repository_id),
            "session_id": str(session_id),
            "message": "Follow up on the module.",
        },
    )

    assert response.status_code == 200
    conversation = json.loads(llm.messages[0][1]["content"])["conversation_history"]
    assert len(conversation) == 9
    assert "Earlier turn 0" in conversation[0]["content"]
