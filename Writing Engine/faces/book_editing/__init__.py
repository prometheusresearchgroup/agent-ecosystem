"""Book Editing face — import manuscript, analyze, propose edits, approve, apply."""
from faces import BaseFace, register_face


class BookEditingFace(BaseFace):
    project_type = "book_editing"
    pipeline_stages = [
        "created", "ingesting", "analyzed",
        "proposing", "editing", "reviewing",
        "exporting", "complete",
    ]

    def get_available_actions(self, current_stage: str) -> list[str]:
        actions = {
            "created": ["ingest"],
            "analyzed": ["propose_edits"],
            "proposing": ["review_proposals"],
            "editing": ["approve_edits", "reject_edits"],
            "reviewing": ["export"],
            "exporting": ["finalize"],
        }
        return actions.get(current_stage, [])


register_face("book_editing", BookEditingFace())
