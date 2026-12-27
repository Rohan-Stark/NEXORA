from fastapi import APIRouter

from nexora_coordinator.api import cluster, health, invites, nodes, scheduler, tasks

router = APIRouter()
router.include_router(health.router)
router.include_router(cluster.router)
router.include_router(invites.router)
router.include_router(nodes.router)
router.include_router(tasks.router)
router.include_router(scheduler.router)
