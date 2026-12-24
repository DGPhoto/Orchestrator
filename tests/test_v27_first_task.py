"""V27 (after V28): the "New task" screen of section 5 of the beginner guides is the product's own output.

The project of the guides is created with the real wizard and the task is added with the real menu, with the
answers read from the guides. Programs are fake and everything is in a temporary folder (WizardCase).
"""
import json
import re
import unittest

from test_v06_wizard import WizardCase  # noqa: I001  (sets up the test environment first)
from test_v04_menu import Keys
from test_v27_setup_steps import guide_sections, screen
from orchestrator.ui import commands

FIRST_LINE = 'Choose a number and press Enter: 6'
# The questions of the screen, in order: what follows them on the line is what the reader typed.
QUESTIONS = ('Choose a number and press Enter:', 'Title (', 'What should be done?', '  Point 1:', '  Point 2:',
             'Which files or folders may be changed?', 'Choose a number from 1 to 3', 'Save this task?')


def typed_answers(lines):
    """What the reader types in the screen of the guide, one answer for each question."""
    answers = []
    for question in QUESTIONS:
        found = [line for line in lines if line.startswith(question)]
        if len(found) != 1:
            raise AssertionError(f'expected one line starting with "{question}", found {len(found)}')
        # The answer follows the last ": " (examples and choices inside the question come before it).
        answers.append(re.split(r':(?: |$)', found[0])[-1])
    return answers


class FirstTask(WizardCase):
    def setUp(self):
        super().setUp()
        # Section 4: local folder (created after a yes), suggested choices, no first task in the wizard.
        code = self.orch_default('new-project', stdin=Keys('My first project', '2', '', 'y', '', '', '', '', '',
                                                           'y', 'n'))
        self.assertEqual(code, 0, self.text)
        self.plan_file = self.engine_instances / 'my-first-project' / 'plan.json'
        self.empty_plan = self.plan_file.read_text(encoding='utf-8')

    def tasks(self):
        return json.loads(self.plan_file.read_text(encoding='utf-8'))['tasks']

    def output(self):
        return [line.rstrip() for line in self.text.splitlines()]

    def test_the_screen_is_exactly_what_the_menu_prints(self):
        for lang, found in guide_sections().items():
            with self.subTest(lang=lang):
                self.plan_file.write_text(self.empty_plan, encoding='utf-8')
                lines = screen(found['first-task'], FIRST_LINE)
                self.assertEqual(self.orch_default('menu', stdin=Keys(*typed_answers(lines), '0')), 0)
                printed = self.output()
                start = printed.index(FIRST_LINE)
                # Every line, in the same order, with nothing left out.
                self.assertEqual(printed[start:start + len(lines)], lines)
                self.assertEqual([t['title'] for t in self.tasks()], ['Say hello'])

    def test_ork_task_add_asks_the_same_questions(self):
        for lang, found in guide_sections().items():
            with self.subTest(lang=lang):
                self.plan_file.write_text(self.empty_plan, encoding='utf-8')
                lines = screen(found['first-task'], FIRST_LINE)
                self.assertEqual(self.orch_default('task', 'add', stdin=Keys(*typed_answers(lines)[1:])), 0)
                # Without the choice in the menu, the empty line and the title of the menu entry.
                self.assertEqual(self.output(), lines[3:])

    def test_the_last_question_does_what_the_guides_say(self):
        said = {'en': 'At the last question, Enter alone also saves the task; type `n` to throw it away.',
                'it': "All'ultima domanda anche il solo Invio salva il task; scrivi `n` per scartarlo."}
        for lang, found in guide_sections().items():
            self.assertIn(said[lang], ' '.join(found['first-task'].split()), lang)
            answers = typed_answers(screen(found['first-task'], FIRST_LINE))[1:-1]
            for last, saved in (('', 1), ('n', 0)):
                with self.subTest(lang=lang, last=last):
                    self.plan_file.write_text(self.empty_plan, encoding='utf-8')
                    self.assertEqual(self.orch_default('task', 'add', stdin=Keys(*answers, last)), 0)
                    self.assertEqual(len(self.tasks()), saved)

    def test_starting_without_tasks_is_explained(self):
        self.assertEqual(self.orch_default('start'), 0)
        self.assertIn(commands.NO_TASKS, self.text)
        for lang, found in guide_sections().items():
            self.assertIn(f'**"{commands.NO_TASKS}"**', found['problems'], lang)


if __name__ == '__main__':
    unittest.main()
