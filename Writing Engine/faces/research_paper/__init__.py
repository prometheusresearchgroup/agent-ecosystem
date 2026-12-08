"""Research Paper face — academic formatting variant of article."""
from faces import BaseFace, register_face


class ResearchPaperFace(BaseFace):
    project_type = "research_paper"
    pipeline_stages = [
        "created", "instruction_set",
        "outline_draft", "outline_approved",
        "writing", "draft_complete",
        "auditing", "editing", "edit_approved",
        "final_sweep", "publishing", "complete",
    ]

    def get_available_actions(self, current_stage: str) -> list[str]:
        actions = {
            "created": ["set_instructions"],
            "instruction_set": ["generate_outline"],
            "outline_draft": ["approve_outline", "revise_outline"],
            "outline_approved": ["write_draft"],
            "draft_complete": ["audit"],
            "auditing": ["edit"],
            "editing": ["approve_edits"],
            "edit_approved": ["final_sweep"],
            "final_sweep": ["publish"],
        }
        return actions.get(current_stage, [])


register_face("research_paper", ResearchPaperFace())
