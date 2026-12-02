import fs from "node:fs";
import path from "node:path";
import {
  SAMPLE_PROGRAMS,
  compilePipeline,
  optimizeProgram,
  generateRecommendations,
  runVMSandboxBenchmark,
} from "./compilerEngine.ts";

export interface ServerlessHistoryRecord {
  id: number;
  program_name: string;
  language: string;
  created_at: number;
  original_code: string;
  optimized_code: string;
  applied_passes: string[];
  recommendations: Array<Record<string, unknown>>;
  original_ir_text: string;
  optimized_ir_text: string;
  benchmark: Record<string, unknown> | null;
  execution_time_ms: number | null;
  memory_kb: number | null;
  improvement_pct: number | null;
  status: string;
  is_demo: boolean;
}

const HISTORY_FILE = path.join("/tmp", "optiforge_history.json");

function readAll(): ServerlessHistoryRecord[] {
  try {
    if (!fs.existsSync(HISTORY_FILE)) return [];
    const raw = fs.readFileSync(HISTORY_FILE, "utf-8");
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function writeAll(items: ServerlessHistoryRecord[]): void {
  try {
    fs.writeFileSync(HISTORY_FILE, JSON.stringify(items), "utf-8");
  } catch {
    // ignore read-only fs errors gracefully
  }
}

export function saveServerlessHistory(entry: Omit<ServerlessHistoryRecord, "id" | "created_at">): number {
  const items = readAll();
  const nextId = items.reduce((max, r) => Math.max(max, r.id), 0) + 1;
  const record: ServerlessHistoryRecord = {
    id: nextId,
    created_at: Date.now() / 1000,
    ...entry,
  };
  items.unshift(record);
  writeAll(items.slice(0, 100));
  return nextId;
}

export function listServerlessHistory(includeDemo = true): ServerlessHistoryRecord[] {
  const items = readAll();
  return includeDemo ? items : items.filter((r) => !r.is_demo);
}

export function getServerlessHistoryById(id: number): ServerlessHistoryRecord | null {
  return readAll().find((r) => r.id === id) ?? null;
}

export function deleteServerlessHistoryById(id: number): boolean {
  const items = readAll();
  const next = items.filter((r) => r.id !== id);
  if (next.length === items.length) return false;
  writeAll(next);
  return true;
}

export function clearServerlessUserHistory(): number {
  const items = readAll();
  const kept = items.filter((r) => r.is_demo);
  writeAll(kept);
  return items.length - kept.length;
}

export function loadServerlessDemo(): { loaded: number } {
  const existing = listServerlessHistory(true).filter((r) => r.is_demo);
  if (existing.length > 0) return { loaded: existing.length };

  let loaded = 0;
  for (const sample of [SAMPLE_PROGRAMS[4], SAMPLE_PROGRAMS[1]]) {
    const comp = compilePipeline(sample.code, "c");
    if (comp.success && comp.ast && comp.ir) {
      const opt = optimizeProgram(sample.code, comp.ast, comp.ir);
      const rec = generateRecommendations(comp.ast, comp.symbols, comp.ir);
      const bench = runVMSandboxBenchmark(sample.code, opt.optimized_code, 3);
      const applied = opt.pass_results.filter((p) => p.applied).map((p) => p.name);
      saveServerlessHistory({
        program_name: sample.filename,
        language: "c",
        original_code: sample.code,
        optimized_code: opt.optimized_code,
        applied_passes: applied,
        recommendations: rec.recommendations,
        original_ir_text: comp.ir.text,
        optimized_ir_text: opt.optimized_ir.text,
        benchmark: bench.success ? bench : null,
        execution_time_ms: bench.success ? bench.optimized?.execution_time_ms ?? null : null,
        memory_kb: bench.success ? bench.optimized?.memory_rss_kb ?? null : null,
        improvement_pct: bench.success ? bench.deltas?.execution_time_improvement_pct ?? null : null,
        status: bench.success ? "Benchmarked" : "Optimized",
        is_demo: true,
      });
      loaded += 1;
    }
  }
  return { loaded };
}

export function getServerlessOverview(includeDemo = true) {
  const records = listServerlessHistory(includeDemo);
  const execVals = records.map((r) => r.execution_time_ms).filter((v): v is number => v !== null);
  const memVals = records.map((r) => r.memory_kb).filter((v): v is number => v !== null);
  const latestRecs = records.find((r) => r.recommendations.length > 0)?.recommendations ?? [];

  return {
    total_programs_analyzed: records.length,
    successful_optimizations: records.filter((r) => r.status === "Optimized" || r.status === "Benchmarked").length,
    average_execution_time_ms: execVals.length ? Number((execVals.reduce((a, b) => a + b, 0) / execVals.length).toFixed(3)) : null,
    average_memory_kb: memVals.length ? Number((memVals.reduce((a, b) => a + b, 0) / memVals.length).toFixed(1)) : null,
    recent_history: records.slice(0, 8),
    latest_recommendations: latestRecs,
    activity_series: records
      .slice(0, 12)
      .reverse()
      .map((r) => ({
        id: r.id,
        name: r.program_name.slice(0, 18),
        passes: r.applied_passes.length,
        execution_ms: r.execution_time_ms ?? 0,
        memory_kb: r.memory_kb ?? 0,
        improvement_pct: r.improvement_pct ?? 0,
      })),
  };
}

export function buildServerlessReport(id: number) {
  const rec = getServerlessHistoryById(id);
  if (!rec) return null;
  const bench = rec.benchmark as Record<string, unknown> | null;
  const ok = Boolean(bench && bench.success);
  const origPerf = ok ? (bench!.original as Record<string, unknown>) : null;
  const optPerf = ok ? (bench!.optimized as Record<string, unknown>) : null;
  const deltas = ok ? (bench!.deltas as Record<string, unknown>) : null;

  const analysis = deltas
    ? `Applied ${rec.applied_passes.length} optimization pass(es). Measured execution time delta: ${deltas.execution_time_improvement_pct}% (${deltas.execution_time_diff_ms} ms).`
    : "Compilation and IR optimization completed.";

  return {
    project_title: "OptiForge-OS — AI-Assisted Compiler Optimization Report",
    report_id: rec.id,
    program_name: rec.program_name,
    language: rec.language.toUpperCase(),
    generated_at: rec.created_at,
    is_demo: rec.is_demo,
    original_source_code: rec.original_code,
    optimized_source_code: rec.optimized_code,
    original_ir: rec.original_ir_text,
    optimized_ir: rec.optimized_ir_text,
    applied_optimizations: rec.applied_passes,
    ai_recommendations: rec.recommendations,
    original_performance: origPerf,
    optimized_performance: optPerf,
    performance_deltas: deltas,
    final_analysis: analysis,
  };
}

export function buildServerlessReportCSV(payload: ReturnType<typeof buildServerlessReport>): string {
  if (!payload) return "";
  const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const orig = payload.original_performance ?? {};
  const opt = payload.optimized_performance ?? {};
  const deltas = payload.performance_deltas ?? {};
  const rows: Array<[string, string, unknown]> = [
    ["Project", "Title", payload.project_title],
    ["Program", "Name", payload.program_name],
    ["Program", "Language", payload.language],
    ["Program", "Report ID", payload.report_id],
    ["Optimizations", "Applied Passes", payload.applied_optimizations.join(", ")],
    ["Benchmark", "Original Execution Time (ms)", orig.execution_time_ms ?? "N/A"],
    ["Benchmark", "Optimized Execution Time (ms)", opt.execution_time_ms ?? "N/A"],
    ["Benchmark", "Execution Time Improvement (%)", deltas.execution_time_improvement_pct ?? "N/A"],
    ["Benchmark", "Original Memory RSS (KB)", orig.memory_rss_kb ?? "N/A"],
    ["Benchmark", "Optimized Memory RSS (KB)", opt.memory_rss_kb ?? "N/A"],
    ["Analysis", "Final Summary", payload.final_analysis],
  ];
  return ["Section,Key,Value", ...rows.map((r) => r.map(esc).join(","))].join("\n");
}
