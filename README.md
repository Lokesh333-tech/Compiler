# OptiForge-OS

**AI-Assisted Compiler Optimization for CPU, Memory, and System Resource Efficiency**

OptiForge-OS is a full-stack compiler engineering platform that couples a C front-end (lexer, recursive-descent parser, AST generator, scoped semantic analyzer, Three-Address Code IR lowering), multi-pass optimization engine, AI pass recommender, live OS resource monitoring, and isolated GCC sandbox benchmarking.

## Core Architecture

- **Frontend**: React 19, TypeScript, Tailwind CSS, Monaco Editor, Recharts, jsPDF
- **Server**: Express (Node.js 22+) orchestrating the Python compiler pipeline and real OS `/proc` telemetry, with automatic VM sandbox fallback if `gcc` or `python3` is absent
- **Compiler & Optimizer**:
  - Lexical & syntactic analysis (`lexer.py`, `parser.py`)
  - AST reconstruction & scoped semantic verification (`ast_generator.py`, `semantic_analyzer.py`)
  - Three-Address Code (TAC) IR generator (`ir_generator.py`)
  - Multi-pass optimizer: Constant Folding, Constant Propagation, Common Subexpression Elimination (CSE), Loop-Invariant Code Motion (LICM), and Dead Code Elimination (`optimizer.py`)
  - Rule-based AST/IR analyzer with optional server-side `GEMINI_API_KEY` enrichment (`ai_recommender.py`, `server.ts`)
- **Benchmarking & Persistence**: Isolated `gcc` execution with CPU/memory `rlimit` isolation (`benchmark_service.py`) and SQLite report persistence (`report_service.py`)

---

## Deploying to Render

### Option 1: Docker Web Service / Blueprint (Recommended — includes GCC & Python)

1. Push this repository to GitHub or GitLab.
2. In the [Render Dashboard](https://dashboard.render.com), click **New + → Blueprint** (uses `render.yaml`) or **New + → Web Service** and select **Docker**.
3. Configure optional environment variables if desired:
   - `GEMINI_API_KEY`: Optional server-side API key for enriched architectural notes.
   - `OPTIFORGE_DB_PATH`: Optional path on a Render Persistent Disk (e.g., `/var/data/optiforge.db`).
4. Set Health Check Path to `/api/health` and deploy.

### Option 2: Native Node.js Web Service

- **Build Command**: `npm install && npm run build`
- **Start Command**: `npm start`
- **Health Check Path**: `/api/health`
- Uses Node 22+ (`engines.node >= 22.18.0`) and automatically falls back to the built-in TypeScript compiler & VM benchmark sandbox if `python3` or `gcc` is not available on the host.

---

## Local Development

```bash
npm install
npm run dev
```

Open `http://localhost:3000`.
