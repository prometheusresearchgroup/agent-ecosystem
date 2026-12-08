"""Book Writing face — AI-generated books from source material + voice references."""
from faces import BaseFace, register_face


class BookWritingFace(BaseFace):
    project_type = "book_writing"
    pipeline_stages = [
        "created", "instruction_set",
        "outline_draft", "outline_approved",
        "chapter_drafting", "chapters_complete",
        "editing", "edit_approved",
        "compiling", "final_sweep",
        "publishing", "complete",
    ]

    def get_available_actions(self, current_stage: str) -> list[str]:
        actions = {
            "created": ["set_instructions"],
            "instruction_set": ["generate_outline"],
            "outline_draft": ["approve_outline", "revise_outline"],
            "outline_approved": ["draft_chapters"],
            "chapter_drafting": ["review_chapter", "draft_next"],
            "chapters_complete": ["edit"],
            "editing": ["approve_edits"],
            "edit_approved": ["compile"],
            "compiling": ["final_sweep"],
            "final_sweep": ["publish"],
        }
        return actions.get(current_stage, [])


register_face("book_writing", BookWritingFace())
