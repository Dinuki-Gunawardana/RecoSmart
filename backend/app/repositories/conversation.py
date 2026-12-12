"""PostgreSQL repository for persistent multi-turn conversations and turns."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.conversation import Conversation, ConversationTurn


class ConversationNotFoundError(LookupError):
    """Raised when a requested conversation_id does not exist."""


class ConversationRepository:
    """Async repository managing isolated Conversation and ConversationTurn records."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_conversation(self) -> Conversation:
        """Create and flush a new empty conversation."""
        conv = Conversation(
            active_constraints_json={},
            last_recommended_config_ids_json=[],
            last_comparison_json=None,
            pending_clarification=False,
        )
        self.session.add(conv)
        await self.session.flush()
        return conv

    async def get_conversation(
        self,
        conversation_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> Conversation:
        """Load one conversation and its ordered turns, or raise ConversationNotFoundError."""
        stmt = (
            select(Conversation)
            .options(selectinload(Conversation.turns))
            .where(Conversation.id == conversation_id)
        )
        if for_update:
            stmt = stmt.with_for_update()
        conv = (await self.session.execute(stmt)).scalar_one_or_none()
        if conv is None:
            raise ConversationNotFoundError(
                f"Conversation '{conversation_id}' was not found."
            )
        return conv

    async def list_conversations(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[Conversation, int]], int]:
        """List conversations in reverse chronological order with turn counts."""
        total = int(
            (
                await self.session.execute(
                    select(func.count()).select_from(Conversation)
                )
            ).scalar_one()
        )
        stmt = (
            select(
                Conversation,
                func.count(ConversationTurn.id).label("turn_count"),
            )
            .outerjoin(
                ConversationTurn,
                ConversationTurn.conversation_id == Conversation.id,
            )
            .group_by(Conversation.id)
            .order_by(Conversation.updated_at.desc(), Conversation.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self.session.execute(stmt)).all()
        return [(row[0], int(row[1])) for row in rows], total

    async def delete_conversation(self, conversation_id: uuid.UUID) -> None:
        """Delete one conversation and cascade-delete its turns."""
        conv = await self.get_conversation(conversation_id, for_update=True)
        await self.session.delete(conv)
        await self.session.flush()

    async def find_turns_by_request_id(
        self,
        conversation_id: uuid.UUID,
        request_id: str,
    ) -> tuple[ConversationTurn | None, ConversationTurn | None]:
        """Return existing (user_turn, assistant_turn) for an idempotent request_id."""
        stmt = select(ConversationTurn).where(
            ConversationTurn.conversation_id == conversation_id,
            ConversationTurn.request_id == request_id,
        )
        turns = (await self.session.execute(stmt)).scalars().all()
        user_turn = next((t for t in turns if t.role == "user"), None)
        assistant_turn = next((t for t in turns if t.role == "assistant"), None)
        return user_turn, assistant_turn

    async def record_turn_pair(
        self,
        conversation: Conversation,
        *,
        user_content: str,
        assistant_content: str,
        request_id: str | None,
        response_mode: str,
        active_constraints_json: dict[str, Any],
        recommended_config_ids: list[str],
        comparison_json: dict[str, Any] | None,
        pending_clarification: bool,
    ) -> None:
        """Atomically append user + assistant turns and update conversation state."""
        max_idx_res = await self.session.execute(
            select(func.coalesce(func.max(ConversationTurn.turn_index), -1)).where(
                ConversationTurn.conversation_id == conversation.id
            )
        )
        next_idx = int(max_idx_res.scalar_one()) + 1

        user_turn = ConversationTurn(
            conversation_id=conversation.id,
            turn_index=next_idx,
            role="user",
            content=user_content,
            request_id=request_id,
            response_mode=None,
            constraints_json=active_constraints_json,
            recommended_config_ids_json=[],
        )
        assistant_turn = ConversationTurn(
            conversation_id=conversation.id,
            turn_index=next_idx + 1,
            role="assistant",
            content=assistant_content,
            request_id=request_id,
            response_mode=response_mode,
            constraints_json=active_constraints_json,
            recommended_config_ids_json=recommended_config_ids,
        )
        self.session.add_all([user_turn, assistant_turn])

        conversation.active_constraints_json = active_constraints_json
        if recommended_config_ids:
            conversation.last_recommended_config_ids_json = recommended_config_ids
        conversation.last_comparison_json = comparison_json
        conversation.pending_clarification = pending_clarification
        await self.session.flush()
