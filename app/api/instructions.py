"""Authenticated instruction previews; no execution side effects."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_gateway
from app.core.config import Settings, get_settings
from app.core.security import get_current_user
from app.llm.gateway import LLMGateway
from app.planner.instruction_cleanup import clean_instruction
from app.schemas.instruction import InstructionCleanupRequest, InstructionCleanupResponse

router = APIRouter(prefix='/api/v1/instructions', tags=['Instruction cleanup'])


@router.post('/clean', response_model=InstructionCleanupResponse)
async def preview_clean_instruction(payload: InstructionCleanupRequest,
        user_id: str = Depends(get_current_user), db: Session = Depends(get_db),
        gateway: LLMGateway = Depends(get_gateway), settings: Settings = Depends(get_settings)):
    """Rewrite dictation for review. Does not create, approve or execute a task."""
    return await clean_instruction(db, user_id=user_id, payload=payload, gateway=gateway, settings=settings)
