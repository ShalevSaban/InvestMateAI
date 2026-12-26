from fastapi import APIRouter, Depends, Body, HTTPException
from sqlalchemy.orm import Session
from app.database import get_db
from app.services.chat_service import process_chat_question
from app.services.cache_service import CacheService
from app.services.conversation_cache import ConversationCache
from app.utils.auth_deps import require_own_agent

router = APIRouter(prefix="/gpt", tags=["GPT"])

from typing import Optional
from uuid import UUID


@router.post("/chat")
@router.post("/chat/")
def chat_with_gpt(
        question: str = Body(..., embed=True),
        agent_id: Optional[UUID] = Body(None, embed=True),
        db: Session = Depends(get_db),
):
    return process_chat_question(question, db, agent_id)


@router.get("/cache/stats")
def get_cache_stats():
    """Returns cache statistics"""
    return CacheService.get_cache_stats()


@router.get("/conversations/{agent_id}")
def get_agent_conversations(
        agent_id: str = Depends(require_own_agent),
        limit: int = 10,
):
    """Get conversation history for agent"""
    conversations = ConversationCache.get_agent_conversations(agent_id, limit)
    return {
        "agent_id": agent_id,
        "count": len(conversations),
        "conversations": conversations
    }


@router.delete("/conversations/{agent_id}")
def delete_agent_conversations(agent_id: str = Depends(require_own_agent)):
    """Delete all conversations for agent"""
    deleted = ConversationCache.delete_agent_data(agent_id)
    if deleted is None:
        raise HTTPException(status_code=503, detail="Conversation history is unavailable, nothing was confirmed deleted")
    return {"message": f"Deleted {deleted} conversations"}
