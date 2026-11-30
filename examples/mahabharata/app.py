"""Minimal Streamlit UI:  streamlit run app.py"""
import streamlit as st

from Bodhan.client import LANGUAGES, answer_to_language, query_to_english
from llm import make_charts

st.title("Knowledge-graph Q&A with charts")
lang = st.selectbox("Language", list(LANGUAGES), format_func=LANGUAGES.get)
question = st.text_input("Ask a question", "Compare the two armies at Kurukshetra")

if st.button("Ask") and question:
    with st.spinner("Thinking..."):
        results = make_charts(query_to_english(question, lang))  # Bodhan: question -> English
    for i, r in enumerate(results):
        if r.get("text"):
            st.write(answer_to_language(r["text"], lang))        # Bodhan: answer -> your language
        elif r["error"]:
            st.error(f"{r['tool']} failed: {r['error']}")
        else:
            st.plotly_chart(r["figure"], key=f"chart{i}")
