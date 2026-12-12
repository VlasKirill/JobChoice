from django.test import TestCase
from django.urls import reverse

from .models import Attempt
from .views import bank_for


class QuizFlowTests(TestCase):
    def test_salary_grades_use_the_selected_market(self):
        url = reverse("catalog", args=["main"])
        for market, amount, unit in (("ru", "66\u00a0000", "₽/мес."), ("us", "77\u00a0000", "USD/год")):
            response = self.client.get(url, {"market": market, "focus": "jobs"})
            backend = response.context["cards"][0]
            self.assertEqual([row["label"] for row in backend["salary_rows"]], ["Intern", "Junior", "Middle", "Senior"])
            self.assertEqual(backend["salary_rows"][0]["amount"], amount)
            self.assertContains(response, unit)
        response = self.client.get(url, {"market": "remote", "focus": "jobs"})
        self.assertTrue(all(row["amount"] is None for row in response.context["cards"][0]["salary_rows"]))
        self.assertContains(response, "Нет данных")

    def test_shared_ai_salary_is_labelled_as_a_separate_benchmark(self):
        response = self.client.get(reverse("catalog", args=["ai"]), {"market": "us", "focus": "jobs"})
        annotator = next(card for card in response.context["cards"] if card["id"] == "label")
        self.assertTrue(all(row["amount"] is None for row in annotator["salary_rows"]))
        self.assertEqual(annotator["related_salary_rows"][0]["amount"], "58\u00a0000")
        self.assertContains(response, "Общая статистика по разметке и обучению ИИ")

    def test_both_tracks_and_market_switch(self):
        for track in ("main", "ai"):
            url = reverse("play", args=[track])
            bank = bank_for(track)
            start = self.client.get(url)
            run = str(start.context["attempt"].run)
            for step, question in enumerate(bank["questions"]):
                data = {"action": "answer", "step": step, "run": run, "choice": len(question["answers"]) - 1}
                self.assertEqual(self.client.post(url, data).status_code, 302)
                self.assertEqual(self.client.post(url, data).status_code, 302)
                self.assertEqual(self.client.get(url).context["step"], step + 1)
            for market in ("us", "ru", "remote"):
                result = self.client.get(url, {"market": market})
                self.assertEqual(result.context["mode"], "explore")
                self.assertEqual(len(result.context["cards"]), len(bank["directions"]))
            self.assertEqual(self.client.get(reverse("get_questions_api"), {"track": track}).json(), bank)

    def test_editing_an_earlier_answer_preserves_progress(self):
        for track in ("main", "ai"):
            with self.subTest(track=track):
                url = reverse("play", args=[track])
                filters = "?market=us&focus=jobs"
                page = self.client.get(url + filters)
                self.assertEqual(page.context["previous_url"], "")
                run = str(page.context["attempt"].run)
                for step in (0, 1, 2):
                    response = self.client.post(url + filters, {
                        "run": run, "step": step, "action": "answer", "choice": 0,
                    })
                    self.assertRedirects(response, url + filters, fetch_redirect_response=False)

                page = self.client.get(url + filters)
                self.assertRedirects(self.client.get(url + filters + "&question=9"), url + filters)
                for step in (2, 1, 0):
                    page = self.client.get(page.context["previous_url"])
                    self.assertEqual(page.context["step"], step)
                    self.assertEqual(page.context["answered"], 3)
                    self.assertContains(page, 'name="choice" value="0" checked')

                first_question = url + filters + "&question=1"
                data = {"run": run, "step": 0, "action": "edit", "choice": 1}
                self.assertEqual(self.client.post(first_question, {**data, "choice": "-1"}).status_code, 400)
                response = self.client.post(first_question, data, follow=True)
                self.assertEqual(response.context["step"], 1)
                self.assertEqual(response.context["attempt"].answers, [1, 0, 0])
                self.assertEqual(response.context["market"], "us")
                self.assertEqual(response.context["focus"], "jobs")
                self.assertRedirects(self.client.post(first_question, {**data, "choice": 0}), url + filters)
                self.assertEqual(self.client.get(url + filters).context["attempt"].answers, [1, 0, 0])

    def test_editing_a_completed_quiz_recalculates_its_result(self):
        track = "ai"
        url = reverse("play", args=[track])
        attempt = self.client.get(url).context["attempt"]
        questions = bank_for(track)["questions"]
        remaining = {"ml": 2, "prompt": 1}
        ml_step = None
        for step, question in enumerate(questions):
            choice = len(question["answers"]) - 1
            for index, option in enumerate(question["answers"]):
                role = next(iter(option["scores"]), None)
                if remaining.get(role, 0):
                    remaining[role] -= 1
                    choice = index
                    if role == "ml":
                        ml_step = step
                    break
            attempt.answers.append(choice)
        self.assertEqual(remaining, {"ml": 0, "prompt": 0})
        attempt.save()
        result = self.client.post(url, {
            "run": str(attempt.run), "step": len(questions), "action": "prefer", "choice": "ml",
        }, follow=True)
        self.assertEqual(result.context["mode"], "winner")
        self.assertContains(result, "Изменить ответы")
        edit_url = result.context["previous_url"]
        page = self.client.get(edit_url)
        self.assertEqual(page.context["step"], len(questions) - 1)
        while page.context["step"] > ml_step:
            edit_url = page.context["previous_url"]
            page = self.client.get(edit_url)
        response = self.client.post(edit_url, {
            "run": str(attempt.run),
            "step": ml_step,
            "action": "edit",
            "choice": len(questions[ml_step]["answers"]) - 1,
        }, follow=True)
        self.assertEqual(response.context["mode"], "explore")
        self.assertEqual(response.context["attempt"].preference, "")
        self.assertEqual(response.context["answered"], len(questions))

    def test_tiebreak_and_restart(self):
        url = reverse("play", args=["ai"])
        attempt = self.client.get(url).context["attempt"]
        bank = bank_for("ai")
        target_counts = {"ml": 2, "prompt": 2}
        for q in bank["questions"]:
            choice = len(q["answers"]) - 1
            for i, option in enumerate(q["answers"]):
                role = next(iter(option["scores"]), None)
                if target_counts.get(role, 0):
                    target_counts[role] -= 1
                    choice = i
                    break
            attempt.answers.append(choice)
        attempt.save()
        self.assertEqual(self.client.get(url).context["mode"], "compare")
        data = {"run": str(attempt.run), "step": len(attempt.answers), "action": "prefer", "choice": "ml"}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(self.client.get(url).context["cards"][0]["id"], "ml")
        self.assertEqual(self.client.get(url).context["mode"], "winner")
        self.client.post(url, {**data, "action": "restart"})
        self.client.post(url, data)
        self.assertEqual(self.client.get(url).context["step"], 0)

    def test_invalid_answer_and_track_isolation(self):
        url = reverse("play", args=["ai"])
        attempt = self.client.get(url).context["attempt"]
        self.assertEqual(self.client.post(url, {"action": "answer", "step": 0, "run": str(attempt.run),
                                                "choice": "-1"}).status_code, 400)
        self.assertFalse(Attempt.objects.get(pk=attempt.pk).answers)
        self.assertEqual(self.client.get("/quiz/main/").context["step"], 0)
        self.assertEqual(self.client.get("/quiz/unknown/").status_code, 404)
