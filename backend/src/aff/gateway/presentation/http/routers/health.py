from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(tags=["health"])


class HealthView(BaseModel):
    status: Literal["ok"] = "ok"


@router.get("/health")
async def health() -> HealthView:
    return HealthView()
