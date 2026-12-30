# Файл: oracle_server/app/api/router.py
from fastapi import APIRouter
from app.api.endpoints_box import router as box_router
from app.api.endpoints_control import router as control_router
from app.api.endpoints_mcp import router as mcp_router

api_router = APIRouter()
api_router.include_router(box_router)
api_router.include_router(control_router)
api_router.include_router(mcp_router)
