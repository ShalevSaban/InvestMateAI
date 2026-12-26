from datetime import datetime
from sqlalchemy.orm import Session
from typing import Optional
from uuid import UUID

# Updated import
from app.services.cache_service import CacheService
from app.services.gpt_service import (
    GPTService,
    detect_language,
    build_response_message,
    criteria_extraction_failed,
)
from app.services.property_service import search_properties_by_criteria
from app.models import Agent
from app.schemas.property import PropertyOut
from app.services.conversation_cache import ConversationCache
from uuid import uuid4


def _extraction_error_response(lang: str) -> dict:
    """
    Honest reply for when we could not interpret the question.
    Returns empty results - better than returning every property and looking fine.
    """
    message = (
        "מצטערים, לא הצלחנו לנתח את השאלה כרגע. נסו שוב בעוד רגע."
        if lang == "he"
        else "Sorry, we couldn't analyze your question right now. Please try again in a moment."
    )
    return {
        "conversation_id": None,
        "message": message,
        "filters": {},
        "results": [],
        "error": "criteria_extraction_failed",
    }


def _agent_not_found_response(lang: str) -> dict:
    """
    The requested agent does not exist. Returns empty results: dropping the agent
    filter would show every agent's properties as if they were the selected one's.
    """
    message = (
        "הסוכן שנבחר לא נמצא. אנא בחרו סוכן אחר."
        if lang == "he"
        else "The selected agent was not found. Please choose another agent."
    )
    return {
        "conversation_id": None,
        "message": message,
        "filters": {},
        "results": [],
        "error": "agent_not_found",
    }


def process_chat_question(question: str, db: Session, agent_id: Optional[UUID] = None):
    question = question.strip()
    lang = detect_language(question)
    print("User ask question:\n", question)

    # agent_id=None means "search all agents"; any other value must name a real agent
    agent = None
    if agent_id is not None:
        agent = db.query(Agent).filter(Agent.id == str(agent_id)).first()
        if not agent:
            print(f"❌ Chat requested for unknown agent: {agent_id}")
            return _agent_not_found_response(lang)

    # Get criteria (already using Redis cache)
    criteria = CacheService.get_search_criteria(question)
    # A failure cached by an older build counts as a miss: retry the model, and a
    # success below overwrites the bad entry.
    from_cache = not criteria_extraction_failed(criteria)
    if not from_cache:
        criteria = GPTService.extract_search_criteria(question)

    if criteria_extraction_failed(criteria):
        print(f"❌ Criteria extraction failed: {criteria.get('_error', 'unparsable model output')}")
        return _extraction_error_response(lang)

    if not from_cache:
        CacheService.save_search_criteria(question, criteria)

    filters = {
        k: v for k, v in criteria.items()
        if k in {
            "city", "address", "min_price", "max_price", "min_rooms", "max_rooms",
            "min_floor", "max_floor", "floor", "property_type",
            "rental_estimate_max", "yield_percent", "description_filters"
        }
    }
    if agent:
        filters["agent_id"] = str(agent.id)

    properties = search_properties_by_criteria(filters, db)
    reply = build_response_message(criteria, properties, lang)
    print("response: ", reply)

    # Save to Redis instead of PostgreSQL
    conversation_id = str(uuid4())

    if agent:
        ConversationCache.save_message(str(agent.id), conversation_id, "user", question)
        # ConversationCache.save_message(str(agent.id), conversation_id, "assistant", reply)

        for prop in properties:
            ConversationCache.track_property_mention(str(agent.id), prop.address)

    return {
        "conversation_id": conversation_id,
        "message": reply,
        "filters": filters,
        "results": [PropertyOut.model_validate(p).model_dump() for p in properties],
        "source": "redis_cache"
    }
