# 🅿️ LC Parking Chatbot

An intelligent parking space reservation chatbot built with LangChain, LangGraph, RAG, and Streamlit.

## 🔗 Repository

```text
https://github.com/TarikoDan/lc-parking-chatbot
```
## Tech Stack
- **LLM:** OpenAI GPT-5-nano
- **Framework:** LangChain + LangGraph
- **Vector DB:** ChromaDB
- **SQL Database:** SQLite
- **UI:** Streamlit
- **Evaluation:** RAGAS

## Project Structure
_(see docs/architecture.md)_

## Quick Start

### 1. Prerequisites
- Python 3.11
- OpenAI API key

### 2. Setup
```bash
git clone https://github.com/TarikoDan/lc-parking-chatbot
cd lc-parking-chatbot

python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
# Edit .env and add your API_KEYs