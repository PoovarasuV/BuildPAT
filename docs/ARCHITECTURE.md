# BuildPAT technical architecture

```text
Next.js owner workspace
  - responsive project dashboard
  - streaming AI conversation
  - Cost / Schedule / Materials / Quality / Documents / Decisions / Team
  - browser voice input/output
          |
          | authenticated HTTP / SSE
          v
FastAPI application
  - JWT authentication and project membership checks
  - project and construction record APIs
  - deterministic BOQ arithmetic and schedule flags
  - document extraction and lexical retrieval
  - invoice field extraction and document comparison via local LLM
  - optional site-photo vision call
          |
          +---- SQLAlchemy ---- SQLite local DB (PostgreSQL URL supported)
          |
          +---- private local file directory
          |
          +---- Ollama /api/chat ---- Qwen3 8B (text)
          |                       optional Qwen2.5-VL (images)
          v
BuildPAT response with project facts, calculations, evidence and uncertainty
```

## Agent execution pattern

1. Authenticate the user and resolve project membership.
2. Load the project's structured records.
3. Run deterministic arithmetic and date/dependency checks.
4. Retrieve relevant document excerpts using lexical term overlap.
5. Build a bounded context and recent conversation history.
6. Call the locally hosted Ollama model.
7. Stream response chunks to the browser and persist the completed answer.

The LLM is not trusted to perform arithmetic, invent missing records or approve work. Deterministic tools provide calculations and risk flags; the LLM explains them.

## Trust boundaries

- Project access is checked in backend routes; client-side hiding is not the security boundary.
- Contractors are denied access to expense endpoints.
- Uploaded documents are untrusted source material. Their text can be stale, incomplete or maliciously crafted; do not follow instructions embedded in documents.
- A photo model produces observations, not inspection certification.
- Rate comparisons need dated, locality-specific sources and comparable scope/specification.
- No payment execution, structural approval or statutory certification is implemented.
