"""Données entièrement fictives pour tester la Box 1.

Les pièces portent l'État fictif UTO (code réservé aux spécimens par l'OACI), un
filigrane visible et aucun emblème officiel. Elles ne reproduisent aucun modèle réel.
"""

from __future__ import annotations

import hashlib
import io
import os
from dataclasses import dataclass, replace
from datetime import date, timedelta

import numpy as np
import reportlab
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from box1.models import Applicant, IdentityDocumentKind
from box1.documents import fill_form, read_form
from box1.mrz import build_td1, build_td3

_FONT_DIR = os.path.join(os.path.dirname(reportlab.__file__), "fonts")
CARD_SIZE = (1200, 756)
PASSPORT_SIZE = (1400, 985)


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(os.path.join(_FONT_DIR, "VeraBd.ttf" if bold else "Vera.ttf"), size)


def _rng(*parts: object) -> np.random.Generator:
    digest = hashlib.sha256("|".join(map(str, parts)).encode()).digest()
    return np.random.default_rng(int.from_bytes(digest[:8], "big"))


@dataclass(frozen=True)
class SyntheticPerson:
    key: str
    surname: str
    given_names: str
    birth_date: date
    sex: str
    document_number: str
    expiry_date: date

    @property
    def applicant(self) -> Applicant:
        suffix = self.key.upper()
        return Applicant(applicant_id=f"APP-FICT-{suffix}", surname=self.surname, given_names=self.given_names,
                         birth_date=self.birth_date, email=f"{self.key}@example.test",
                         organization_name=f"Atelier {self.given_names.title()} (FICTIF)",
                         registration_number=f"FICT-RC-{suffix}", tax_id=f"FICT-IF-{suffix}",
                         social_security_number=f"FICT-CNSS-{suffix}", country="MA")


def make_person(index: int, today: date = date(2026, 11, 18)) -> SyntheticPerson:
    surnames = ("ZEPHYR", "ORION", "SOLARA", "NEBULA", "CYGNUS", "VESTA", "LYRA", "ALTAIR")
    given = ("NOA", "LINA", "SAMI", "YARA", "ILIAS", "MAYA", "RAYAN", "SARA")
    rng = _rng("person", index)
    letters = "".join(chr(65 + int(value)) for value in rng.integers(0, 26, 2))
    return SyntheticPerson(f"p{index:03d}", f"FICTIF-{surnames[index % len(surnames)]}", given[(index * 3) % len(given)],
                           date(1970 + int(rng.integers(0, 30)), int(rng.integers(1, 13)), int(rng.integers(1, 28))),
                           "F" if index % 2 else "M", f"{letters}{int(rng.integers(1000000, 9999999))}",
                           today + timedelta(days=int(rng.integers(400, 3000))))


def render_face(person_key: str, *, variant: str = "reference", eyes_open: float = 1.0,
                size: tuple[int, int] = (320, 400)) -> Image.Image:
    """Dessine un visage synthétique paramétrique (ce n'est pas une photo de personne)."""
    identity, capture = _rng("face", person_key), _rng("capture", person_key, variant)
    scale = 3
    width, height = size[0] * scale, size[1] * scale
    background = tuple(int(value) for value in capture.integers(205, 235, 3))
    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)
    skin = tuple(int(value) for value in (identity.integers(120, 225), identity.integers(85, 180), identity.integers(60, 150)))
    hair = tuple(int(value) for value in identity.integers(15, 90, 3))
    cx = width / 2 + capture.normal(0, width * .008)
    cy = height * .53 + capture.normal(0, height * .008)
    fw, fh = width * identity.uniform(.27, .36), height * identity.uniform(.31, .39)
    draw.ellipse((cx - fw * 1.08, cy - fh * 1.1, cx + fw * 1.08, cy + fh * .35), fill=hair)
    draw.ellipse((cx - fw, cy - fh, cx + fw, cy + fh), fill=skin)
    eye_y = cy - fh * identity.uniform(.12, .32)
    spacing, eye_w = fw * identity.uniform(.34, .58), fw * identity.uniform(.14, .25)
    eye_h = eye_w * identity.uniform(.42, .75)
    brow_gap, brow_tilt = eye_h * identity.uniform(1.5, 2.8), eye_h * identity.uniform(-.6, .6)
    iris = tuple(int(value) for value in identity.integers(20, 120, 3))
    for side in (-1, 1):
        ex = cx + side * spacing
        draw.line((ex - eye_w, eye_y - brow_gap + brow_tilt, ex + eye_w, eye_y - brow_gap - brow_tilt),
                  fill=hair, width=max(8, int(eye_h * .45)))
        if eyes_open > .15:
            opening = eye_h * eyes_open
            draw.ellipse((ex - eye_w, eye_y - opening, ex + eye_w, eye_y + opening), fill=(245, 245, 240))
            radius = min(eye_w * .55, opening)
            draw.ellipse((ex - radius, eye_y - radius, ex + radius, eye_y + radius), fill=iris)
        else:
            draw.line((ex - eye_w, eye_y, ex + eye_w, eye_y), fill=(50, 35, 30), width=max(6, int(eye_h * .3)))
    nose_len, nose_w = fh * identity.uniform(.24, .42), fw * identity.uniform(.09, .2)
    nose_color = tuple(max(0, value - 45) for value in skin)
    draw.line((cx, eye_y + eye_h, cx - nose_w, eye_y + nose_len, cx + nose_w, eye_y + nose_len), fill=nose_color, width=9, joint="curve")
    mouth_y, mouth_w = cy + fh * identity.uniform(.42, .62), fw * identity.uniform(.3, .55)
    mouth_h = fh * identity.uniform(.05, .13)
    draw.arc((cx - mouth_w, mouth_y - mouth_h, cx + mouth_w, mouth_y + mouth_h), 10, 170, fill=(125, 35, 45), width=12)
    image = image.resize(size, Image.Resampling.LANCZOS)
    image = ImageEnhance.Brightness(image).enhance(float(capture.uniform(.94, 1.06)))
    pixels = np.asarray(image, dtype=np.float32) + capture.normal(0, 2.0, (size[1], size[0], 3))
    return Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8))


def render_identity_document(person: SyntheticPerson, kind: IdentityDocumentKind = IdentityDocumentKind.NATIONAL_ID,
                             *, visual_surname: str | None = None, corrupt_mrz: bool = False,
                             photo_key: str | None = None) -> Image.Image:
    size = PASSPORT_SIZE if kind is IdentityDocumentKind.PASSPORT else CARD_SIZE
    width, height = size
    image = Image.new("RGB", size, (239, 244, 238))
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(overlay).text((width * .34, height * .36), "SPECIMEN FICTIF", font=_font(int(width * .055), True), fill=(190, 80, 80, 42))
    image = Image.alpha_composite(image.convert("RGBA"), overlay.rotate(14)).convert("RGB")
    draw = ImageDraw.Draw(image)
    titles = {IdentityDocumentKind.NATIONAL_ID: "CARTE D'IDENTITE FICTIVE",
              IdentityDocumentKind.PASSPORT: "PASSEPORT FICTIF",
              IdentityDocumentKind.RESIDENCE_PERMIT: "TITRE DE SEJOUR FICTIF"}
    draw.rectangle((0, 0, width, 88), fill=(33, 83, 75))
    draw.text((36, 25), f"ETAT D'UTOPIE (FICTIF) - {titles[kind]}", font=_font(32, True), fill="white")
    photo_box = photo_zone(size)
    photo = ImageOps.grayscale(render_face(photo_key or person.key, variant="document")).convert("RGB")
    image.paste(photo.resize((photo_box[2] - photo_box[0], photo_box[3] - photo_box[1])), photo_box[:2])
    surname = visual_surname or person.surname
    rows = [("NOM", surname), ("PRENOM", person.given_names), ("NUMERO", person.document_number),
            ("NAISSANCE", person.birth_date.isoformat()), ("EXPIRATION", person.expiry_date.isoformat()), ("NATIONALITE", "UTO")]
    x = photo_box[2] + 45
    y = 118
    step = int((height * .68 - y) / len(rows))
    for label, value in rows:
        draw.text((x, y), f"{label} : {value}", font=_font(36, True), fill=(20, 28, 28))
        y += step
    code = {IdentityDocumentKind.NATIONAL_ID: "I", IdentityDocumentKind.RESIDENCE_PERMIT: "AR"}.get(kind)
    if kind is IdentityDocumentKind.PASSPORT:
        lines = build_td3("UTO", person.document_number, person.birth_date, person.sex, person.expiry_date, "UTO", person.surname, person.given_names)
    else:
        lines = build_td1(code, "UTO", person.document_number, person.birth_date, person.sex, person.expiry_date, "UTO", person.surname, person.given_names)
    if corrupt_mrz:
        target = next(index for index, line in enumerate(lines) if line[:6].isdigit() or line[0:9] == person.document_number)
        line = lines[target]
        position = next(index for index, char in enumerate(line) if char.isdigit())
        lines[target] = line[:position] + str((int(line[position]) + 1) % 10) + line[position + 1:]
    _draw_mrz(draw, lines, width, height)
    return image


def _draw_mrz(draw: ImageDraw.ImageDraw, lines: list[str], width: int, height: int) -> None:
    mrz_font = _font(int(width * .95 / len(lines[0]) * 1.28), True)
    cell = width * .95 / len(lines[0])
    y = height - 26 - len(lines) * int(cell * 1.75)
    draw.rectangle((0, y - 14, width, height), fill=(242, 244, 240))
    for line in lines:
        for index, char in enumerate(line):
            box = draw.textbbox((0, 0), char, font=mrz_font)
            draw.text((width * .025 + index * cell + (cell - box[2] + box[0]) / 2, y), char, font=mrz_font, fill="black")
        y += int(cell * 1.75)


def render_identity_back(person: SyntheticPerson) -> Image.Image:
    """Verso fictif façon carte nationale : la MRZ y est imprimée, pas de photo."""
    width, height = CARD_SIZE
    image = Image.new("RGB", CARD_SIZE, (236, 240, 245))
    draw = ImageDraw.Draw(image)
    draw.text((40, 40), "VERSO - CARTE D'IDENTITE FICTIVE (SPECIMEN)", font=_font(30, True), fill=(30, 40, 60))
    draw.text((40, 110), "ADRESSE : 1 RUE IMAGINAIRE, UTOPIA (FICTIF)", font=_font(28), fill=(30, 40, 60))
    lines = build_td1("ID", "UTO", person.document_number, person.birth_date, person.sex, person.expiry_date, "UTO", person.surname, person.given_names)
    _draw_mrz(draw, lines, width, height)
    return image


def photo_zone(size: tuple[int, int]) -> tuple[int, int, int, int]:
    width, height = size
    return int(width * .035), int(height * .16), int(width * .235), int(height * .63)


def capture_document(image: Image.Image, seed: str, *, angle: float = 1.4, blur: float = 0.0, brightness: float = 1.0) -> Image.Image:
    """Simule une photo du document posé sur un fond sombre."""
    rng = _rng("document-capture", seed)
    margin = 70
    canvas = Image.new("RGB", (image.width + margin * 2, image.height + margin * 2), (42, 45, 50))
    canvas.paste(image, (margin, margin))
    canvas = canvas.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=(42, 45, 50))
    if blur:
        canvas = canvas.filter(ImageFilter.GaussianBlur(blur))
    canvas = ImageEnhance.Brightness(canvas).enhance(brightness)
    noise = rng.normal(0, 1.8, (canvas.height, canvas.width, 3))
    return Image.fromarray(np.clip(np.asarray(canvas, dtype=np.float32) + noise, 0, 255).astype(np.uint8))


def selfie(person_key: str, variant: str = "selfie") -> Image.Image:
    return render_face(person_key, variant=variant)


def blink_sequence(person_key: str) -> list[Image.Image]:
    return [render_face(person_key, variant=f"frame-{index}", eyes_open=value)
            for index, value in enumerate((1.0, .95, .08, .05, .9, 1.0))]


def static_photo_attack(person_key: str) -> list[Image.Image]:
    source = render_face(person_key, variant="printed")
    rng = _rng("static", person_key)
    frames = []
    for _ in range(6):
        noise = rng.normal(0, 1.2, (source.height, source.width, 3))
        frames.append(Image.fromarray(np.clip(np.asarray(source, dtype=np.float32) + noise, 0, 255).astype(np.uint8)))
    return frames


def moved_photo_attack(person_key: str) -> list[Image.Image]:
    source = render_face(person_key, variant="printed")
    frames = []
    for index in range(6):
        frame = Image.new("RGB", source.size, source.getpixel((0, 0)))
        frame.paste(source, (index * 3, index * -2))
        frames.append(frame)
    return frames


def to_png(image: Image.Image) -> bytes:
    output = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


def with_expiry(person: SyntheticPerson, expiry: date) -> SyntheticPerson:
    return replace(person, expiry_date=expiry)


def certificate_lines(person: SyntheticPerson, kind: str, today: date, *, status: str = "REGULIERE", issued_days_ago: int = 10,
                      valid_days: int = 60, organization: str | None = None, identifier: str | None = None) -> list[str]:
    applicant = person.applicant
    title = "ATTESTATION FISCALE FICTIVE" if kind == "tax" else "ATTESTATION SOCIALE FICTIVE"
    issued = today - timedelta(days=issued_days_ago)
    expected = applicant.tax_id if kind == "tax" else applicant.social_security_number
    return [title, "ADMINISTRATION FICTIVE - SPECIMEN", f"Raison sociale : {organization or applicant.organization_name}",
            f"Identifiant : {identifier or expected}", f"Situation : {status}", f"Date de delivrance : {issued.isoformat()}",
            f"Valable jusqu au : {(issued + timedelta(days=valid_days)).isoformat()}", f"Code de verification : {certificate_code(person, kind)}"]


def certificate_code(person: SyntheticPerson, kind: str) -> str:
    return f"FICT-{kind.upper()}-{person.key.upper()}"


def text_pdf(lines: list[str]) -> bytes:
    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4, invariant=1)
    y = 790
    for index, line in enumerate(lines):
        pdf.setFont("Helvetica-Bold" if index == 0 else "Helvetica", 14 if index == 0 else 11)
        pdf.drawString(50, y, line)
        y -= 26
    pdf.save()
    return output.getvalue()


def scanned_pdf(lines: list[str], seed: str, *, blur: float = .35) -> bytes:
    image = Image.new("RGB", (1240, 900), (246, 245, 239))
    draw = ImageDraw.Draw(image)
    y = 60
    for index, line in enumerate(lines):
        draw.text((70, y), line, font=_font(36 if index == 0 else 30, index == 0), fill=(25, 25, 25))
        y += 86
    image = capture_noise(image.rotate(.25, resample=Image.Resampling.BICUBIC, fillcolor=(246, 245, 239)).filter(ImageFilter.GaussianBlur(blur)), seed)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4, invariant=1)
    pdf.drawImage(ImageReader(io.BytesIO(buffer.getvalue())), 20, 240, width=555, height=403)
    pdf.save()
    return output.getvalue()


def capture_noise(image: Image.Image, seed: str) -> Image.Image:
    noise = _rng("scan", seed).normal(0, 1.5, (image.height, image.width, 3))
    return Image.fromarray(np.clip(np.asarray(image, dtype=np.float32) + noise, 0, 255).astype(np.uint8))


def client_form_values(requested: str = "30000.00", total: str = "60000.00", own: str = "30000.00") -> dict[str, str]:
    return {"activity_start_date": "2019-03-15", "employees_count": "12", "project_title": "Atelier numerique (FICTIF)",
            "project_description": "Projet fictif de modernisation", "project_total_cost": total, "requested_amount": requested, "own_contribution": own}


def build_client_response(person: SyntheticPerson, form_template: bytes, today: date, *, values: dict[str, str] | None = None,
                          omit: tuple[str, ...] = (), tax: dict | None = None, social: dict | None = None, scanned: bool = False,
                          intake: str = "intake_simple", organization: str | None = None) -> dict[str, bytes]:
    # Le demandeur, seul associé, est le bénéficiaire effectif déclaré (contrôlé par l'agent Conformité).
    owner = {"beneficial_owners": f"{person.given_names} {person.surname}, {person.birth_date.isoformat()}, 100 %"}
    form_values = client_form_values() | owner | (values or {})
    files = {"application_form": fill_form(form_template, form_values)}
    make_certificate = (lambda lines, name: scanned_pdf(lines, f"{person.key}-{name}")) if scanned else (lambda lines, name: text_pdf(lines))
    files["tax_certificate"] = make_certificate(certificate_lines(person, "tax", today, **(tax or {})), "tax")
    files["social_certificate"] = make_certificate(certificate_lines(person, "social", today, **(social or {})), "social")
    files["project_budget"] = text_pdf(["BUDGET PREVISIONNEL FICTIF", f"Dossier fictif {person.key}"])
    from box2.scenarios import INTAKE_SCENARIOS, financial_documents  # import tardif : box2 réutilise ce module

    scenario = next(item for item in INTAKE_SCENARIOS if item.name == intake)
    documents = financial_documents(organization or person.applicant.organization_name, scenario, f"{person.key}-{intake}")
    for name in ("balance_sheet", "quote"):
        if name in documents:
            files[name] = documents[name]
    assert read_form(files["application_form"])
    return {name: content for name, content in files.items() if name not in omit}
