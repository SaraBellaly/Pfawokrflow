"""Construction et lecture des zones MRZ TD1 et TD3 (OACI 9303)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from itertools import combinations

_DIGIT_FIXES = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2", "S": "5", "G": "6", "B": "8"})
_LETTER_FIXES = str.maketrans({"0": "O", "1": "I", "2": "Z", "5": "S", "6": "G", "8": "B"})
_AMBIGUOUS = {"0": "0O", "O": "O0", "1": "1I", "I": "I1", "2": "2Z", "Z": "Z2", "5": "5S", "S": "S5", "8": "8B", "B": "B8"}


@dataclass(frozen=True)
class MrzData:
    format: str
    document_code: str
    issuer: str
    document_number: str
    birth_date: date
    sex: str
    expiry_date: date
    nationality: str
    surname: str
    given_names: str
    checks: dict[str, bool]

    @property
    def valid(self) -> bool:
        return all(self.checks.values())


def check_digit(value: str) -> str:
    total = 0
    for index, char in enumerate(value):
        number = int(char) if char.isdigit() else ord(char) - 55 if char.isalpha() else 0
        total += number * (7, 3, 1)[index % 3]
    return str(total % 10)


def transliterate(value: str) -> str:
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]+", "<", text).strip("<")


def _name_field(surname: str, given_names: str, width: int) -> str:
    return f"{transliterate(surname)}<<{transliterate(given_names)}"[:width].ljust(width, "<")


def _yymmdd(value: date) -> str:
    return value.strftime("%y%m%d")


def build_td1(code: str, issuer: str, number: str, birth: date, sex: str, expiry: date,
              nationality: str, surname: str, given_names: str) -> list[str]:
    doc = number.ljust(9, "<")
    first = f"{code.ljust(2, '<')}{issuer}{doc}{check_digit(doc)}".ljust(30, "<")
    birth_text, expiry_text = _yymmdd(birth), _yymmdd(expiry)
    second = f"{birth_text}{check_digit(birth_text)}{sex}{expiry_text}{check_digit(expiry_text)}{nationality}".ljust(29, "<")
    composite = first[5:30] + second[0:7] + second[8:15] + second[18:29]
    return [first, second + check_digit(composite), _name_field(surname, given_names, 30)]


def build_td3(issuer: str, number: str, birth: date, sex: str, expiry: date, nationality: str,
              surname: str, given_names: str) -> list[str]:
    doc = number.ljust(9, "<")
    birth_text, expiry_text = _yymmdd(birth), _yymmdd(expiry)
    personal = "<" * 14
    second = (f"{doc}{check_digit(doc)}{nationality}{birth_text}{check_digit(birth_text)}{sex}"
              f"{expiry_text}{check_digit(expiry_text)}{personal}{check_digit(personal)}")
    composite = second[0:10] + second[13:20] + second[21:43]
    return [f"P<{issuer}{_name_field(surname, given_names, 39)}", second + check_digit(composite)]


def clean_line(value: str) -> str:
    text = value.upper().replace(" ", "")
    for char in "«‹〈《(":
        text = text.replace(char, "<")
    return re.sub(r"[^A-Z0-9<]", "", text)


def find_mrz_lines(lines: list[str]) -> list[str] | None:
    candidates = [clean_line(line) for line in lines]
    for size, count in ((44, 2), (30, 3)):
        tolerance = 2
        selected = [line for line in candidates if abs(len(line) - size) <= tolerance and _looks_like_mrz(line)]
        if len(selected) >= count:
            return [line[:size].ljust(size, "<") for line in selected[-count:]]
    return None


def _looks_like_mrz(line: str) -> bool:
    return "<" in line or sum(char.isdigit() for char in line) >= 10


def _digits(value: str) -> str:
    return value.translate(_DIGIT_FIXES)


def _letters(value: str) -> str:
    return value.translate(_LETTER_FIXES)


def _repair_number(value: str, digit: str) -> tuple[str, bool]:
    """Corrige au plus deux confusions OCR, seulement si la correction minimale est unique."""
    if check_digit(value) == digit:
        return value, True
    positions = [index for index, char in enumerate(value) if char in _AMBIGUOUS]
    for count in (1, 2):
        matches = set()
        for selected in combinations(positions, count):
            chars = list(value)
            for index in selected:
                chars[index] = _AMBIGUOUS[value[index]][1]
            candidate = "".join(chars)
            if check_digit(candidate) == digit:
                matches.add(candidate)
        if matches:
            return (matches.pop(), True) if len(matches) == 1 else (value, False)
    return value, False


def _parse_date(value: str, *, future: bool, today: date) -> date:
    year, month, day = int(value[:2]), int(value[2:4]), int(value[4:])
    century = 2000 + year
    if not future and century > today.year:
        century -= 100
    return date(century, month, day)


def _names(value: str) -> tuple[str, str]:
    surname, _, given = value.partition("<<")
    return surname.replace("<", " ").strip(), given.replace("<", " ").strip()


def parse_mrz(lines: list[str], today: date) -> MrzData:
    if len(lines) == 3 and all(len(line) == 30 for line in lines):
        return _parse_td1(lines, today)
    if len(lines) == 2 and all(len(line) == 44 for line in lines):
        return _parse_td3(lines, today)
    raise ValueError("format MRZ non reconnu")


def _parse_td1(lines: list[str], today: date) -> MrzData:
    first, second, third = lines
    number, number_ok = _repair_number(first[5:14], _digits(first[14]))
    birth, expiry = _digits(second[:6]), _digits(second[8:14])
    birth_digit, expiry_digit = _digits(second[6]), _digits(second[14])
    optional = first[15:30]
    composite = number + _digits(first[14]) + optional + birth + birth_digit + expiry + expiry_digit + second[18:29]
    surname, given = _names(_letters(third))
    return MrzData("TD1", first[:2].replace("<", ""), _letters(first[2:5]), number.replace("<", ""),
                   _parse_date(birth, future=False, today=today), second[7],
                   _parse_date(expiry, future=True, today=today), _letters(second[15:18]), surname, given,
                   {"document_number": number_ok, "birth_date": check_digit(birth) == birth_digit,
                    "expiry_date": check_digit(expiry) == expiry_digit,
                    "composite": check_digit(composite) == _digits(second[29])})


def _parse_td3(lines: list[str], today: date) -> MrzData:
    first, second = lines
    number, number_ok = _repair_number(second[:9], _digits(second[9]))
    birth, expiry = _digits(second[13:19]), _digits(second[21:27])
    birth_digit, expiry_digit = _digits(second[19]), _digits(second[27])
    composite = number + _digits(second[9]) + birth + birth_digit + expiry + expiry_digit + second[28:43]
    surname, given = _names(_letters(first[5:]))
    return MrzData("TD3", first[:2].replace("<", ""), _letters(first[2:5]), number.replace("<", ""),
                   _parse_date(birth, future=False, today=today), second[20],
                   _parse_date(expiry, future=True, today=today), _letters(second[10:13]), surname, given,
                   {"document_number": number_ok, "birth_date": check_digit(birth) == birth_digit,
                    "expiry_date": check_digit(expiry) == expiry_digit,
                    "composite": check_digit(composite) == _digits(second[43])})
