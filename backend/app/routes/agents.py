from datetime import datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.schemas.agent import AgentCreate, AgentListItem, AgentOut, AgentUpdate
from app.utils.auth_deps import require_own_agent
from app.services.agent_service import (
    create_agent, get_all_agents, get_agent,
    update_agent, delete_agent
)
from app.database import get_db

from app.models import Agent  # כדי לעבוד ישירות מול הטבלה

router = APIRouter()


@router.post("/", response_model=AgentOut, status_code=201)
def create_agent_route(agent: AgentCreate, db: Session = Depends(get_db)):
    return create_agent(agent, db)


# ציבורי (בחירת סוכן בצ'אט): מזהה ושם בלבד
@router.get("/", response_model=list[AgentListItem])
def get_agents_route(db: Session = Depends(get_db)):
    return get_all_agents(db)


# חייב להירשם לפני /{agent_id}, אחרת הנתיב הפרמטרי תופס אותו
@router.get("/health")
def health_check():
    print ("health check")
    return {"status": "ok"}


@router.get("/{agent_id}", response_model=AgentOut)
def get_agent_route(agent_id: str = Depends(require_own_agent), db: Session = Depends(get_db)):
    return get_agent(agent_id, db)


@router.put("/{agent_id}", response_model=AgentOut)
def update_agent_route(
        updates: AgentUpdate,
        agent_id: str = Depends(require_own_agent),
        db: Session = Depends(get_db),
):
    return update_agent(agent_id, updates, db)


@router.delete("/{agent_id}", status_code=204)
def delete_agent_route(agent_id: str = Depends(require_own_agent), db: Session = Depends(get_db)):
    delete_agent(agent_id, db)
    return



@router.get("/{agent_id}/telegram-link")
def get_agent_telegram_link(agent_id: UUID, db: Session = Depends(get_db)):
    agent = db.query(Agent).filter(Agent.id == str(agent_id)).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")

    link = f"https://t.me/InvestMateAI_bot?start={agent_id}"
    return {"agent_id": str(agent_id), "telegram_link": link}


# ===== לינק לפי שם =====
@router.get("/by-name/{agent_name}/telegram-link")
def get_agents_by_name_telegram_links(agent_name: str, db: Session = Depends(get_db)):
    """
    מחזיר לינקים לכל הסוכנים ששמם מתאים ל-agent_name (חיפוש case-insensitive)
    """
    agents = db.query(Agent).filter(Agent.full_name.ilike(f"%{agent_name}%")).all()

    if not agents:
        raise HTTPException(status_code=404, detail="No agents found with that name")

    results = []
    for agent in agents:
        link = f"https://t.me/InvestMateAI_bot?start={agent.id}"
        results.append({
            "agent_id": str(agent.id),
            "full_name": agent.full_name,
            "telegram_link": link
        })

    return {"count": len(results), "agents": results}
