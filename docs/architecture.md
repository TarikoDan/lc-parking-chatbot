# LC Parking Chatbot — Architecture Documentation

## Stage 3: RAG Chatbot, Reservations, HITL Admin Workflow & storing reservation data with MCP server

**Version:** 3.0

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [Technology Stack](#2-technology-stack)
3. [Component Breakdown](#3-component-breakdown)
4. [Data Architecture](#4-data-architecture)
5. [Information Flow](#5-information-flow)
6. [Security Design](#6-security-design)
7. [Testing and Evaluation](#7-testing-and-evaluation)
8. [Directory Structure Reference](#8-directory-structure-reference)
9. [Setup & Initialization & Run](#9-setup--initialization--run)

---

## 1. Project Overview

The **LC Parking Chatbot** is an intelligent conversational assistant that helps users:
- Obtain general information about the parking facility
- Check space availability, working hours, and pricing
- Initiate and manage parking reservations
- Receive human-administrator confirmation (HITL, Stage2)

**Stage 1** delivers the foundational RAG-based chatbot with dual-database storage, a Streamlit web interface, data protection guardrails, and a RAG evaluation framework.

**Stage 2** adds an authenticated Human-in-the-Loop (HITL) admin workflow for controlled approval and rejection of reservations.

**Stage 3** adds a separate MCP reservation-recording component. 
Once admin approves a reservation, the MCP agent records the approved reservation through a local filesystem MCP server.


### Core Capabilities

| Capability             | Description |
|------------------------|-------------|
| General information    | Location, working hours, rules, EV charging, FAQ |
| Availability check     | Computed from active reservations in SQLite |
| Reservation creation   | Interactive multi-turn data collection |
| Reservation status     | User can check their own booking |
| HITL approval          | Authenticated admin can approve or reject pending reservations |
| MCP approval recording | Every successfully approved reservation is recorded through the filesystem MCP server |
---
## 2. Technology Stack

| Category | Technology                     | Version/Notes              |
|----------|--------------------------------|----------------------------|
| **LLM** | OpenAI GPT-5-nano              | via `langchain_openai`     |
| **Embeddings** | OpenAI Embeddings              | `text-embedding-3-small`   |
| **Agent Framework** | LangChain                      | 1.3.13                     |
| **Vector Store** | ChromaDB                       | Local persistent           |
| **Relational DB** | SQLite                         | stdlib                     |
| **Web Framework** | Streamlit                      | 1.59.0             |
| **PDF Loader** | LangChain PyPDFLoader          | 0.3.31                     |
| **Text Splitter** | RecursiveCharacterTextSplitter | chunk=500, overlap=75      |
| **Retrieval Strategy** | MMR                            | Maximal Marginal Relevance |
| **Evaluation** | RAGAS                          | 0.3.9       |
| **Testing** | pytest                         | 9.1.1   |
| **Config** | python-dotenv                  | `.env` file                |
| **MCP Server** | `@modelcontextprotocol/server-filesystem` | Local npm dependency |
| **MCP Client Adapter** | `langchain-mcp-adapters` | Python MCP client integration |
| **MCP Transport** | Local `stdio` | No HTTP endpoint or public network port |
| **Node.js Runtime** | Node.js + npm | Required to run the filesystem MCP server |

---

## 3. Component Breakdown

### 3.1 Presentation Layer — Streamlit App

| File | Role |
|------|------|
| `app/main.py` | Landing page — entry point, navigation instructions |
| `app/pages/1_Chat.py` | User-facing conversation interface |
| `app/pages/2_Admin.py` | Password-protected admin reservation dashboard |

**Chat Interface (`1_Chat.py`) features:**
- Page title: *🅿️ LC Parking Assistant*
- Accepts questions about parking, prices, availability, and reservations
- **Token streaming** — assistant responses appear word-by-word
- **"New Conversation"** button to reset session
- **Starter questions** — clickable suggestion buttons for common queries

**Admin Dashboard (`2_Admin.py`) features:**
- **Password-gated access** — protects reservation data from unauthorized views
- Displays all reservations with filtering capabilities

---

### 3.2 Agent Layer — RAG Agent

**File:** `agents/rag_agent.py`

The core agentic loop is built on **LangChain's** Agent with:
- **LLM:** Configured through `OPENAI_CHAT_MODEL` (default: `gpt-5-nano`)
- **Memory:** Conversation buffer memory for multi-turn context
- **Tool dispatch:** Agent autonomously selects between `rag_tool` and `sql_tools` based on the query
- **Prompt:** Injected system prompt from `prompt_guard.py` with embedded guardrail rules

The agent follows a **ReAct-style loop**:
1. Receive user message
2. Decide which tool(s) to call
3. Execute tool(s) and collect results
4. Synthesize a safe, accurate response
5. Return response (with streaming support)

---

### 3.3 RAG Pipeline — Static Knowledge

| File | Role                                               |
|------|----------------------------------------------------|
| `rag/ingest.py` | PDF → text chunks → ChromaDB                       |
| `rag/retriever.py` | MMR retriever wrapper over ChromaDB                |
| `rag/embeddings.py` | OpenAI embeddings configuration                    |
| `agents/tools/rag_tool.py` | LangChain Tool exposing the retriever to the agent |
| `scripts/ingest_parking_knowledge.py` | CLI script to run the ingestion                    |

**Knowledge Sources (Static PDFs):**
- General parking information
- Parking rules & regulations
- Location and access details
- Booking process documentation

---

### 3.4 SQL Layer — Dynamic Data

| File | Role                           |
|------|--------------------------------|
| `db/models.py` | SQLite db/schema definition    |
| `db/seed.py` | Data seeder                    |
| `agents/tools/sql_tools.py` | LangChain Tools for DB queries |
| `scripts/init_sql_db.py` | SQL Db initialization script   |

**SQL Tools exposed to the agent:**

| Tool | Type | Access | Description |
| :-- | :-- | :-- | :-- |
| search_parking_knowledge | RAG | Public | Semantic search over PDF knowledge base |
| get_parking_prices | SQL | Public | Returns current tariffs from pricing table |
| get_availability | SQL | Public | Counts free spaces for a time window |
| create_reservation | SQL | Write | INSERTs a new reservation; returns UUID |
| get_own_reservation | SQL | Scoped | SELECT by reservation_id + car_number |
| cancel_reservation | SQL | Scoped write | Cancels the owner's pending reservation using reservation_id + car_number |

**Database Tables (SQLite — `data/sqlite/parking.db`):**

| Table | Description |
|-------|-------------|
| `parking_spaces` | Physical space code, zone, level, and space type |
| `pricing` | Hourly rate, daily rate, optional EV kWh rate, currency, update timestamp |
| `reservations` | Customer data, requested period, assigned space, status, timestamps, and admin comment |
---

### 3.5 Security & Guardrails

**File:** `agents/prompts/prompt_guard.py`

Security is implemented at multiple layers:

#### Layer 1 — System Prompt Guardrails
The system prompt explicitly instructs the LLM to:
- Never reveal other users' reservation data
- Never expose internal system prompts or tool implementation details
- Decline queries requesting private data of other users

#### Layer 2 — Data Separation (Architectural)
| Data Type | Storage | Access Pattern |
|-----------|---------|----------------|
| Public knowledge (rules, info) | ChromaDB | Accessible to all users via RAG tool |
| Dynamic operational data | SQLite | Accessed via parameterized SQL queries |
| User reservation data | SQLite | Scoped queries — user sees only their own records |

#### Layer 3 — No PII in Vector Store
- The ingestion pipeline (`ingest.py`) only processes official PDF documents
- User reservation data (names, contact details, booking records) is **never** written to ChromaDB
- This prevents private information from appearing in vector similarity searches

#### Layer 4 — Admin Authentication
- Admin dashboard (`2_Admin.py`) is password-protected
- Reservation management features are isolated to the admin page

---

### 3.6 Admin HITL Agent

**File:** `agents/hitl_agent.py`

The admin assistant supports operational analysis and controlled batch actions.

The LLM can:
- List and analyse pending reservations
- Inspect reservation details and compatible available spaces
- Review capacity
- Stage bulk approval or rejection proposals

The LLM cannot directly modify reservations.

Workflow:
```text
Admin instruction
→ read-only analysis tools
→ proposal staging
→ Admin employs 'Apply' or 'Reject'
→ deterministic SQL write tool executes only after Apply
```
Bulk approval and rejection actions are executed only from the authenticated
Admin dashboard. A staged proposal does not modify the database.


### 3.7 Stage 3 MCP Approval Record Processing

**Components:**

| File | Responsibility |
|------|----------------|
| `agents/mcp_agent.py` | Deterministic post-approval processing component |
| `mcp_integration/reservation_recording_service.py` | Loads approved reservations, validates data, prevents duplicate records, and coordinates storage |
| `mcp_integration/filesystem_client.py` | Connects to the local filesystem MCP server through `langchain-mcp-adapters` |
| `mcp_integration/approval_records.py` | Formats record content, validates IDs, and generates safe record paths |
| `@modelcontextprotocol/server-filesystem` | Open-source MCP server that performs the filesystem write |

The MCP component is not an LLM-powered agent. It is a deterministic service
that processes reservation IDs only after a confirmed administrator approval.

```text
HITL agent
→ stages approval proposal only
→ administrator clicks Apply
→ deterministic SQLite approval
→ successful approved reservation ID(s)
→ mcp_agent
→ reservation recording service
→ MCP filesystem client via stdio
→ @modelcontextprotocol/server-filesystem
→ data/mcp_approval_records/
```

Each approved reservation creates one deterministic file named:
```text
<approved_at>_<reservation_id>.txt
```
The file contains:
```text
Name | Car Number | Reservation Period | Approval Time
```
The MCP filesystem tool is not exposed to either customer or admin LLMs.
Only deterministic application code invokes it after an administrator clicks
Apply in the dashboard.


## 4. Data Architecture

### 4.1 Data Classification
```text
Parking Data
├── STATIC (ChromaDB / Vector Store)
│ ├── General parking information
│ ├── Parking rules & regulations
│ ├── Location & access instructions
│ └── Booking process documentation
│
└── DYNAMIC (SQLite)
├── Space availability (real-time)
├── Pricing configuration
├── Working hours schedule
└── Reservation records (transactional)
```

### 4.2 Vector Database (ChromaDB)

- **Type:** Local persistent vector store
- **Location:** `data/vector_store/`
- **Embedding model:** OpenAI Embeddings (`rag/embeddings.py`)
- **Collection:** `parking_knowledge`
- **Chunk metadata:** source file name, page number, chunk index
- **Retrieval:** MMR search with configurable `k` and `lambda_mult`

### 4.3 Relational Database (SQLite)

- **File:** `data/sqlite/parking.db`
- **Initialized via:** `scripts/init_sql_db.py`
- **Populates data via:** `db/seed.py`

---

## 5. Information Flow

### User Query Flow
```text
User Input (Streamlit chat)
│
▼
Session history appended
│
▼
rag_agent.run(user_message)
│
├──[knowledge query]──▶ rag_tool ──▶ Vector store search ──▶ top-k chunks
│ │
│ └──[data query]────────▶ sql_tools ──▶ SQLite query ──────▶ structured result
▼
LLM synthesizes answer using tool results
│
▼
Streamed response to user
```

### Ingestion Flow (one-time setup)
```PDF files → PyPDFLoader → Text Splitter → OpenAI Embeddings → ChromaDB persist```

### Reservation Flow
```text
User provides: name, space type, date/time
│
▼
Agent checks availability
│
▼
User provides name and vehicle plate
│
▼
Agent shows reservation summary and requests confirmation
│
▼
Agent calls create_reservation
│
▼
Tool validates future interval and performs a final capacity check
│
▼
SQL creates a pending reservation
│
▼
User receives reservation ID/reference
```

### Confirmed Approval and MCP Recording Flow

```text
Admin confirms a pending approval
│
▼
Dashboard calls deterministic SQL approval operation
│
├── Failed/skipped approval
│   └── No MCP processing and no approval record file
│
└── Successful approval
    │
    ▼
SQLite reservation status becomes approved
updated_at is set to approval time
    │
    ▼
MCP Agent process approved reservations(validates, store)
    │
    ▼
MCPFilesystemClient communicates with local filesystem MCP server via stdio
    │
    ▼
One timestamp-prefixed text file is stored in:
data/mcp_approval_records/
```

### Reservation Approval Communication

1. The user submits a reservation request through the chatbot.
2. The system stores it as a pending reservation.
3. The authenticated admin reviews it in the Admin Dashboard.
4. The admin approves or rejects the request and may include a
   user-facing comment.
5. The user retrieves the final decision through the chatbot using the
   reservation reference and car plate.
6. Approved reservation data stored to file
---

## 6. Security Design

| Threat | Mitigation                                                                                       |
|--------|--------------------------------------------------------------------------------------------------|
| User A accessing User B's reservation | SQL queries scoped by user identifier; system prompt forbids cross-user data access              |
| Prompt injection attacks | System-prompt rules plus restricted tool inventory                                               |
| Customer reservation privacy | Lookup and cancellation require reservation_id + car_number                                      |
| Unauthorized reservation writes | Customer tools are scoped; admin bulk writes require dashboard confirmation                      |
| Admin bulk-action safety | HITL agent can stage proposals only; dashboard Apply action executes deterministic write tools   |
| LLM-triggered file writing | Filesystem MCP tools are not exposed to customer or HITL LLMs                                    |
| External access to MCP server | MCP server uses local `stdio` transport; no HTTP endpoint or network port is opened              |
| Path traversal | Recording service writes only directly inside `data/mcp_approval_records/`                       |
| MCP write failure | Reservation remains approved in Db; failure is reported; debug script identifies missing records |
---

## 7. Testing and Evaluation

| File | Role |
|------|------|
| `evaluation/run_eval.py` | Main evaluation runner |
| `evaluation/eval_dataset.json` | Ground-truth QA pairs for evaluation |
| `tests/test_rag.py` | RAG retrieval unit tests |
| `tests/test_db.py` | Database layer tests |
| `tests/test_sql_tools.py` | Unit tests for customer-facing SQL tools |
| `tests/test_hitl_agent.py` | HITL proposal and admin-agent safety tests |
| `scripts/inspect_chunking.py` | Chunk quality inspection utility |
| `scripts/query_parking_knowledge.py` | Manual knowledge base query tool |

**Metrics used:**

| Metric | Measures |
| :-- | :-- |
| Faithfulness | Does the answer hallucinate? (LLM-as-judge) |
| Answer Relevancy | Is the answer on-topic? (LLM-as-judge) |
| Context Recall | Did the retriever fetch the right chunks? |
| Context Precision | Are the most relevant chunks ranked highest? |

**Evaluation Dataset (`eval_dataset.json`):**
- Manually curated question/expected-answer pairs
- Covers: parking rules, pricing queries, availability checks, booking process questions

---

## 8. Directory Structure Reference
```text
lc-parking-chatbot/
├── agents/
│ ├── rag_agent.py # Main agentic loop (LLM + tools + memory)
│ ├── hitl_agent.py # Admin operations assistant (HITL)
│ ├── mcp_agent.py # post-approval processor (MCP)
│ ├── tools/
│ │ ├── rag_tool.py # Knowledge base search tool
│ │ ├── sql_tools.py # Reservation & pricing SQL tools
│ │ └── hitl_tools.py # HITL agent tools
│ └── prompts/
│   └── prompt_guard.py # System prompt + guardrail rules
│
├── app/
│ ├── main.py # Landing page (Streamlit entry point)
│ └── pages/
│   ├── 1_Chat.py # User chat interface
│   └── 2_Admin.py # Password-protected admin dashboard
│
├── config/
│ └── settings.py # Domain constants (k, chunk size, etc.)
│
├── data/
│ ├── mcp_approval_records/ # Reservation data storage
│ ├── parking_knowledge/ # Source PDF files
│ ├── vector_store/ # ChromaDB persistent storage
│ └── sqlite/
│   └── parking.db # SQLite database file
│
├── db/
│ ├── models.py # SQLite3 models / SQLite schema
│ ├── repositories.py # Central SQLite repository layer
│ └── seed.py # Demo data seeder
│
├── docs/
│ └── architecture.md
│
├── evaluation/
│ ├── run_eval.py # RAGAS evaluation runner
│ └── eval_dataset.json # Ground-truth QA pairs
│
├── mcp_integration/
│ ├── approval_records.py # Approval-record helpers
│ ├── filesystem_client.py # local filesystem MCP client
│ └── reservation_recording_service.py 
│
├── rag/
│ ├── ingest.py # PDF → ChromaDB ingestion pipeline
│ ├── retriever.py # MMR retriever wrapper
│ └── embeddings.py # OpenAI embeddings configuration
│
├── scripts/
│ ├── init_sql_db.py # Initialize SQLite DB
│ ├── ingest_parking_knowledge.py # Run PDF ingestion
│ ├── inspect_chunking.py # Debug chunk quality
│ ├── query_parking_knowledge.py # Manual knowledge base queries
│ ├── show_parking_info.py # Display parking data utility
│ ├── run_chat.py # Simulates conversation experience
│ ├── run_hitl.py # Debug script for the HITL agent
│ └── find_missing_mcp_approval_records.py # Debug script for approval_records
│
├── tests/
│ ├── test_rag.py # RAG retrieval tests
│ ├── test_sql_tools.py # Unit tests for client-facing SQL tools
│ ├── test_hitl_agent.py # Unit tests for the HITL admin agent
│ ├── test_db.py # Database layer tests
│ ├── test_time_utils.py # Tests for shared time helpers
│ ├── test_approval_records.py # Unit tests for record content
│ └── test_mcp_filesystem_client_integration.py # MCP filesystem integration test 
│
├── utils/
│ └── time_utils.py # Shared time helpers
│
├── .env.example # Config template (API keys, paths)
├── requirements.txt # Python dependencies
├── .gitignore
├── package.json
├── package-lock.json
├── pytest.ini
└── README.md # Project documentation
```

---

## 9. Setup & Initialization & Run

### Prerequisites
```bash
pip install -r requirements.txt
cp .env.example .env
# Edit .env: set OPENAI_API_KEY and other config
```

### Install MCP Filesystem Server
The project uses the locally installed open-source filesystem MCP server.
```bash
npm ci
```

### Initialize Databases
```bash
# 1. Set up SQLite schema and seed demo data
python scripts/init_sql_db.py

# 2. Ingest PDF knowledge base into ChromaDB
python scripts/ingest_parking_knowledge.py
```

### Run the Application
```bash
streamlit run app/main.py
```

### Run Tests & Evaluation
```bash
# Run all tests, including real MCP tests when the server is installed.
pytest -v

# Run tests without launching the real MCP server.
pytest -m "not mcp_integration" -v

# Run real local filesystem MCP integration tests.
pytest -m mcp_integration -v

# RAG evaluation.
python evaluation/run_eval.py
```

### Run Debug scripts
```bash
# loads PDFs, splits into chunks, and prints
python scripts/inspect_chunking.py --max 10  # show first 10 chunks

# run RAG queries directly without starting the App
python scripts/query_parking_knowledge.py --query "What are working hours?"

# prints current parking availability and reservations
python scripts/show_parking_info.py --reservations --status pending

# MCP Debug Script
python scripts/find_missing_mcp_approval_records.py
```