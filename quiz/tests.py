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
