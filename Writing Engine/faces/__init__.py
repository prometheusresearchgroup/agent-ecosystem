"""
Writing Engine — Face Registry & Pipeline Dispatcher

Each "face" is a project type with its own pipeline stages.
The registry maps project_type to the appropriate pipeline handler.
"""
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger("we.faces")


class BaseFace:
    """Base class for all writing engine faces."""

    project_type: str = ""
    pipeline_stages: list[str] = []

    def get_next_stage(self, current_stage: str) -> Optional[str]:
        """Get the next pipeline stage after the current one."""
        try:
            idx = self.pipeline_stages.index(current_stage)
            if idx + 1 < len(self.pipeline_stages):
                return self.pipeline_stages[idx + 1]
        except ValueError:
            pass
        return None

    def get_available_actions(self, current_stage: str) -> list[str]:
        """Get available actions for the current pipeline stage."""
        return []


class FaceNotFoundError(Exception):
    pass


# Face registry
_FACE_REGISTRY = {}


def register_face(project_type: str, handler):
    _FACE_REGISTRY[project_type] = handler
    logger.debug("Registered face: %s", project_type)


def get_face(project_type: str):
    handler = _FACE_REGISTRY.get(project_type)
    if not handler:
        raise FaceNotFoundError(f"No face registered for: {project_type}")
    return handler


def list_faces() -> list[str]:
    return list(_FACE_REGISTRY.keys())
