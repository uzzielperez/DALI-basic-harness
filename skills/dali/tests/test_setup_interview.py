"""The setup prompt and interview stay in step across install, docs and agent."""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]


class SetupInterview(unittest.TestCase):
    def test_setup_md_embeds_prompt_verbatim(self):
        prompt = (ROOT / "install/SETUP_PROMPT.txt").read_text()
        self.assertIn(prompt, (ROOT / "docs/SETUP.md").read_text())

    def test_prompt_points_to_installed_interview(self):
        self.assertIn(".dali/SETUP_INTERVIEW.md", (ROOT / "install/SETUP_PROMPT.txt").read_text())
        self.assertIn("SETUP_INTERVIEW.md' '$WORKSPACE/.dali/SETUP_INTERVIEW.md'",
                      (ROOT / "install/install.sh").read_text())

    def test_interview_has_four_questions_and_go_gate(self):
        text = (ROOT / "skills/dali/SETUP_INTERVIEW.md").read_text()
        for q in ("**Q1. Mode.**", "**Q2. Your pipeline.**", "**Q3. Slices and blinding.**",
                  "**Q4. How to track the DAG and its results.**", "## After \"go\""):
            self.assertIn(q, text)

    def test_skill_and_agent_run_the_interview(self):
        self.assertIn("SETUP_INTERVIEW.md", (ROOT / "skills/dali/SKILL.md").read_text())
        self.assertIn(".dali/SETUP_INTERVIEW.md", (ROOT / "install/dali-agent.md").read_text())


if __name__ == "__main__":
    unittest.main()
