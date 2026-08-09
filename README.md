# 🅿️ LC Parking Chatbot

An intelligent parking space reservation chatbot built with LangChain, RAG, MCP, and Streamlit.

## 🔗 Repository

```text
https://github.com/TarikoDan/lc-parking-chatbot
```
## Tech Stack
- **LLM:** OpenAI GPT-5-nano
- **Framework:** LangChain + LangGraph
- **Vector DB:** ChromaDB
- **SQL Database:** SQLite
- **MCP**: @modelcontextprotocol/server-filesystem
- **MCP** Python Client: langchain-mcp-adapters
- **UI:** Streamlit
- **Evaluation:** RAGAS

## Project Structure
_(see docs/architecture.md)_

## Quick Start

### 1. Prerequisites
- Python 3.11
- OpenAI API key
- Node.js and npm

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
npm ci

cp .env.example .env
# Edit .env and add your API_KEYs
```
### 3. Initialize Databases
```bash
# 1. Set up SQLite schema and seed demo data
python scripts/init_sql_db.py

# 2. Ingest PDF knowledge base into ChromaDB
python scripts/ingest_parking_knowledge.py
```

### 4. MCP
```bash
# Normal unit/component tests.
pytest -m "not mcp_integration" -v

# Local filesystem MCP integration test.
pytest -m mcp_integration -v
```

### 5. Run the Application
```bash
streamlit run app/main.py
```