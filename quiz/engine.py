"""Подсчёт по матрице версии 1. Каждая роль встречается в шести вопросах."""


def evaluate(bank, answers):
    scores = dict.fromkeys(bank["directions"], 0)
    evidence = {role: [] for role in scores}
    for question, index in zip(bank["questions"], answers):
        answer = question["answers"][index]
        for role, weight in answer["scores"].items():
            scores[role] += weight
            evidence[role].append(answer["text"])

    top = max(scores.values())
    if top < 4:
        return "explore", [], evidence
    leaders = [role for role, score in scores.items() if score > 0 and top - score <= 2]
    return ("winner" if len(leaders) == 1 else "compare"), leaders, evidence
