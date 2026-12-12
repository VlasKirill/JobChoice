import json
import uuid
from pathlib import Path
from urllib.parse import urlencode

from django.db import transaction
from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from .engine import evaluate
from .models import Attempt

BASE = Path(__file__).parent
TRACKS = {
    "main": ("IT-профессии", "questions_data.json"),
    "ai": ("Профессии в ИИ", "ai_questions.json"),
}
MARKETS = {"ru": "Рынок России", "us": "Мировой рынок · США", "remote": "Мировой рынок · удалённые проекты"}
FOCUS = {"all": "Полная карточка", "skills": "Что освоить и попробовать", "jobs": "Оплата и первая работа", "growth": "Карьерный рост"}
GRADES = {"intern": "Intern", "junior": "Junior", "middle": "Middle", "senior": "Senior"}


def read_json(name):
    return json.loads((BASE / name).read_text(encoding="utf-8"))


def bank_for(track):
    if track not in TRACKS:
        raise Http404("Неизвестный трек")
    return read_json(TRACKS[track][1])


def context(request):
    market = request.GET.get("market", "ru")
    if market not in MARKETS:
        raise Http404("Неизвестный рынок")
    focus = request.GET.get("focus", "all")
    if focus not in FOCUS:
        raise Http404("Неизвестный критерий")
    return {"market": market, "markets": MARKETS, "focus": focus, "criteria": FOCUS}


def cards(bank, roles, market):
    catalog = read_json("catalog.json")
    salaries = read_json("salaries.json")[market]
    for role in roles:
        details = catalog["roles"][role]
        metrics = catalog["metrics"][market].get(role, [])
        salary = salaries.get(role, {})
        related_salary = salaries.get("trainer_label") if role in {"trainer", "label"} else None
        search = None
        if market == "ru":
            search = "https://hh.ru/search/vacancy?" + urlencode({"area": 113, "text": details["query"], "experience": "noExperience"})
        elif market == "us":
            search = "https://www.indeed.com/jobs?" + urlencode({"q": details["query"] + " entry level", "l": "United States"})
        yield {
            **details,
            "id": role,
            "title": bank["directions"][role],
            "metrics": metrics,
            "salary": salary,
            "salary_rows": list(salary_rows(salary)),
            "related_salary": related_salary,
            "related_salary_rows": list(salary_rows(related_salary)) if related_salary else [],
            "search": search,
        }


def salary_rows(series):
    for key, label in GRADES.items():
        grade = series.get("grades", {}).get(key, {})
        median = grade.get("median")
        yield {
            "label": label,
            "amount": f"{median:,}".replace(",", "\u00a0") if median is not None else None,
            "sample": grade.get("n"),
        }


@require_GET
def quiz_home(request):
    ctx = context(request)
    tracks = []
    for key, (name, _) in TRACKS.items():
        bank = bank_for(key)
        tracks.append({"key": key, "name": name, "count": len(bank["questions"]), "roles": len(bank["directions"])})
    return render(request, "quiz/home.html", {**ctx, "tracks": tracks})


@require_GET
def get_questions_api(request):
    return JsonResponse(bank_for(request.GET.get("track", "main")))


@require_GET
def catalog_view(request, track):
    ctx = context(request)
    bank = bank_for(track)
    return render(request, "quiz/catalog.html", {**ctx, "track": track, "name": TRACKS[track][0],
                  "cards": list(cards(bank, bank["directions"], ctx["market"]))})


@require_http_methods(["GET", "POST"])
def play(request, track):
    ctx = context(request)
    bank = bank_for(track)
    questions = bank["questions"]
    path = reverse("play", args=[track])
    filters = {"market": ctx["market"], "focus": ctx["focus"]}

    def step_url(step=None):
        params = filters if step is None else {**filters, "question": step + 1}
        return path + "?" + urlencode(params)

    if not request.session.session_key:
        request.session.create()
    with transaction.atomic():
        attempt, _ = Attempt.objects.select_for_update().get_or_create(session_key=request.session.session_key, track=track)
        answered = len(attempt.answers)
        step = answered
        if "question" in request.GET:
            try:
                step = int(request.GET["question"]) - 1
            except ValueError:
                return redirect(step_url())
            if not 0 <= step < min(answered, len(questions)):
                return redirect(step_url())

        editing = step < answered
        if request.method == "POST":
            if request.POST.get("run") != str(attempt.run) or request.POST.get("step") != str(step):
                return redirect(step_url())
            action = request.POST.get("action")
            target = step_url()
            if action == "restart" and not editing:
                attempt.run = uuid.uuid4()
                attempt.answers = []
                attempt.preference = ""
            elif step < len(questions) and action == ("edit" if editing else "answer"):
                choices = questions[step]["answers"]
                choice = request.POST.get("choice")
                if choice not in {str(i) for i in range(len(choices))}:
                    return HttpResponseBadRequest("Выберите один из предложенных ответов.")
                choice = int(choice)
                if editing:
                    if attempt.answers[step] != choice:
                        attempt.answers[step] = choice
                        attempt.preference = ""
                        attempt.run = uuid.uuid4()
                    if answered < len(questions) and step + 1 < answered:
                        target = step_url(step + 1)
                else:
                    attempt.answers.append(choice)
            elif step == len(questions) and action == "prefer" and not attempt.preference:
                mode, leaders, _ = evaluate(bank, attempt.answers)
                choice = request.POST.get("choice")
                if mode != "compare" or choice not in [*leaders, "skip"]:
                    return HttpResponseBadRequest("Выберите одну из предложенных задач.")
                attempt.preference = choice
            else:
                return HttpResponseBadRequest("Действие недоступно.")
            attempt.save()
            return redirect(target)
    ctx.update(
        track=track,
        name=TRACKS[track][0],
        attempt=attempt,
        step=step,
        total=len(questions),
        answered=answered,
        previous_url=step_url(step - 1) if step else "",
    )
    if step < len(questions):
        return render(request, "quiz/question.html", {
            **ctx,
            "question": questions[step],
            "editing": editing,
            "saved_choice": attempt.answers[step] if editing else None,
        })
    mode, leaders, evidence = evaluate(bank, attempt.answers)
    if attempt.preference in leaders:
        mode, leaders = "winner", [attempt.preference]
    selected = list(cards(bank, leaders or bank["directions"], ctx["market"]))
    for card in selected:
        card["reasons"] = evidence[card["id"]]
    return render(request, "quiz/result.html", {**ctx, "mode": mode, "cards": selected})
