from fastapi import APIRouter

from app.api.v1 import auth, cloud_accounts, files, health, library_sync

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(library_sync.router)
api_router.include_router(cloud_accounts.router)
api_router.include_router(files.router)
