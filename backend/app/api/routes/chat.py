from collections.abc import Callable
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import Settings
from app.core.exceptions import AppException
from app.database.session import get_db
from app.models.base import utc_now
from app.models.users import RepositoryMembership, User
from app.models.workflows import ChatMessage, ChatSession
from app.schemas.chat import (
    ArchitectureRequest,
    ChatAnswer,
    ChatDeleteResponse,
    ChatMessagePage,
    ChatMessageRead,
    ChatRequest,
    ChatResponse,
    ChatSessionPage,
    ChatSessionRead,
    Citation,
    ExplainRequest,
    UsageRead,
)
from app.services.embedding_service import EmbeddingProvider
from app.services.llm_service import LLMProvider
from app.services.rag_service import RAGResult, answer_with_repository_evidence
from app.services.repository_service import get_authorized_repository
from app.services.vector_store import VectorStore

router = APIRouter(tags=["chat"])
RECENT_CHAT_MESSAGES = 8
MAX_CHAT_HISTORY_MESSAGES = 32
MAX_CHAT_SUMMARY_CHARS = 2_000


def _summarize_older_messages(messages: list[ChatMessage]) -> str:
    parts = []
    for message in messages[-16:]:
        content = " ".join(message.content.split())
        if content:
            parts.append(f"{message.role.title()}: {content[:240]}")
    return " ".join(parts)[-MAX_CHAT_SUMMARY_CHARS:]


def _session_for_user(
    session: Session,
    session_id: UUID,
    user_id: UUID,
) -> ChatSession | None:
    return session.scalar(
        select(ChatSession)
        .join(RepositoryMembership, RepositoryMembership.repository_id == ChatSession.repository_id)
        .where(
            ChatSession.id == session_id,
            ChatSession.user_id == user_id,
            RepositoryMembership.user_id == user_id,
        )
    )


def _answer_schema(result: RAGResult) -> ChatAnswer:
    citations = [Citation.model_validate(citation) for citation in result.citations]
    return ChatAnswer(
        direct_answer=result.direct_answer,
        explanation=result.explanation,
        citations=citations,
        limitations=result.limitations,
        evidence_status=result.evidence_status,
        mermaid=result.mermaid,
    )


def _assistant_content(answer: ChatAnswer) -> str:
    sections = [answer.direct_answer]
    if answer.explanation:
        sections.append(answer.explanation)
    if answer.limitations:
        sections.append("Limitations: " + " ".join(answer.limitations))
    return "\n\n".join(sections)


def _usage(result: RAGResult) -> UsageRead:
    completion = result.completion
    return UsageRead(
        prompt_tokens=completion.prompt_tokens if completion else None,
        completion_tokens=completion.completion_tokens if completion else None,
        estimated_cost_usd=result.estimated_cost_usd,
        provider=completion.provider if completion else None,
        model=completion.model if completion else None,
    )


def _chat_dependencies(
    request: Request,
) -> tuple[Settings, EmbeddingProvider, VectorStore, Callable[[], LLMProvider]]:
    settings: Settings = request.app.state.settings
    return (
        settings,
        request.app.state.embedding_provider_factory(),
        request.app.state.vector_store_factory(),
        request.app.state.llm_provider_factory,
    )


async def _answer(
    *,
    request: Request,
    session: Session,
    repository_id: UUID,
    question: str,
    level: str,
    history: list[dict[str, str]],
    purpose: str,
    retrieval_queries: tuple[str, ...] = (),
    file_path: str | None = None,
) -> RAGResult:
    settings, embedding_provider, vector_store, llm_factory = _chat_dependencies(request)
    return await answer_with_repository_evidence(
        session=session,
        repository_id=repository_id,
        question=question,
        level=level,
        embedding_provider=embedding_provider,
        vector_store=vector_store,
        settings=settings,
        llm_provider_factory=llm_factory,
        history=history,
        retrieval_queries=retrieval_queries,
        file_path=file_path,
        purpose=purpose,
    )


def _serialize_citations(answer: ChatAnswer) -> list[dict[str, str | int | float]]:
    return [
        {
            "chunk_id": str(citation.chunk_id),
            "file_path": citation.file_path,
            "start_line": citation.start_line,
            "end_line": citation.end_line,
            "language": citation.language,
            "score": citation.score,
            "snippet": citation.snippet,
        }
        for citation in answer.citations
    ]


@router.post("/chat", response_model=ChatResponse)
async def chat(
    payload: ChatRequest,
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ChatResponse:
    get_authorized_repository(session, payload.repository_id, user.id)
    chat_session = None
    history: list[dict[str, str]] = []
    if payload.session_id is not None:
        chat_session = _session_for_user(session, payload.session_id, user.id)
        if chat_session is None or chat_session.repository_id != payload.repository_id:
            raise AppException(404, "chat_session_not_found", "Chat session was not found.")
        previous = list(
            session.scalars(
                select(ChatMessage)
                .where(ChatMessage.session_id == chat_session.id)
                .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
                .limit(MAX_CHAT_HISTORY_MESSAGES)
            )
        )
        previous = list(reversed(previous))
        older_messages = previous[:-RECENT_CHAT_MESSAGES]
        recent_messages = previous[-RECENT_CHAT_MESSAGES:]
        summary = (
            _summarize_older_messages(older_messages)
            if older_messages
            else chat_session.conversation_summary
        )
        if older_messages and summary:
            chat_session.conversation_summary = summary
        history = (
            [{"role": "assistant", "content": f"Earlier conversation summary: {summary}"}]
            if summary
            else []
        ) + [
            {"role": message.role, "content": message.content}
            for message in recent_messages
            if message.role in {"user", "assistant"}
        ]

    result = await _answer(
        request=request,
        session=session,
        repository_id=payload.repository_id,
        question=payload.message,
        level=payload.explanation_level,
        history=history,
        purpose="chat",
    )
    answer = _answer_schema(result)
    if chat_session is None:
        chat_session = ChatSession(
            id=uuid4(),
            repository_id=payload.repository_id,
            user_id=user.id,
            title=payload.message[:255],
        )
        session.add(chat_session)
        session.flush()
    else:
        chat_session.updated_at = utc_now()
    user_message = ChatMessage(
        session_id=chat_session.id,
        role="user",
        content=payload.message,
    )
    completion = result.completion
    token_count = (
        completion.prompt_tokens + completion.completion_tokens
        if completion
        and completion.prompt_tokens is not None
        and completion.completion_tokens is not None
        else (completion.completion_tokens if completion else None)
    )
    assistant_message = ChatMessage(
        session_id=chat_session.id,
        role="assistant",
        content=_assistant_content(answer),
        citations=_serialize_citations(answer),
        model=completion.model if completion else None,
        prompt_version="reposage-rag-v1",
        token_count=token_count,
        prompt_tokens=completion.prompt_tokens if completion else None,
        completion_tokens=completion.completion_tokens if completion else None,
        estimated_cost_usd=result.estimated_cost_usd,
    )
    session.add_all([user_message, assistant_message])
    session.commit()
    session.refresh(assistant_message)
    return ChatResponse(
        **answer.model_dump(),
        session_id=chat_session.id,
        message_id=assistant_message.id,
        usage=_usage(result),
    )


@router.get("/chat/sessions", response_model=ChatSessionPage)
def list_chat_sessions(
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    repository_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ChatSessionPage:
    query = (
        select(ChatSession)
        .join(RepositoryMembership, RepositoryMembership.repository_id == ChatSession.repository_id)
        .where(ChatSession.user_id == user.id, RepositoryMembership.user_id == user.id)
    )
    count_query = (
        select(func.count())
        .select_from(ChatSession)
        .join(RepositoryMembership, RepositoryMembership.repository_id == ChatSession.repository_id)
        .where(ChatSession.user_id == user.id, RepositoryMembership.user_id == user.id)
    )
    if repository_id is not None:
        query = query.where(ChatSession.repository_id == repository_id)
        count_query = count_query.where(ChatSession.repository_id == repository_id)
    total = session.scalar(count_query) or 0
    items = list(
        session.scalars(
            query.order_by(ChatSession.updated_at.desc(), ChatSession.id)
            .limit(limit)
            .offset(offset)
        )
    )
    return ChatSessionPage(
        items=[ChatSessionRead.model_validate(item, from_attributes=True) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/chat/sessions/{session_id}", response_model=ChatSessionRead)
def get_chat_session(
    session_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ChatSessionRead:
    chat_session = _session_for_user(session, session_id, user.id)
    if chat_session is None:
        raise AppException(404, "chat_session_not_found", "Chat session was not found.")
    return ChatSessionRead.model_validate(chat_session, from_attributes=True)


@router.get("/chat/sessions/{session_id}/messages", response_model=ChatMessagePage)
def list_chat_messages(
    session_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ChatMessagePage:
    if _session_for_user(session, session_id, user.id) is None:
        raise AppException(404, "chat_session_not_found", "Chat session was not found.")
    total = (
        session.scalar(
            select(func.count())
            .select_from(ChatMessage)
            .where(ChatMessage.session_id == session_id)
        )
        or 0
    )
    items = list(
        session.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.created_at, ChatMessage.id)
            .limit(limit)
            .offset(offset)
        )
    )
    return ChatMessagePage(
        items=[ChatMessageRead.model_validate(item, from_attributes=True) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.delete("/chat/sessions/{session_id}", response_model=ChatDeleteResponse)
def delete_chat_session(
    session_id: UUID,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ChatDeleteResponse:
    chat_session = _session_for_user(session, session_id, user.id)
    if chat_session is None:
        raise AppException(404, "chat_session_not_found", "Chat session was not found.")
    session.delete(chat_session)
    session.commit()
    return ChatDeleteResponse(deleted=True)


@router.post(
    "/repositories/{repository_id}/explain",
    response_model=ChatAnswer,
)
async def explain_repository_target(
    repository_id: UUID,
    payload: ExplainRequest,
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ChatAnswer:
    get_authorized_repository(session, repository_id, user.id)
    target_is_file = payload.kind == "file"
    query = f"Explain the {payload.kind} {payload.target} and how it works in this repository."
    result = await _answer(
        request=request,
        session=session,
        repository_id=repository_id,
        question=query,
        level=payload.level,
        history=[],
        purpose="explanation",
        file_path=payload.target if target_is_file else None,
    )
    return _answer_schema(result)


@router.post(
    "/repositories/{repository_id}/architecture",
    response_model=ChatAnswer,
)
async def explain_repository_architecture(
    repository_id: UUID,
    payload: ArchitectureRequest,
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
) -> ChatAnswer:
    get_authorized_repository(session, repository_id, user.id)
    result = await _answer(
        request=request,
        session=session,
        repository_id=repository_id,
        question="Describe this repository's architecture using only the supplied evidence.",
        level=payload.level,
        history=[],
        purpose="architecture",
        retrieval_queries=(
            "application entry points and startup modules",
            "API routes, services, and models and how they connect",
            "database access, external integrations, and dependency configuration",
        ),
    )
    return _answer_schema(result)
