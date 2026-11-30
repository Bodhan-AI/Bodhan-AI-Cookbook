# Knowledge-graph Q&A with charts

Ask a question in English, Hindi or Telugu and get a written answer plus charts, all from a small knowledge graph.

**Bodhan models:** `indic-translate`
**Languages shown:** English, Hindi, Telugu
**Format:** Streamlit app

Demo video: [Watch on Google Drive](https://drive.google.com/file/d/17TSyvJ8NY7R_c5ZUcl-HeLwcujo422Xq/view?usp=sharing)

## What it does

You type a question in your language. The app answers it from a knowledge graph (the sample one is about the Mahabharata) and draws the charts that best explain the answer. The answer comes back in the language you asked in.

It is useful as a pattern for any question-answering app over structured knowledge: retrieval without a vector database, an LLM that picks charts by itself, and Indic-language support through a single API.

## How it works

1. `Bodhan/client.py` translates the question to English (`indic-translate`).
2. `graph_rag.py` (vectorless Graph RAG): an LLM walks `mahabharata_graph.json` level by level, choosing the relevant keys by name, and collects the text it reaches as context.
3. `llm.py` gives the context and the 24 chart functions in `charts/` to a Groq-hosted LLM as tools; the LLM writes the answer and picks the charts and their data.
4. The answer is translated back to your language with Bodhan and shown with the Plotly charts in `app.py`.

## Setup

Requires Python 3.10+.

```bash
cd examples/mahabharata
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then add your keys
```

Keys: Bodhan from https://console.bodhan.ai, Groq from https://console.groq.com.

## Run

```bash
streamlit run app.py
```

Pick a language, type a question, click **Ask**. Command-line check without the UI: `python llm.py "Compare the two armies at Kurukshetra"`.

## Files

| File | Purpose |
|---|---|
| `app.py` | Streamlit UI |
| `llm.py` | Retrieval + LLM tool calling that builds the charts |
| `graph_rag.py` | Vectorless Graph RAG |
| `keypool.py` | Rotates Groq API keys |
| `Bodhan/client.py` | Bodhan API client (translate) |
| `charts/` | Plotly chart functions the LLM can call |
| `mahabharata_graph.json` | Sample knowledge graph |
