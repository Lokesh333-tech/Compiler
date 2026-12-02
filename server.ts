import "dotenv/config";
import express from "express";
import type { Request, Response } from "express";
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { GoogleGenAI, Type } from "@google/genai";
import {
  SAMPLE_PROGRAMS,
  LANGUAGE_CATALOG,
  PASS_CATALOG,
  compilePipeline,
  optimizeProgram,
  generateRecommendations,
  runVMSandboxBenchmark,
  getNodeSystemSnapshot,
} from "./lib/compilerEngine.ts";
import {
  saveServerlessHistory,
  listServerlessHistory,
  getServerlessHistoryById,
  deleteServerlessHistoryById,
  clearServerlessUserHistory,
  loadServerlessDemo,
  getServerlessOverview,
  buildServerlessReport,
  buildServerlessReportCSV,
} from "./lib/serverlessHistory.ts";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.PORT) || 3000;
const PYTHON_SERVICE = path.join(__dirname, "backend", "compiler_service.py");

const HAS_PYTHON = (() => {
  try {
    const res = spawnSync("python3", ["--version"], { stdio: "ignore" });
    return res.status === 0 && fs.existsSync(PYTHON_SERVICE);
  } catch {
    return false;
  }
})();

const HAS_GCC = (() => {
  try {
    const res = spawnSync("gcc", ["--version"], { stdio: "ignore" });
    return res.status === 0;
  } catch {
    return false;
  }
})();

function runPythonBackend<T = Record<string, unknown>>(
  action: string,
  payload: Record<string, unknown> = {}
): Promise<T> {
  return new Promise((resolve, reject) => {
    const child = spawn("python3", [PYTHON_SERVICE], {
      cwd: path.join(__dirname, "backend"),
      env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1" },
    });

    let stdout = "";
    let stderr = "";

    child.stdout.on("data", (chunk: Buffer) => {
      stdout += chunk.toString("utf-8");
    });
    child.stderr.on("data", (chunk: Buffer) => {
      stderr += chunk.toString("utf-8");
    });

    child.on("error", (err) => {
      reject(new Error(`Failed to spawn Python compiler service: ${err.message}`));
    });

    child.on("close", (code) => {
      try {
        const parsed = JSON.parse(stdout.trim() || "{}") as T;
        if (code !== 0 && !stdout.trim()) {
          reject(new Error(stderr || `Python service exited with code ${code}`));
          return;
        }
        resolve(parsed);
      } catch {
        reject(new Error(`Invalid JSON from compiler backend: ${stderr || stdout}`));
      }
    });

    child.stdin.write(JSON.stringify({ action, payload }));
    child.stdin.end();
  });
}

async function enrichRecommendationsWithGemini(
  code: string,
  ruleOutput: {
    features: Record<string, unknown>;
    recommendations: Array<{
      pass_id: string;
      pass_name: string;
      confidence: number;
      priority: string;
      reason: string;
    }>;
  }
) {
  const apiKey = process.env.GEMINI_API_KEY;
  if (!apiKey || apiKey === "MY_GEMINI_API_KEY" || apiKey.trim() === "") {
    return null;
  }

  try {
    const ai = new GoogleGenAI({
      apiKey,
      httpOptions: {
        headers: {
          "User-Agent": "aistudio-build",
        },
      },
    });

    const prompt = `Analyze this C program and the extracted compiler AST/IR structural features. Provide concise, accurate optimization advice for the 5 supported compiler passes (constant_folding, constant_propagation, dead_code_elimination, common_subexpression_elimination, loop_optimization).

C Source Code:
\`\`\`c
${code.slice(0, 4000)}
\`\`\`

Extracted AST/IR Features:
${JSON.stringify(ruleOutput.features, null, 2)}`;

    const response = await Promise.race([
      ai.models.generateContent({
        model: "gemini-4-hydrogen",
        contents: prompt,
        config: {
          systemInstruction:
            "You are a senior LLVM/GCC compiler architect. Only recommend passes justified by the provided C source code and AST/IR features. Be precise and concise.",
          responseMimeType: "application/json",
          responseSchema: {
            type: Type.OBJECT,
            properties: {
              summary: {
                type: Type.STRING,
                description: "A 1-2 sentence technical architectural summary of optimization opportunities.",
              },
              pass_insights: {
                type: Type.ARRAY,
                items: {
                  type: Type.OBJECT,
                  properties: {
                    pass_id: { type: Type.STRING },
                    insight: { type: Type.STRING },
                  },
                },
              },
            },
          },
        },
      }),
      new Promise<never>((_, reject) => setTimeout(() => reject(new Error("Gemini timeout")), 6000)),
    ]);

    const rawText = (response.text ?? "{}").trim();
    return JSON.parse(rawText) as {
      summary?: string;
      pass_insights?: Array<{ pass_id: string; insight: string }>;
    };
  } catch (err) {
    console.warn("Gemini recommendation fallback triggered:", err instanceof Error ? err.message : err);
    return null;
  }
}

async function startServer() {
  const app = express();
  app.disable("x-powered-by");
  app.use(express.json({ limit: "256kb" }));

  // Render & load-balancer health checks
  app.get("/api/health", (_req: Request, res: Response) => {
    res.json({
      status: "ok",
      service: "optiforge-os",
      backend: HAS_PYTHON ? "python-gcc" : "node-vm",
      hasPython: HAS_PYTHON,
      hasGcc: HAS_GCC,
      uptime: Math.round(process.uptime()),
    });
  });

  app.get("/healthz", (_req: Request, res: Response) => {
    res.status(200).json({ status: "ok" });
  });

  // Samples & language capabilities
  app.get("/api/samples", async (_req: Request, res: Response) => {
    try {
      if (HAS_PYTHON) {
        const data = await runPythonBackend("samples");
        res.json(data);
        return;
      }
      res.json({ samples: SAMPLE_PROGRAMS, languages: LANGUAGE_CATALOG, passes: PASS_CATALOG });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Failed to load samples" });
    }
  });

  // Compile endpoint: Lexer -> Parser -> AST -> Semantic Analysis -> TAC IR
  app.post("/api/compile", async (req: Request, res: Response) => {
    try {
      const { code, language = "c" } = (req.body ?? {}) as { code?: string; language?: string };
      if (typeof code !== "string") {
        res.status(400).json({ error: "Field 'code' must be a string." });
        return;
      }
      if (HAS_PYTHON) {
        const result = await runPythonBackend("compile", { code, language });
        res.json(result);
        return;
      }
      res.json(compilePipeline(code, language));
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Compilation failed" });
    }
  });

  // AI Recommendation endpoint (Rule-based AST/IR engine + optional Gemini enrichment)
  app.post("/api/recommend", async (req: Request, res: Response) => {
    try {
      const { code, language = "c" } = (req.body ?? {}) as { code?: string; language?: string };
      if (typeof code !== "string") {
        res.status(400).json({ error: "Field 'code' must be a string." });
        return;
      }

      let ruleResult: {
        success: boolean;
        error?: string;
        engine?: string;
        features?: Record<string, unknown>;
        detected_patterns?: Array<Record<string, unknown>>;
        recommendations?: Array<{
          pass_id: string;
          pass_name: string;
          confidence: number;
          priority: string;
          reason: string;
        }>;
        recommended_pass_ids?: string[];
      };

      if (HAS_PYTHON) {
        ruleResult = await runPythonBackend("recommend", { code, language });
      } else {
        const comp = compilePipeline(code, language);
        if (!comp.success || !comp.ast || !comp.ir) {
          res.json({
            success: false,
            error: "Fix compilation errors before generating recommendations.",
            compile: comp,
          });
          return;
        }
        const rec = generateRecommendations(comp.ast, comp.symbols, comp.ir);
        ruleResult = { success: true, ...rec };
      }

      if (!ruleResult.success) {
        res.json(ruleResult);
        return;
      }

      const geminiEnrichment = await enrichRecommendationsWithGemini(code, {
        features: ruleResult.features ?? {},
        recommendations: ruleResult.recommendations ?? [],
      });

      if (geminiEnrichment && ruleResult.recommendations) {
        const insightMap = new Map(
          (geminiEnrichment.pass_insights ?? []).map((p) => [p.pass_id, p.insight])
        );
        const mergedRecs = ruleResult.recommendations.map((rec) => ({
          ...rec,
          ai_note: insightMap.get(rec.pass_id) ?? undefined,
        }));
        res.json({
          ...ruleResult,
          engine: "Gemini 4 Hydrogen + AST/IR Analyzer",
          ai_summary: geminiEnrichment.summary ?? null,
          recommendations: mergedRecs,
        });
        return;
      }

      res.json(ruleResult);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Recommendation failed" });
    }
  });

  // Optimize endpoint: Applies selected passes, transforms AST & IR, persists history
  app.post("/api/optimize", async (req: Request, res: Response) => {
    try {
      const {
        code,
        language = "c",
        program_name = "program.c",
        passes,
        save = true,
      } = (req.body ?? {}) as {
        code?: string;
        language?: string;
        program_name?: string;
        passes?: string[];
        save?: boolean;
      };
      if (typeof code !== "string") {
        res.status(400).json({ error: "Field 'code' must be a string." });
        return;
      }
      if (HAS_PYTHON) {
        const result = await runPythonBackend("optimize", {
          code,
          language,
          program_name,
          passes,
          save,
        });
        res.json(result);
        return;
      }

      const comp = compilePipeline(code, language);
      if (!comp.success || !comp.ast || !comp.ir) {
        res.json({ success: false, error: "Source code contains compilation errors.", compile: comp });
        return;
      }
      const opt = optimizeProgram(code, comp.ast, comp.ir, passes);
      const rec = generateRecommendations(comp.ast, comp.symbols, comp.ir);
      let history_id: number | null = null;
      if (save) {
        const applied = opt.pass_results.filter((p) => p.applied).map((p) => p.name);
        history_id = saveServerlessHistory({
          program_name,
          language,
          original_code: code,
          optimized_code: opt.optimized_code,
          applied_passes: applied,
          recommendations: rec.recommendations,
          original_ir_text: comp.ir.text,
          optimized_ir_text: opt.optimized_ir.text,
          benchmark: null,
          execution_time_ms: null,
          memory_kb: null,
          improvement_pct: null,
          status: "Optimized",
          is_demo: false,
        });
      }
      res.json({
        success: true,
        history_id,
        compile: comp,
        optimization: opt,
        recommendations: { success: true, ...rec },
      });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Optimization failed" });
    }
  });

  // Benchmark endpoint: Sandboxed gcc compile & rlimit execution (with VM fallback if gcc absent)
  app.post("/api/benchmark", async (req: Request, res: Response) => {
    try {
      const {
        original_code,
        optimized_code,
        runs = 5,
        compiler_flag = "-O0",
        program_name = "benchmark.c",
        applied_passes = [],
        recommendations = [],
        original_ir_text = "",
        optimized_ir_text = "",
        save = true,
      } = (req.body ?? {}) as Record<string, unknown>;

      if (typeof original_code !== "string" || typeof optimized_code !== "string") {
        res.status(400).json({ error: "Fields 'original_code' and 'optimized_code' are required." });
        return;
      }

      if (HAS_PYTHON && HAS_GCC) {
        const result = await runPythonBackend("benchmark", {
          original_code,
          optimized_code,
          runs,
          compiler_flag,
          program_name,
          applied_passes,
          recommendations,
          original_ir_text,
          optimized_ir_text,
          save,
        });
        res.json(result);
        return;
      }

      const bench = runVMSandboxBenchmark(original_code, optimized_code, Number(runs) || 5);
      let history_id: number | null = null;
      if (bench.success && save) {
        history_id = saveServerlessHistory({
          program_name: String(program_name),
          language: "c",
          original_code,
          optimized_code,
          applied_passes: Array.isArray(applied_passes) ? (applied_passes as string[]) : [],
          recommendations: Array.isArray(recommendations) ? (recommendations as Array<Record<string, unknown>>) : [],
          original_ir_text: String(original_ir_text),
          optimized_ir_text: String(optimized_ir_text),
          benchmark: bench,
          execution_time_ms: bench.optimized?.execution_time_ms ?? null,
          memory_kb: bench.optimized?.memory_rss_kb ?? null,
          improvement_pct: bench.deltas?.execution_time_improvement_pct ?? null,
          status: "Benchmarked",
          is_demo: false,
        });
      }
      res.json({ ...bench, history_id });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Benchmark failed" });
    }
  });

  // Real OS Linux /proc monitor snapshot
  app.get("/api/monitor", async (_req: Request, res: Response) => {
    try {
      if (HAS_PYTHON) {
        const snapshot = await runPythonBackend("monitor");
        res.json(snapshot);
        return;
      }
      res.json(getNodeSystemSnapshot());
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Monitor read failed" });
    }
  });

  // Dashboard Overview summary
  app.get("/api/overview", async (req: Request, res: Response) => {
    try {
      const includeDemo = req.query.include_demo !== "false";
      if (HAS_PYTHON) {
        const data = await runPythonBackend("overview", { include_demo: includeDemo });
        res.json(data);
        return;
      }
      res.json({
        overview: getServerlessOverview(includeDemo),
        system: getNodeSystemSnapshot(),
      });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Overview fetch failed" });
    }
  });

  // History endpoints
  app.get("/api/history", async (req: Request, res: Response) => {
    try {
      const includeDemo = req.query.include_demo !== "false";
      if (HAS_PYTHON) {
        const data = await runPythonBackend("history_list", { include_demo: includeDemo });
        res.json(data);
        return;
      }
      res.json({ items: listServerlessHistory(includeDemo) });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "History list failed" });
    }
  });

  app.get("/api/history/:id", async (req: Request, res: Response) => {
    try {
      const id = Number(req.params.id);
      if (!Number.isInteger(id) || id <= 0) {
        res.status(400).json({ error: "Invalid history ID." });
        return;
      }
      if (HAS_PYTHON) {
        const data = await runPythonBackend<{ item?: unknown; error?: string }>("history_get", { id });
        if (data.error) {
          res.status(404).json(data);
          return;
        }
        res.json(data);
        return;
      }
      const item = getServerlessHistoryById(id);
      if (!item) {
        res.status(404).json({ error: `History record #${id} not found.` });
        return;
      }
      res.json({ item });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "History fetch failed" });
    }
  });

  app.delete("/api/history/:id", async (req: Request, res: Response) => {
    try {
      const id = Number(req.params.id);
      if (!Number.isInteger(id) || id <= 0) {
        res.status(400).json({ error: "Invalid history ID." });
        return;
      }
      if (HAS_PYTHON) {
        const data = await runPythonBackend("history_delete", { id });
        res.json(data);
        return;
      }
      res.json({ deleted: deleteServerlessHistoryById(id) });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Delete failed" });
    }
  });

  app.post("/api/history/clear", async (_req: Request, res: Response) => {
    try {
      if (HAS_PYTHON) {
        const data = await runPythonBackend("history_clear");
        res.json(data);
        return;
      }
      res.json({ cleared: clearServerlessUserHistory() });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Clear failed" });
    }
  });

  // Explicitly labeled Demonstration Mode loader
  app.post("/api/demo/load", async (_req: Request, res: Response) => {
    try {
      if (HAS_PYTHON) {
        const data = await runPythonBackend("load_demo");
        res.json(data);
        return;
      }
      res.json(loadServerlessDemo());
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Failed to load demo data" });
    }
  });

  // Report generation endpoint (JSON or CSV)
  app.get("/api/reports/:id", async (req: Request, res: Response) => {
    try {
      const id = Number(req.params.id);
      const format = String(req.query.format || "json").toLowerCase();
      if (!Number.isInteger(id) || id <= 0) {
        res.status(400).json({ error: "Invalid report ID." });
        return;
      }
      if (HAS_PYTHON) {
        const data = await runPythonBackend<{
          report?: Record<string, unknown>;
          csv?: string;
          filename?: string;
          error?: string;
        }>("report", { id, format });

        if (data.error) {
          res.status(404).json(data);
          return;
        }

        if (format === "csv" && data.csv) {
          res.setHeader("Content-Type", "text/csv; charset=utf-8");
          res.setHeader(
            "Content-Disposition",
            `attachment; filename="${data.filename || `optiforge_report_${id}.csv`}"`
          );
          res.send(data.csv);
          return;
        }

        res.json(data);
        return;
      }

      const report = buildServerlessReport(id);
      if (!report) {
        res.status(404).json({ error: `Report #${id} not found.` });
        return;
      }
      if (format === "csv") {
        res.setHeader("Content-Type", "text/csv; charset=utf-8");
        res.setHeader("Content-Disposition", `attachment; filename="optiforge_report_${id}.csv"`);
        res.send(buildServerlessReportCSV(report));
        return;
      }
      res.json({ report });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Report generation failed" });
    }
  });

  // Ensure unknown /api/* paths always return JSON 404 rather than HTML
  app.all("/api/*", (_req: Request, res: Response) => {
    res.status(404).json({ error: "API endpoint not found." });
  });

  // Vite dev middleware in development, static bundle in production
  if (process.env.NODE_ENV !== "production") {
    const { createServer: createViteServer } = await import("vite");
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: "spa",
    });
    app.use(vite.middlewares);
  } else {
    const distDir = path.join(__dirname, "dist");
    if (fs.existsSync(distDir)) {
      app.use(express.static(distDir, { maxAge: "1h" }));
      app.get("*", (_req: Request, res: Response) => {
        res.sendFile(path.join(distDir, "index.html"));
      });
    } else {
      app.get("*", (_req: Request, res: Response) => {
        res.status(503).send("Production build missing. Run `npm run build` before starting the server.");
      });
    }
  }

  app.listen(PORT, "0.0.0.0", () => {
    console.log(
      `OptiForge-OS listening on http://0.0.0.0:${PORT} (engine: ${
        HAS_PYTHON && HAS_GCC ? "Python + GCC" : HAS_PYTHON ? "Python + VM Sandbox" : "Node + VM Sandbox"
      })`
    );
  });
}

startServer().catch((err) => {
  console.error("Server startup error:", err);
  process.exit(1);
});
