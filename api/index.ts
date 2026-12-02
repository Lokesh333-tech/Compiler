import express from "express";
import type { Request, Response } from "express";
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
} from "../lib/compilerEngine.ts";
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
} from "../lib/serverlessHistory.ts";

const app = express();
app.use((req, _res, next) => {
  if (req.body !== undefined) {
    (req as unknown as { _body?: boolean })._body = true;
  }
  next();
});
app.use(express.json({ limit: "256kb" }));

async function enrichWithGemini(
  code: string,
  features: Record<string, unknown>
): Promise<{ summary?: string; pass_insights?: Array<{ pass_id: string; insight: string }> } | null> {
  const apiKey = process.env.GEMINI_API_KEY;
  if (!apiKey || apiKey === "MY_GEMINI_API_KEY" || apiKey.trim() === "") return null;
  try {
    const ai = new GoogleGenAI({
      apiKey,
      httpOptions: { headers: { "User-Agent": "aistudio-build" } },
    });
    const response = await Promise.race([
      ai.models.generateContent({
        model: "gemini-4-hydrogen",
        contents: `Analyze this C program and extracted AST/IR features.\n\nC Source:\n\`\`\`c\n${code.slice(0, 4000)}\n\`\`\`\n\nFeatures:\n${JSON.stringify(features, null, 2)}`,
        config: {
          systemInstruction:
            "You are a senior LLVM/GCC compiler architect. Recommend only passes justified by the provided C source code and AST/IR features.",
          responseMimeType: "application/json",
          responseSchema: {
            type: Type.OBJECT,
            properties: {
              summary: { type: Type.STRING },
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
      new Promise<never>((_, reject) => setTimeout(() => reject(new Error("Gemini timeout")), 5000)),
    ]);
    return JSON.parse((response.text ?? "{}").trim());
  } catch {
    return null;
  }
}

app.get("/api/samples", (_req: Request, res: Response) => {
  res.json({ samples: SAMPLE_PROGRAMS, languages: LANGUAGE_CATALOG, passes: PASS_CATALOG });
});

app.post("/api/compile", (req: Request, res: Response) => {
  const { code, language = "c" } = (req.body ?? {}) as { code?: string; language?: string };
  if (typeof code !== "string") {
    res.status(400).json({ error: "Field 'code' must be a string." });
    return;
  }
  res.json(compilePipeline(code, language));
});

app.post("/api/recommend", async (req: Request, res: Response) => {
  const { code, language = "c" } = (req.body ?? {}) as { code?: string; language?: string };
  if (typeof code !== "string") {
    res.status(400).json({ error: "Field 'code' must be a string." });
    return;
  }
  const comp = compilePipeline(code, language);
  if (!comp.success || !comp.ast || !comp.ir) {
    res.json({ success: false, error: "Fix compilation errors before generating recommendations.", compile: comp });
    return;
  }
  const rec = generateRecommendations(comp.ast, comp.symbols, comp.ir);
  const gemini = await enrichWithGemini(code, rec.features);
  if (gemini) {
    const map = new Map((gemini.pass_insights ?? []).map((p) => [p.pass_id, p.insight]));
    res.json({
      success: true,
      ...rec,
      engine: "Gemini 4 Hydrogen + AST/IR Analyzer",
      ai_summary: gemini.summary ?? null,
      recommendations: rec.recommendations.map((r) => ({ ...r, ai_note: map.get(r.pass_id) })),
    });
    return;
  }
  res.json({ success: true, ...rec });
});

app.post("/api/optimize", (req: Request, res: Response) => {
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
});

app.post("/api/benchmark", (req: Request, res: Response) => {
  const {
    original_code,
    optimized_code,
    runs = 5,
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
});

app.get("/api/monitor", (_req: Request, res: Response) => {
  res.json(getNodeSystemSnapshot());
});

app.get("/api/overview", (req: Request, res: Response) => {
  const includeDemo = req.query.include_demo !== "false";
  res.json({
    overview: getServerlessOverview(includeDemo),
    system: getNodeSystemSnapshot(),
  });
});

app.get("/api/history", (req: Request, res: Response) => {
  const includeDemo = req.query.include_demo !== "false";
  res.json({ items: listServerlessHistory(includeDemo) });
});

app.get("/api/history/:id", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const item = getServerlessHistoryById(id);
  if (!item) {
    res.status(404).json({ error: `History record #${id} not found.` });
    return;
  }
  res.json({ item });
});

app.delete("/api/history/:id", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  res.json({ deleted: deleteServerlessHistoryById(id) });
});

app.post("/api/history/clear", (_req: Request, res: Response) => {
  res.json({ cleared: clearServerlessUserHistory() });
});

app.post("/api/demo/load", (_req: Request, res: Response) => {
  res.json(loadServerlessDemo());
});

app.get("/api/reports/:id", (req: Request, res: Response) => {
  const id = Number(req.params.id);
  const format = String(req.query.format || "json").toLowerCase();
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
});

export default app;
