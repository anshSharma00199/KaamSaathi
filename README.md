# KAAMSAATHI Prototype

Voice-first fieldwork event capture prototype. Uses React/Vite, FastAPI, PostgreSQL, and Docker Compose.


## Run
1. Copy `.env.example` to `.env` (optional for default local password).
2. From this directory run `docker compose up --build`.
3. Open frontend: http://localhost:5173
4. API docs: http://localhost:8000/docs
5. Health: http://localhost:8000/health

## Prototype caveats
- AI extraction is deterministic mock logic, not a real LLM. The review screen displays this warning.
- Drafts are temporarily held in API memory; browser-side local drafts are saved in localStorage in this starter prototype (not IndexedDB yet).
- Browser speech recognition depends on browser support and network behavior. Manual transcript entry always works.
- This is a demo, not production-ready or suitable for real personal/medical data.
- PostgreSQL tables are created at startup for prototype convenience; production should use Alembic migrations.
