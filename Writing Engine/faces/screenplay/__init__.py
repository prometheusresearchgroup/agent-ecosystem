"""Screenplay face — episodes, screenplay, shots, storyboard, video prompts."""
from faces import BaseFace, register_face


class ScreenplayFace(BaseFace):
    project_type = "screenplay"
    pipeline_stages = [
        "created", "ingesting", "analyzed",
        "instruction_set",
        "outline_draft", "outline_approved",
        "episodic", "episodes_approved",
        "screenplay", "screenplay_approved",
        "shotplan", "storyboard", "videoprompts",
        "complete",
    ]

    def get_available_actions(self, current_stage: str) -> list[str]:
        actions = {
            "created": ["ingest"],
            "analyzed": ["set_instructions"],
            "instruction_set": ["generate_outline"],
            "outline_draft": ["approve_outline"],
            "outline_approved": ["generate_episodes"],
            "episodic": ["approve_episodes"],
            "episodes_approved": ["generate_screenplay"],
            "screenplay": ["approve_screenplay"],
            "screenplay_approved": ["generate_shots"],
            "shotplan": ["generate_storyboard"],
            "storyboard": ["generate_videoprompts"],
        }
        return actions.get(current_stage, [])


register_face("screenplay", ScreenplayFace())
