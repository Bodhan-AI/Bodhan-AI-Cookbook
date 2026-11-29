"""Form Saathi: fill a paper form by talking, in your own language.

    streamlit run app.py        # serves on http://localhost:8501 only (see .streamlit/config.toml)

1. Upload a photo or PDF of a blank form (or pick a sample).
2. Check the fields Form Saathi found.
3. Answer each question aloud; hear what was written; say yes or no.
4. Hear the whole form read back, then download it to print and sign.
"""
from __future__ import annotations

import json

import streamlit as st
from form_saathi import config
from form_saathi.bodhan_client import BodhanClient, BodhanError, OcrFailed
from form_saathi.dialogue import Interview
from form_saathi.field_detect import detect_fields
from form_saathi.ingest import load_pages, prepare
from form_saathi.models import KINDS
from form_saathi.render import overlay, render, shaping_ok, to_pdf, to_png
from form_saathi.samples import ensure as ensure_samples

st.set_page_config(page_title="Form Saathi", page_icon="📝", layout="wide")
SAMPLES = {
    "Bank account form (English)": "bank_account_form_en.png",
    "Bank account form (English, phone photo)": "bank_account_form_en.photo.jpg",
    "Scholarship form (Hindi)": "scholarship_form_hi.png",
    "Clinic registration (English, table)": "clinic_registration_en.png",
}
KIND_HELP = "proper_noun = names and places (transliterated), description = words that are translated"


@st.cache_resource
def client() -> BodhanClient:
    return BodhanClient()


def state():
    s = st.session_state
    s.setdefault("stage", "upload")
    return s


def reset() -> None:
    for k in list(st.session_state.keys()):
        del st.session_state[k]


def missing_keys() -> list[str]:
    out = []
    for cap in config.MODELS:
        try:
            config.api_key(cap)
        except config.ConfigError:
            out.append(config.MODELS[cap])
    return out


# --------------------------------------------------------------------------------------- sidebar
def sidebar() -> tuple[str, str]:
    with st.sidebar:
        st.header("📝 Form Saathi")
        st.caption("Fill a paper form by talking, in your own language.")
        names = {code: f"{name} ({code})" for code, name in config.LANGUAGES.items()}
        lang = st.selectbox("Your language", list(names), index=list(names).index("ta"), format_func=names.get,
                            key="user_lang", disabled=state()["stage"] == "interview")
        voice = st.selectbox("Voice", config.VOICES[lang], key=f"voice_{lang}")
        st.divider()
        if st.button("Start over", width="stretch"):
            reset()
            st.rerun()
        if missing := missing_keys():
            st.error("Missing API key for: " + ", ".join(missing) + ". Put BODHAN_API_KEY in .env.")
        if not shaping_ok():
            st.warning("Pillow has no libraqm: Indic text on the form may render incorrectly.")
        st.caption("Form images and voice recordings are sent to api.bodhan.ai to be read, transcribed, "
                   "translated and spoken. Answers are never written to disk.")
    return lang, voice


# ------------------------------------------------------------------------------------ 1. upload
def stage_upload() -> None:
    st.subheader("1 · Photograph or upload a blank form")
    left, right = st.columns(2)
    with left:
        up = st.file_uploader("Photo, scan or PDF of the form", type=["png", "jpg", "jpeg", "pdf"])
    with right:
        sample = st.selectbox("…or try a sample form", ["—"] + list(SAMPLES))
        if sample != "—" and not (config.SAMPLE_DATA / SAMPLES[sample]).exists():
            with st.spinner("Drawing the sample forms (first run only)…"):
                ensure_samples(SAMPLES[sample].split(".")[0])
            if not (config.SAMPLE_DATA / SAMPLES[sample]).exists():
                st.error("Could not draw this sample: a font is missing. See the README (Fonts).")
                sample = "—"
    data, name = None, ""
    if up is not None:
        data, name = up.getvalue(), up.name
    elif sample != "—":
        path = config.SAMPLE_DATA / SAMPLES[sample]
        data, name = path.read_bytes(), path.name
        st.image(data, width=360, caption=sample)
    if data and st.button("Read the form", type="primary"):
        try:
            with st.spinner("Reading the form (indic-ocr) and finding the fields…"):
                pages = load_pages(data, name)
                page, info = prepare(pages[0])
                schema = detect_fields(page, client())
        except OcrFailed as e:
            st.error(f"indic-ocr could not read this page. Try a sharper, flatter photo. ({e})")
            return
        except (BodhanError, config.ConfigError) as e:
            st.error(str(e))
            return
        if len(pages) > 1:
            st.info(f"This PDF has {len(pages)} pages; Form Saathi fills the first page.")
        s = state()
        s.update(page=page, schema=schema, info=info, stage="review", source=name)
        st.rerun()


# ------------------------------------------------------------------------------------ 2. review
def stage_review() -> None:
    s = state()
    schema = s["schema"]
    st.subheader("2 · Check the fields")
    st.caption(f"Form language: **{config.LANGUAGES.get(schema.form_language, schema.form_language)}** · "
               f"straightened by {s['info']['deskew_degrees']}° · OCR: {schema.ocr_attempt} · "
               "Untick anything you will fill by hand.")
    left, right = st.columns([1, 1])
    with left:
        st.image(overlay(s["page"], schema), width="stretch",
                 caption="Blue: label · Green: where the answer goes · Orange: tick boxes")
    with right:
        rows = [{"fill": f.include, "label": f.label, "meaning": f.label_en, "kind": f.kind,
                 "where": f"{len(f.options)} tick boxes" if f.options else f"{f.region_type} ×{len(f.regions)}"}
                for f in schema.fields]
        edited = st.data_editor(rows, hide_index=True, width="stretch", key="fields_editor",
                                column_config={
                                    "fill": st.column_config.CheckboxColumn("Fill?"),
                                    "label": st.column_config.TextColumn("On the form", disabled=True),
                                    "meaning": st.column_config.TextColumn("In English"),
                                    "kind": st.column_config.SelectboxColumn("Kind", options=list(KINDS), help=KIND_HELP),
                                    "where": st.column_config.TextColumn("Answer area", disabled=True)})
        for f, row in zip(schema.fields, edited, strict=False):
            f.include, f.label_en, f.kind = bool(row["fill"]), row["meaning"], row["kind"]
        sensitive = [f.label for f in schema.fields if f.kind == "sensitive" and f.include]
        if sensitive:
            st.info("For safety, these are left for handwriting: " + ", ".join(sensitive))
        if st.button("Start the interview", type="primary"):
            s["interview"] = Interview(schema, s["user_lang"], s[f"voice_{s['user_lang']}"], client())
            s["stage"] = "interview"
            st.rerun()


# --------------------------------------------------------------------------------- 3. interview
def stage_interview() -> None:
    s = state()
    iv: Interview = s["interview"]
    if iv.done:
        s["stage"] = "done"
        st.rerun()
    f = iv.current
    a = iv.answers[f.id]
    st.subheader("3 · Answer by voice")
    st.progress(iv.index / max(1, len(iv.queue)), text=f"Question {iv.index + 1} of {len(iv.queue)}")
    left, right = st.columns([1, 1])

    with left:
        try:
            q_native, q_en = iv.question(f)
            q_audio = iv.audio(q_native)
        except BodhanError as e:
            st.error(f"Could not prepare the question: {e}")
            if st.button("Skip this field"):
                iv.skip(f)
                iv.next()
                st.rerun()
            return
        st.markdown(f"#### {q_native}")
        st.caption(f"{q_en}  ·  on the form: “{f.label}”")
        played = s.setdefault("played", set())
        st.audio(q_audio, format="audio/wav", autoplay=f.id not in played)
        played.add(f.id)

        rec = st.audio_input("🎙️ Your answer", key=f"rec_{f.id}_{a.attempts}")
        if rec is not None and a.status == "pending":
            with st.spinner("Listening…"):
                try:
                    iv.hear(f, rec.getvalue())
                except BodhanError as e:
                    st.error(str(e))
            st.rerun()

        if a.status == "heard":
            st.markdown(f"**Heard:** {a.heard or '—'}")
            if a.problem:
                st.warning(iv.say(a.problem))
            else:
                st.success(f"**Will write:** {a.value}")
                try:
                    prompt = iv.confirm_prompt(f)
                    spoken = s.setdefault("played_confirm", set())
                    st.audio(iv.audio(prompt, private=True), format="audio/wav",
                             autoplay=(f.id, a.attempts) not in spoken)
                    spoken.add((f.id, a.attempts))
                    st.caption(prompt)
                except BodhanError as e:
                    st.caption(f"(could not speak the confirmation: {e})")
                yes = st.audio_input("🎙️ Say yes or no", key=f"yn_{f.id}_{a.attempts}")
                if yes is not None:
                    reply = iv.reply_is_yes(yes.getvalue())
                    if reply is None:
                        st.info("I did not catch yes or no — use the buttons.")
                    else:
                        iv.confirm(f, reply)
                        if reply:
                            iv.next()
                        st.rerun()
            c1, c2, c3, c4 = st.columns(4)
            if c1.button("✅ Correct", disabled=bool(a.problem), width="stretch"):
                iv.confirm(f, True)
                iv.next()
                st.rerun()
            if c2.button("🔁 Say again", width="stretch"):
                iv.confirm(f, False)
                st.rerun()
            if a.attempts >= 2 or a.problem:
                typed = c3.text_input("Type it", value=a.value, key=f"type_{f.id}", label_visibility="collapsed")
                if c3.button("⌨️ Save typed", width="stretch") and typed.strip():
                    iv.type_in(f, typed)
                    iv.next()
                    st.rerun()
            if c4.button("⏭ Skip", width="stretch"):
                iv.skip(f)
                iv.next()
                st.rerun()
        elif st.button("⏭ Skip this field"):
            iv.skip(f)
            iv.next()
            st.rerun()

        answered = [(g, iv.answers[g.id]) for g in iv.queue if iv.answers[g.id].status in ("confirmed", "typed")]
        if answered:
            with st.expander(f"Answered so far ({len(answered)})"):
                for g, ans in answered:
                    col1, col2 = st.columns([4, 1])
                    col1.write(f"**{g.label}:** {ans.value}")
                    if col2.button("Change", key=f"chg_{g.id}"):
                        iv.answers[g.id].status = "pending"
                        iv.go_to(g.id)
                        st.rerun()

    with right:
        preview = render(s["page"], iv.schema, iv.values())
        st.image(overlay_current(preview, f), width="stretch", caption="The form as it will be printed")


def overlay_current(img, f):
    from PIL import ImageDraw

    out = img.copy()
    d = ImageDraw.Draw(out)
    for r in (f.regions or [f.label_bbox]):
        d.rectangle(r, outline=(255, 140, 0), width=4)
    for o in f.options:
        if o.box:
            d.rectangle(o.box, outline=(255, 140, 0), width=4)
    return out


# ------------------------------------------------------------------------------------- 4. done
def stage_done() -> None:
    s = state()
    iv: Interview = s["interview"]
    st.subheader("4 · Listen, check, print and sign")
    filled = render(s["page"], iv.schema, iv.values())
    left, right = st.columns([1, 1])
    with left:
        st.image(filled, width="stretch")
    with right:
        if st.button("🔊 Read the whole form to me", type="primary"):
            with st.spinner("Preparing the read-back…"):
                try:
                    s["readback"] = iv.readback_audio()
                except BodhanError as e:
                    st.error(str(e))
        if "readback" in s:
            st.audio(s["readback"], format="audio/wav", autoplay=True)
        for line in iv.readback_sentences():
            st.write("• " + line)
        stem = s["source"].rsplit(".", 1)[0]
        c1, c2, c3 = st.columns(3)
        c1.download_button("PNG", to_png(filled), f"{stem}_filled.png", "image/png", width="stretch")
        c2.download_button("PDF", to_pdf(filled), f"{stem}_filled.pdf", "application/pdf", width="stretch")
        c3.download_button("Answers (JSON)", json.dumps(iv.values(), ensure_ascii=False, indent=2),
                           f"{stem}_answers.json", "application/json", width="stretch")
        todo = [f.label for f in iv.schema.fields if f.include and (f.kind in ("sensitive", "signature", "photo")
                or iv.answers.get(f.id) and iv.answers[f.id].status == "skipped")]
        if todo:
            st.info("Fill by hand: " + ", ".join(todo))
        if st.button("Fix an answer"):
            iv.index = 0
            s["stage"] = "interview"
            st.rerun()


def main() -> None:
    sidebar()
    {"upload": stage_upload, "review": stage_review, "interview": stage_interview, "done": stage_done}[state()["stage"]]()


main()
