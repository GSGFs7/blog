from ninja import Router

from .media import router as media_router

router = Router()
router.add_router("", media_router)
