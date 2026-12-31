import io

from form_saathi.ingest import load_pages, prepare
from PIL import Image, ImageDraw


def test_pdf_pages_are_rendered_at_150_dpi():
    pages = []
    for text in ("page one", "page two"):
        im = Image.new("RGB", (1240, 1754), "white")
        ImageDraw.Draw(im).text((100, 100), text, fill="black")
        pages.append(im)
    buf = io.BytesIO()
    pages[0].save(buf, format="PDF", resolution=150, save_all=True, append_images=pages[1:])
    out = load_pages(buf.getvalue(), "form.pdf")
    assert len(out) == 2 and abs(out[0].width - 1240) <= 2 and abs(out[0].height - 1754) <= 2


def test_prepare_straightens_a_tilted_page():
    im = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(im)
    for y in range(200, 1600, 80):
        d.line([(100, y), (1100, y)], fill="black", width=3)
    page, info = prepare(im.rotate(2.0, fillcolor="white"))
    assert abs(abs(info["deskew_degrees"]) - 2.0) < 0.3 and page.size == (1240, 1754)
