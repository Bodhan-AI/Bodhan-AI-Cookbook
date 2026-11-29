"""Render synthetic blank forms plus ground truth, so field detection can be measured without real documents.

    python tools/make_sample_forms.py            # writes sample_data/*.png, *.photo.jpg, *.truth.json

The repository git-ignores every recipe's sample_data/, so the forms are generated rather than committed.
They are deterministic (the photo effects use a fixed seed); the app and the tests create them on first use.

Every field is recorded while it is drawn: label box, answer regions, tick boxes, and a demo answer with
how a person might say it in a few languages. A "photo" variant (tilt, blur, shading, JPEG) of each
form tests the pipeline on phone-camera input. All names and numbers are made up.

Fonts: Latin and Devanagari fonts are looked up in common macOS / Linux locations; pass --font-dir to
use your own (e.g. Noto Sans + Noto Sans Devanagari).
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .config import SAMPLE_DATA as OUT

W, H = 1240, 1754  # A4 @ 150 DPI

FONT_CANDIDATES = {
    "latin": ["NotoSans-Regular.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"],
    "latin_bold": ["NotoSans-Bold.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "deva": ["NotoSansDevanagari-Regular.ttf", "/System/Library/Fonts/Kohinoor.ttc",
             "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf"],
}


def find_font(kind: str, font_dir: Path | None) -> str | None:
    for cand in FONT_CANDIDATES[kind]:
        p = (font_dir / cand) if (font_dir and not cand.startswith("/")) else Path(cand)
        if p.exists():
            return str(p)
    return None


class Form:
    """A drawing surface that records ground truth for every field it draws."""

    def __init__(self, name: str, lang: str, font: str, bold: str, size: int = 26):
        self.name, self.lang = name, lang
        self.img = Image.new("RGB", (W, H), "white")
        self.d = ImageDraw.Draw(self.img)
        self.f = ImageFont.truetype(font, size)
        self.fb = ImageFont.truetype(bold, size)
        self.ft = ImageFont.truetype(bold, size + 8)
        self.fields: list[dict] = []
        self.answers: dict[str, dict] = {}

    # ---------------------------------------------------------------- helpers
    def text(self, xy, s, font=None, anchor="la") -> list[int]:
        font = font or self.f
        self.d.text(xy, s, font=font, fill="black", anchor=anchor)
        return [int(v) for v in self.d.textbbox(xy, s, font=font, anchor=anchor)]

    def answer(self, fid, value, spoken=None):
        self.answers[fid] = {"value": value, "spoken": spoken or {}}

    def _add(self, fid, label, kind, label_bbox, region_type, regions=(), options=()):
        self.fields.append({"id": fid, "label": label, "kind": kind, "label_bbox": label_bbox,
                            "region_type": region_type, "regions": [list(r) for r in regions],
                            "options": list(options)})

    # ------------------------------------------------------------ field types
    def title(self, lines: list[str], y=60):
        for i, t in enumerate(lines):
            self.text((W // 2, y + i * 46), t, font=self.ft if i == 0 else self.fb, anchor="ma")
        self.d.line([(60, y + 46 * len(lines) + 10), (W - 60, y + 46 * len(lines) + 10)], fill="black", width=2)

    def line_field(self, fid, label, kind, y, x=80, x_end=W - 80, extra_lines=0, leader="line"):
        lb = self.text((x, y), label)
        x0 = lb[2] + 15
        regions = []
        for k in range(extra_lines + 1):
            yy = y + 30 + k * 60
            xs = x0 if k == 0 else x
            if leader == "dots":
                for xx in range(int(xs), int(x_end), 9):
                    self.d.ellipse([xx, yy - 1, xx + 3, yy + 2], fill="black")
            else:
                self.d.line([(xs, yy), (x_end, yy)], fill="black", width=2)
            regions.append([int(xs), yy - 34, int(x_end), yy])
        self._add(fid, label.rstrip(": "), kind, lb, "line", regions)
        return lb

    def comb_field(self, fid, label, kind, y, groups=(2, 2, 4), x=80, size=38):
        lb = self.text((x, y), label)
        cx, cells = lb[2] + 20, []
        for g in groups:
            for i in range(g):
                box = [cx + i * size, y - 5, cx + (i + 1) * size, y - 5 + size]
                self.d.rectangle(box, outline="black", width=2)
                cells.append(box)
            cx += g * size + 15
        self._add(fid, label.rstrip(": "), kind, lb, "comb", cells)

    def choice_field(self, fid, label, options, y, x=80, x_opts=260, step=200):
        lb = self.text((x, y), label)
        opts, xx = [], x_opts
        for o in options:
            box = [xx, y, xx + 28, y + 28]
            self.d.rectangle(box, outline="black", width=2)
            tb = self.text((xx + 40, y), o)
            opts.append({"text": o, "box": box, "text_bbox": tb})
            xx += step
        self._add(fid, label.rstrip(": "), "choice", lb, "checkbox", options=opts)

    def box_field(self, fid, label, kind, box, label_below=True):
        self.d.rectangle(box, outline="black", width=2)
        lb = self.text((box[0] + 10, box[3] + 10) if label_below else (box[0], box[1] - 36), label)
        self._add(fid, label.rstrip(": "), kind, lb, "box", [box])

    def table(self, rows: list[tuple[str, str, str]], y=200, x=80, label_w=380, row_h=56, x_end=W - 80):
        """Two-column table: label cell | empty answer cell. rows = [(id, label, kind)]."""
        for i, (fid, label, kind) in enumerate(rows):
            top = y + i * row_h
            self.d.rectangle([x, top, x + label_w, top + row_h], outline="black", width=2)
            self.d.rectangle([x + label_w, top, x_end, top + row_h], outline="black", width=2)
            lb = self.text((x + 12, top + row_h // 2), label, anchor="lm")
            self._add(fid, label, kind, lb, "cell", [[x + label_w + 4, top + 4, x_end - 4, top + row_h - 4]])
        return y + len(rows) * row_h

    def save(self):
        OUT.mkdir(parents=True, exist_ok=True)
        self.img.save(OUT / f"{self.name}.png", optimize=True)
        truth = {"name": self.name, "form_language": self.lang, "size": [W, H], "fields": self.fields,
                 "answers": self.answers}
        (OUT / f"{self.name}.truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=2), encoding="utf-8")
        photo(self.img, seed=len(self.name)).save(OUT / f"{self.name}.photo.jpg", quality=72)
        print(f"wrote {self.name}: {len(self.fields)} fields")


def photo(img: Image.Image, seed: int = 0) -> Image.Image:
    """Make a clean page look like a phone photo: slight tilt, soft focus, uneven light, sensor noise."""
    rnd = random.Random(seed)
    out = img.rotate(rnd.choice([-1, 1]) * rnd.uniform(1.0, 2.0), resample=Image.BICUBIC, fillcolor=(250, 250, 248))
    out = out.filter(ImageFilter.GaussianBlur(0.8))
    arr = np.asarray(out).astype(np.float32)
    yy, xx = np.mgrid[0:arr.shape[0], 0:arr.shape[1]]
    shade = 0.78 + 0.22 * (xx / arr.shape[1]) * (1 - 0.4 * yy / arr.shape[0])  # light from one side
    arr = arr * shade[..., None] * np.array([1.0, 0.98, 0.93])                  # warm indoor light
    arr += np.random.default_rng(seed).normal(0, 4, arr.shape)
    out = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    return out.resize((int(W * 0.85), int(H * 0.85)), Image.BILINEAR)


# ------------------------------------------------------------------------------------------- forms
def bank_form(fonts):
    f = Form("bank_account_form_en", "en", fonts["latin"], fonts["latin_bold"])
    f.title(["BHARAT GRAMIN BANK", "Savings Account Opening Form"])
    y = 210
    f.line_field("full_name", "1. Full Name (in CAPITALS):", "proper_noun", y)
    f.answer("full_name", "SUNITA DEVI", {"ta": "சுனிதா தேவி", "hi": "सुनीता देवी", "en": "Sunita Devi"})
    y += 80
    f.line_field("father_s_husband_s_name", "2. Father's / Husband's Name:", "proper_noun", y)
    f.answer("father_s_husband_s_name", "RAMESH KUMAR", {"ta": "ரமேஷ் குமார்", "hi": "रमेश कुमार"})
    y += 80
    f.comb_field("date_of_birth", "3. Date of Birth (DD/MM/YYYY):", "date", y)
    f.answer("date_of_birth", "15/08/1990", {"ta": "பதினைந்து ஆகஸ்ட் ஆயிரத்து தொள்ளாயிரத்து தொண்ணூறு",
                                              "hi": "पंद्रह अगस्त उन्नीस सौ नब्बे", "en": "15 August 1990"})
    y += 80
    f.choice_field("gender", "4. Gender:", ["Male", "Female", "Other"], y)
    f.answer("gender", "Female", {"ta": "பெண்", "hi": "महिला", "en": "female"})
    y += 80
    f.line_field("mobile_number", "5. Mobile Number:", "phone", y, x_end=700)
    f.answer("mobile_number", "9876543210", {"ta": "98765 43210", "hi": "98765 43210"})
    y += 80
    f.line_field("occupation", "6. Occupation:", "description", y)
    f.answer("occupation", "Farmer", {"ta": "விவசாயி", "hi": "किसान"})
    y += 80
    f.line_field("address", "7. Address:", "address", y, extra_lines=1)
    f.answer("address", "12 Gandhi Street, Poonamallee, Thiruvallur",
             {"ta": "12 காந்தி தெரு, பூந்தமல்லி, திருவள்ளூர்"})
    y += 140
    f.comb_field("pin_code", "8. PIN Code:", "pincode", y, groups=(6,))
    f.answer("pin_code", "602001", {"ta": "602001", "hi": "602001"})
    y += 80
    f.line_field("nominee_name", "9. Nominee Name:", "proper_noun", y, x_end=720)
    f.line_field("relationship", "Relationship:", "description", y, x=750)
    f.answer("nominee_name", "Arun Kumar", {"ta": "அருண் குமார்", "hi": "अरुण कुमार"})
    f.answer("relationship", "Son", {"ta": "மகன்", "hi": "बेटा"})
    y += 80
    f.comb_field("aadhaar_number", "10. Aadhaar Number:", "sensitive", y, groups=(4, 4, 4), size=34)
    y += 110
    f.box_field("signature_thumb_impression_of_applicant", "Signature / Thumb impression of applicant",
                "signature", [80, y, 560, y + 140])
    f.line_field("date", "Date:", "date", y + 150, x=W - 360, x_end=W - 80)
    f.answer("date", "28/11/2026", {"en": "28 November 2026"})
    f.save()


def scholarship_form(fonts):
    f = Form("scholarship_form_hi", "hi", fonts["deva"], fonts["deva"])
    f.title(["राज्य छात्रवृत्ति योजना", "आवेदन पत्र"])
    y = 210
    f.line_field("name_of_student", "1. छात्र / छात्रा का नाम:", "proper_noun", y)
    f.answer("name_of_student", "अनीता मंडल", {"bn": "অনীতা মণ্ডল", "hi": "अनीता मंडल"})
    y += 80
    f.line_field("father_s_name", "2. पिता का नाम:", "proper_noun", y)
    f.answer("father_s_name", "सुबोध मंडल", {"bn": "সুবোধ মণ্ডল", "hi": "सुबोध मंडल"})
    y += 80
    f.comb_field("date_of_birth", "3. जन्म तिथि (दिन/माह/वर्ष):", "date", y)
    f.answer("date_of_birth", "02/03/2009", {"bn": "দোসরা মার্চ দুই হাজার নয়", "hi": "दो मार्च दो हज़ार नौ"})
    y += 80
    f.choice_field("gender", "4. लिंग:", ["पुरुष", "महिला"], y)
    f.answer("gender", "महिला", {"bn": "মহিলা", "hi": "महिला"})
    y += 80
    f.line_field("mobile_number", "5. मोबाइल नंबर:", "phone", y, x_end=720, leader="dots")
    f.answer("mobile_number", "9123456780", {"bn": "91234 56780", "hi": "91234 56780"})
    y += 80
    f.line_field("address", "6. पता:", "address", y, extra_lines=1)
    f.answer("address", "ग्राम बेलडांगा, जिला मुर्शिदाबाद", {"bn": "গ্রাম বেলডাঙা, জেলা মুর্শিদাবাদ"})
    y += 140
    f.comb_field("pin_code", "7. पिन कोड:", "pincode", y, groups=(6,))
    f.answer("pin_code", "742133", {"bn": "742133", "hi": "742133"})
    y += 80
    f.line_field("name_of_school", "8. विद्यालय का नाम:", "proper_noun", y)
    f.answer("name_of_school", "बेलडांगा उच्च विद्यालय", {"bn": "বেলডাঙা উচ্চ বিদ্যালয়"})
    y += 80
    f.line_field("class", "9. कक्षा:", "number", y, x_end=560)
    f.line_field("annual_family_income", "वार्षिक पारिवारिक आय (रु.):", "number", y, x=600)
    f.answer("class", "10", {"bn": "দশম", "hi": "दसवीं"})
    f.answer("annual_family_income", "85000", {"bn": "পঁচাশি হাজার", "hi": "पचासी हज़ार"})
    y += 120
    f.box_field("signature", "आवेदक के हस्ताक्षर", "signature", [80, y, 560, y + 140])
    f.save()


def clinic_form(fonts):
    f = Form("clinic_registration_en", "en", fonts["latin"], fonts["latin_bold"])
    f.title(["PRIMARY HEALTH CENTRE, KOTTUR", "Patient Registration"])
    y = f.table([
        ("patient_name", "Patient name", "proper_noun"),
        ("age", "Age (years)", "number"),
        ("mobile_number", "Mobile number", "phone"),
        ("village_town", "Village / Town", "proper_noun"),
        ("emergency_contact_name", "Emergency contact name", "proper_noun"),
        ("relationship_to_patient", "Relationship to patient", "description"),
    ], y=220)
    f.answer("patient_name", "LAKSHMI NARAYANAN", {"ta": "லட்சுமி நாராயணன்", "kn": "ಲಕ್ಷ್ಮಿ ನಾರಾಯಣನ್"})
    f.answer("age", "62", {"ta": "அறுபத்திரண்டு", "kn": "ಅರವತ್ತೆರಡು"})
    f.answer("mobile_number", "9988776655", {"ta": "99887 76655"})
    f.answer("village_town", "Kottur", {"ta": "கொட்டூர்", "kn": "ಕೊಟ್ಟೂರು"})
    f.answer("emergency_contact_name", "Meena", {"ta": "மீனா"})
    f.answer("relationship_to_patient", "Daughter", {"ta": "மகள்", "kn": "ಮಗಳು"})
    y += 50
    f.choice_field("sex", "Sex:", ["Male", "Female", "Other"], y, x_opts=200)
    f.answer("sex", "Male", {"ta": "ஆண்", "kn": "ಗಂಡು"})
    y += 70
    f.choice_field("visit_type", "Visit type:", ["New", "Follow-up"], y, x_opts=260, step=220)
    f.answer("visit_type", "New", {"ta": "புதியது"})
    y += 70
    f.line_field("main_complaint", "Main complaint:", "description", y, extra_lines=1, leader="dots")
    f.answer("main_complaint", "Fever and cough for three days", {"ta": "மூன்று நாளாக காய்ச்சல், இருமல்"})
    f.save()


FORMS = {"bank_account_form_en": (bank_form, ("latin", "latin_bold")),
         "scholarship_form_hi": (scholarship_form, ("deva",)),
         "clinic_registration_en": (clinic_form, ("latin", "latin_bold"))}


def generate(font_dir: Path | None = None, only: list[str] | None = None) -> list[str]:
    """Write the sample forms that the available fonts allow. Returns the names written."""
    fonts = {k: find_font(k, font_dir) for k in FONT_CANDIDATES}
    written = []
    for name, (draw, needs) in FORMS.items():
        if only and name not in only:
            continue
        missing = [k for k in needs if not fonts[k]]
        if missing:
            print(f"skipped {name}: no {'/'.join(missing)} font (pass --font-dir with {FONT_CANDIDATES[missing[0]][0]})")
            continue
        draw(fonts)
        written.append(name)
    return written


def ensure(name: str = "bank_account_form_en") -> bool:
    """Generate the samples if `name` is missing. True when it exists afterwards."""
    if not (OUT / f"{name}.png").exists():
        generate()
    return (OUT / f"{name}.png").exists()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--font-dir", type=Path)
    args = ap.parse_args()
    generate(args.font_dir)


if __name__ == "__main__":
    main()
