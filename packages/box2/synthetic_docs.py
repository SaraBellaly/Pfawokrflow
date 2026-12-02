"""Bilans et devis fictifs, au format texte (PDF natif) ou scanné."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from box1.synthetic import scanned_pdf, text_pdf


def money_fr(value: Decimal) -> str:
    whole, cents = f"{value.quantize(Decimal('0.01'))}".split(".")
    groups = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    return f"{' '.join(groups)},{cents}"


@dataclass(frozen=True)
class BalanceSheet:
    company: str
    year: int
    revenue: Decimal
    net_income: Decimal
    equity: Decimal
    debt: Decimal

    def lines(self) -> list[str]:
        return ["BILAN COMPTABLE - DOCUMENT FICTIF", f"Raison sociale : {self.company}", f"Exercice : {self.year}",
                f"Chiffre d'affaires : {money_fr(self.revenue)} EUR", f"Resultat net : {money_fr(self.net_income)} EUR",
                f"Capitaux propres : {money_fr(self.equity)} EUR", f"Total des dettes : {money_fr(self.debt)} EUR"]


@dataclass(frozen=True)
class Quote:
    supplier: str
    client: str
    number: str
    date: str
    excl_tax: Decimal

    @property
    def incl_tax(self) -> Decimal:
        return (self.excl_tax * Decimal("1.2")).quantize(Decimal("0.01"))

    def lines(self) -> list[str]:
        day, month, year = self.date[8:10], self.date[5:7], self.date[:4]
        return ["DEVIS - DOCUMENT FICTIF", f"Devis n : {self.number}", f"Date : {day}/{month}/{year}", f"Fournisseur : {self.supplier}",
                f"Client : {self.client}", "Ligne de production (fictive) x 1", f"Total HT : {money_fr(self.excl_tax)} EUR",
                f"TVA 20 % : {money_fr(self.incl_tax - self.excl_tax)} EUR", f"Total TTC : {money_fr(self.incl_tax)} EUR"]


def balance_pdf(sheet: BalanceSheet, *, scanned: bool = False, blur: float = .35, seed: str = "bilan") -> bytes:
    return scanned_pdf(sheet.lines(), seed, blur=blur) if scanned else text_pdf(sheet.lines())


def quote_pdf(quote: Quote, *, scanned: bool = False, blur: float = .35, seed: str = "devis") -> bytes:
    return scanned_pdf(quote.lines(), seed, blur=blur) if scanned else text_pdf(quote.lines())
