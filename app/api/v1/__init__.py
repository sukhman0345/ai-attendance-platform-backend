from fastapi import APIRouter, Depends

from app.api.deps import get_actor
from app.api.v1.endpoints import (
    analytics, attendance, auth, chat, classes, exams, feedback, fees, notifications, students, teachers, users,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)  # sign-in itself is public; /auth/me checks the token
# Everything else requires a signed-in user, read-only endpoints included.
for module in (users, chat, students, teachers, classes, attendance, fees, exams, analytics, notifications, feedback):
    api_router.include_router(module.router, dependencies=[Depends(get_actor)])
