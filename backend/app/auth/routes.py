"""Evaluation token route implementing the mandatory POST /api/eval/token contract."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.schemas import EvalTokenRequest, EvalTokenResponse
from app.auth.service import UnsupportedCityError, create_eval_identity
from app.config import Settings
from app.db import get_db_session

router = APIRouter(prefix="/api/eval", tags=["auth"])


@router.post("/token", response_model=EvalTokenResponse, status_code=200)
async def issue_eval_token(
    payload: EvalTokenRequest,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> EvalTokenResponse:
    """Create a fresh evaluation user, profile, and session and return its raw bearer token."""
    settings: Settings = request.app.state.settings
    budget_inr = (
        payload.budget if "budget" in payload.model_fields_set else settings.default_eval_budget_inr
    )

    try:
        _, raw_token = await create_eval_identity(
            session,
            diet=payload.diet,
            allergens=payload.allergens,
            city=payload.city,
            budget_inr=budget_inr,
            ttl_seconds=settings.eval_token_ttl_seconds,
        )
    except UnsupportedCityError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    response.headers["Cache-Control"] = "no-store"
    return EvalTokenResponse(token=raw_token)
