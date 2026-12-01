import logging

from fastapi import APIRouter, Body, Depends, HTTPException

from auth import get_optional_user
from inflight import Coalescer
from models import User
from reading_service import generate_passage, get_passage_quiz
from schemas import PassageQuizRequest, PassageQuizResponse, PassageResponse

_QUIZ_FLIGHT = Coalescer()

router = APIRouter(tags=["passage"])
logger = logging.getLogger(__name__)

_UNAVAILABLE = "Impossible de générer le texte pour le moment. Veuillez réessayer."


@router.post("/generate-passage", response_model=PassageResponse)
def post_generate_passage(
  payload: PassageQuizRequest | None = Body(default=None),
  _user: User = Depends(get_optional_user)
) -> PassageResponse:
  try:
    return generate_passage(payload.level if payload else None)
  except Exception as error:
    logger.warning("Passage generation failed: %s", error)
    raise HTTPException(status_code=503, detail=_UNAVAILABLE) from error


@router.post("/generate-passage-quiz", response_model=PassageQuizResponse)
def post_generate_passage_quiz(
  payload: PassageQuizRequest | None = Body(default=None),
  _user: User = Depends(get_optional_user)
) -> PassageQuizResponse:
  try:
    from learner import current_learner
    level = payload.level if payload else None
    session_id = payload.session_id if payload else None
    # A second identical request within moments (double click, a retry racing the first) shares one generation.
    return _QUIZ_FLIGHT.run((level, session_id, current_learner()), lambda: get_passage_quiz(level, session_id))
  except Exception as error:
    logger.warning("Passage quiz generation failed: %s", error)
    raise HTTPException(status_code=503, detail=_UNAVAILABLE) from error
