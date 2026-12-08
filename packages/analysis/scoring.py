"""Ratios financiers et grille de score de la subvention (aucun chiffre ne vient du LLM)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

GRID_VERSION = "grille-subvention-v1"


@dataclass(frozen=True)
class AnalysisInput:
    organization: str
    revenue: Decimal | None
    net_income: Decimal | None
    total_equity: Decimal | None
    total_debt: Decimal | None
    quote_incl_tax: Decimal | None
    project_total_cost: Decimal | None
    requested_amount: Decimal | None
    own_contribution: Decimal | None
    employees: int | None
    activity_start: date | None


@dataclass(frozen=True)
class Criterion:
    key: str
    label: str
    value: Decimal | None
    display: str
    points: int
    max_points: int
    comment: str


@dataclass(frozen=True)
class ScoreCard:
    grid_version: str
    criteria: list[Criterion]
    score: int
    max_score: int
    recommendation: str
    strengths: list[str] = field(default_factory=list)
    concerns: list[str] = field(default_factory=list)


def _ratio(numerator: Decimal | None, denominator: Decimal | None) -> Decimal | None:
    if numerator is None or denominator is None or denominator == 0:
        return None
    return (numerator / denominator).quantize(Decimal("0.0001"), ROUND_HALF_UP)


def percent(value: Decimal) -> str:
    return f"{(value * 100).quantize(Decimal('0.1'), ROUND_HALF_UP)} %".replace(".", ",")


def years_between(start: date, end: date) -> Decimal:
    return (Decimal((end - start).days) / Decimal("365.25")).quantize(Decimal("0.1"), ROUND_HALF_UP)


def _band(value: Decimal | None, bands: list[tuple[bool, int, str]], missing: str) -> tuple[int, str]:
    if value is None:
        return 0, missing
    for condition, points, comment in bands:
        if condition:
            return points, comment
    return 0, ""


def score(data: AnalysisInput, today: date) -> ScoreCard:
    margin = _ratio(data.net_income, data.revenue)
    leverage = _ratio(data.total_debt, data.total_equity)
    weight = _ratio(data.quote_incl_tax, data.revenue)
    own = _ratio(data.own_contribution, data.project_total_cost)
    age = years_between(data.activity_start, today) if data.activity_start else None
    employees = Decimal(data.employees) if data.employees is not None else None
    quote_share = _ratio(data.quote_incl_tax, data.project_total_cost)
    missing = "Donnée manquante : critère non évalué."
    rows = []

    def add(key, label, value, display, max_points, bands):
        points, comment = _band(value, bands, missing)
        rows.append(Criterion(key, label, value, display if value is not None else "—", points, max_points, comment))

    add("net_margin", "Marge nette (résultat / chiffre d'affaires)", margin, margin is not None and percent(margin), 20, margin is not None and [
        (margin >= Decimal("0.10"), 20, "Rentabilité élevée."), (margin >= Decimal("0.05"), 15, "Rentabilité correcte."),
        (margin >= 0, 8, "Rentabilité faible."), (True, 0, "Entreprise déficitaire.")] or [])
    add("debt_to_equity", "Endettement (dettes / capitaux propres)", leverage, leverage is not None and f"{leverage:.2f}".replace(".", ","), 20, leverage is not None and [
        (leverage <= Decimal("0.5"), 20, "Endettement faible."), (leverage <= 1, 15, "Endettement maîtrisé."),
        (leverage <= 2, 8, "Endettement élevé."), (True, 0, "Endettement très élevé.")] or [])
    add("project_weight", "Poids du devis (devis TTC / chiffre d'affaires)", weight, weight is not None and percent(weight), 15, weight is not None and [
        (weight <= Decimal("0.15"), 15, "Projet proportionné à l'activité."), (weight <= Decimal("0.30"), 10, "Projet important au regard de l'activité."),
        (True, 0, "Projet disproportionné par rapport à l'activité.")] or [])
    add("own_contribution", "Apport propre (apport / coût total)", own, own is not None and percent(own), 15, own is not None and [
        (own >= Decimal("0.40"), 15, "Apport propre solide."), (own >= Decimal("0.30"), 10, "Apport propre suffisant."),
        (own >= Decimal("0.20"), 5, "Apport propre limité."), (True, 0, "Apport propre insuffisant.")] or [])
    add("company_age", "Ancienneté de l'activité", age, age is not None and f"{age} ans".replace(".", ","), 10, age is not None and [
        (age >= 3, 10, "Activité établie."), (age >= 1, 6, "Jeune entreprise."), (True, 2, "Activité très récente.")] or [])
    add("employees", "Effectif", employees, employees is not None and f"{data.employees} salariés", 10, employees is not None and [
        (employees >= 10, 10, "Effectif significatif."), (employees >= 3, 6, "Petite équipe."), (True, 3, "Très petite équipe.")] or [])
    add("quote_within_cost", "Cohérence devis / coût du projet", quote_share, quote_share is not None and percent(quote_share), 10, quote_share is not None and [
        (quote_share <= 1, 10, "Le devis est couvert par le coût total déclaré."), (True, 0, "Le devis dépasse le coût total déclaré.")] or [])

    total = sum(item.points for item in rows)
    maximum = sum(item.max_points for item in rows)
    recommendation = "favorable" if total >= 70 else "réservé" if total >= 50 else "défavorable"
    strengths = [f"{item.label} : {item.display}. {item.comment}" for item in rows if item.value is not None and item.points >= .75 * item.max_points]
    concerns = [f"{item.label} : {item.display}. {item.comment}" for item in rows if item.points < .5 * item.max_points]
    return ScoreCard(GRID_VERSION, rows, total, maximum, recommendation, strengths, concerns)
