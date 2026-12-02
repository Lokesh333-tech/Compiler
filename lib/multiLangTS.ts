import type { ASTNode, CompilerDiagnostic, IRInstruction, SymbolEntry, Token } from "./compilerEngine.ts";

const CPP_KEYWORDS = new Set([
  "auto", "bool", "break", "case", "catch", "char", "class", "const", "constexpr",
  "continue", "default", "delete", "do", "double", "else", "enum", "explicit",
  "extern", "false", "float", "for", "friend", "goto", "if", "inline", "int",
  "long", "mutable", "namespace", "new", "noexcept", "nullptr", "operator",
  "override", "private", "protected", "public", "register", "return", "short",
  "signed", "sizeof", "static", "struct", "switch", "template", "this", "throw",
  "true", "try", "typedef", "typename", "union", "unsigned", "using", "virtual",
  "void", "volatile", "while", "size_t", "string", "vector",
]);

const JAVA_KEYWORDS = new Set([
  "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char",
  "class", "const", "continue", "default", "do", "double", "else", "enum",
  "extends", "false", "final", "finally", "float", "for", "goto", "if",
  "implements", "import", "instanceof", "int", "interface", "long", "native",
  "new", "null", "package", "private", "protected", "public", "return",
  "short", "static", "strictfp", "super", "switch", "synchronized", "this",
  "throw", "throws", "transient", "true", "try", "void", "volatile", "while",
  "String", "System", "Math", "var",
]);

export const CPP_EXTRA_BUILTINS = new Set([
  "std", "cout", "cin", "cerr", "endl", "vector", "string", "map", "set",
  "sort", "min", "max", "swap", "push_back", "size", "length", "abs", "sqrt", "pow",
  "INT_MAX", "INT_MIN", "NULL", "nullptr",
]);

export const JAVA_EXTRA_BUILTINS = new Set([
  "System", "out", "in", "err", "println", "print", "printf", "Math", "abs",
  "max", "min", "sqrt", "pow", "floor", "ceil", "round", "Integer", "Double",
  "String", "Arrays", "Scanner", "length", "args", "null", "true", "false",
]);

const MULTI_OPS = [
  "::", "<<=", ">>=", "...",
  "++", "--", "==", "!=", "<=", ">=", "&&", "||",
  "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<", ">>", "->",
];
const SINGLE_OPS = new Set("+-*/%=<>!&|^~?:");
const PUNCT = new Set("(){}[];,.");

export function tokenizeGenericTS(source: string, language: "cpp" | "java"): { tokens: Token[]; errors: CompilerDiagnostic[] } {
  const kw = language === "cpp" ? CPP_KEYWORDS : JAVA_KEYWORDS;
  const tokens: Token[] = [];
  const errors: CompilerDiagnostic[] = [];
  const n = source.length;
  let i = 0;
  let line = 1;
  let col = 1;
  let tid = 1;

  while (i < n) {
    const ch = source[i];
    if (ch === " " || ch === "\t" || ch === "\r") {
      i += 1;
      col += 1;
      continue;
    }
    if (ch === "\n") {
      i += 1;
      line += 1;
      col = 1;
      continue;
    }
    if (source.startsWith("//", i)) {
      const startCol = col;
      let end = source.indexOf("\n", i);
      if (end === -1) end = n;
      tokens.push({ id: tid++, type: "COMMENT", value: source.slice(i, end), line, column: startCol });
      col += end - i;
      i = end;
      continue;
    }
    if (source.startsWith("/*", i)) {
      const startLine = line;
      const startCol = col;
      const end = source.indexOf("*/", i + 2);
      if (end === -1) {
        errors.push({ stage: "lexer", message: "Unterminated multi-line comment", line: startLine, column: startCol, severity: "error" });
        break;
      }
      const text = source.slice(i, end + 2);
      tokens.push({ id: tid++, type: "COMMENT", value: text, line: startLine, column: startCol });
      for (const c of text) {
        if (c === "\n") {
          line += 1;
          col = 1;
        } else {
          col += 1;
        }
      }
      i = end + 2;
      continue;
    }
    if (ch === "#" && language === "cpp") {
      const startLine = line;
      const startCol = col;
      let j = i;
      while (j < n) {
        const end = source.indexOf("\n", j);
        if (end === -1) {
          j = n;
          break;
        }
        const seg = source.slice(j, end).replace(/\r$/, "");
        line += 1;
        col = 1;
        j = end + 1;
        if (!seg.endsWith("\\")) break;
      }
      tokens.push({ id: tid++, type: "PREPROCESSOR", value: source.slice(i, j).trim(), line: startLine, column: startCol });
      i = j;
      continue;
    }
    if (ch === '"') {
      const startLine = line;
      const startCol = col;
      let j = i + 1;
      let closed = false;
      while (j < n) {
        if (source[j] === "\\" && j + 1 < n) {
          j += 2;
          continue;
        }
        if (source[j] === '"') {
          closed = true;
          j += 1;
          break;
        }
        if (source[j] === "\n") break;
        j += 1;
      }
      if (!closed) {
        errors.push({ stage: "lexer", message: "Unterminated string literal", line: startLine, column: startCol, severity: "error" });
        i = j;
        continue;
      }
      tokens.push({ id: tid++, type: "STRING_LITERAL", value: source.slice(i, j), line: startLine, column: startCol });
      col += j - i;
      i = j;
      continue;
    }
    if (ch === "'") {
      const startLine = line;
      const startCol = col;
      let j = i + 1;
      while (j < n) {
        if (source[j] === "\\" && j + 1 < n) {
          j += 2;
          continue;
        }
        if (source[j] === "'") {
          j += 1;
          break;
        }
        j += 1;
      }
      tokens.push({ id: tid++, type: "CHAR_LITERAL", value: source.slice(i, j), line: startLine, column: startCol });
      col += j - i;
      i = j;
      continue;
    }
    if (/\d/.test(ch) || (ch === "." && i + 1 < n && /\d/.test(source[i + 1]))) {
      const startCol = col;
      const m = source
        .slice(i)
        .match(/^(?:0[xX][0-9a-fA-F]+[uUlL]*|0[bB][01]+[uUlL]*|\d+\.\d+(?:[eE][+-]?\d+)?[fFlLdD]?|\.\d+(?:[eE][+-]?\d+)?[fFlLdD]?|\d+(?:[eE][+-]?\d+)?[uUlLfFdD]*)/);
      const val = m ? m[0] : ch;
      const tokType = (val.includes(".") || val.toLowerCase().includes("e")) && !val.toLowerCase().startsWith("0x") ? "FLOAT_LITERAL" : "INT_LITERAL";
      tokens.push({ id: tid++, type: tokType, value: val, line, column: startCol });
      col += val.length;
      i += val.length;
      continue;
    }
    if (/[A-Za-z_]/.test(ch)) {
      const startCol = col;
      const m = source.slice(i).match(/^[A-Za-z_][A-Za-z0-9_]*/);
      const val = m ? m[0] : ch;
      tokens.push({ id: tid++, type: kw.has(val) ? "KEYWORD" : "IDENTIFIER", value: val, line, column: startCol });
      col += val.length;
      i += val.length;
      continue;
    }
    const matchedOp = MULTI_OPS.find((op) => source.startsWith(op, i));
    if (matchedOp) {
      tokens.push({ id: tid++, type: "OPERATOR", value: matchedOp, line, column: col });
      col += matchedOp.length;
      i += matchedOp.length;
      continue;
    }
    if (SINGLE_OPS.has(ch)) {
      tokens.push({ id: tid++, type: "OPERATOR", value: ch, line, column: col });
      col += 1;
      i += 1;
      continue;
    }
    if (PUNCT.has(ch)) {
      tokens.push({ id: tid++, type: "PUNCTUATOR", value: ch, line, column: col });
      col += 1;
      i += 1;
      continue;
    }
    errors.push({ stage: "lexer", message: `Unexpected character '${ch}'`, line, column: col, severity: "error" });
    col += 1;
    i += 1;
  }

  return { tokens, errors };
}

export function preprocessCppOrJavaTS(
  sourceCode: string,
  language: "cpp" | "java"
): { normCode: string; headers: string[]; className: string | null } {
  const headers: string[] = [];
  let className: string | null = null;
  const outLines: string[] = [];

  for (const ln of sourceCode.split("\n")) {
    const trimmed = ln.trim();
    if (language === "cpp" && (trimmed.startsWith("#include") || trimmed.startsWith("using namespace"))) {
      headers.push(trimmed);
      outLines.push("");
      continue;
    }
    if (language === "java" && (trimmed.startsWith("package ") || trimmed.startsWith("import "))) {
      headers.push(trimmed);
      outLines.push("");
      continue;
    }
    outLines.push(ln);
  }

  let body = outLines.join("\n");
  if (language === "cpp") {
    body = body.replace(/\bstd::/g, "");
    body = body.replace(/\bconstexpr\b/g, "const");
    body = body.replace(/\bnullptr\b/g, "NULL");
    body = body.replace(/\bcout\s*<<\s*([^;]+);/g, (_m, chain: string) => {
      const parts = chain
        .split("<<")
        .map((p) => p.trim())
        .filter(Boolean)
        .map((p) => (p === "endl" ? '"\\n"' : p));
      return `cout(${parts.join(", ")});`;
    });
    body = body.replace(/\bcin\s*>>\s*([^;]+);/g, (_m, chain: string) => {
      const parts = chain.split(">>").map((p) => p.trim()).filter(Boolean);
      return `cin(${parts.join(", ")});`;
    });
  } else {
    const clsMatch = body.match(/\b(?:public\s+)?class\s+([A-Za-z_]\w*)\s*\{/);
    if (clsMatch && clsMatch.index !== undefined) {
      className = clsMatch[1];
      const startIdx = clsMatch.index + clsMatch[0].length;
      let depth = 1;
      let pos = startIdx;
      while (pos < body.length && depth > 0) {
        if (body[pos] === "{") depth += 1;
        else if (body[pos] === "}") depth -= 1;
        pos += 1;
      }
      if (depth === 0) {
        const lineOffset = "\n".repeat(body.slice(0, startIdx).split("\n").length - 1);
        body = lineOffset + body.slice(startIdx, pos - 1);
      }
    }
    body = body.replace(/\b(public|private|protected|final)\s+/g, "");
    body = body.replace(/\bboolean\b/g, "bool");
    body = body.replace(/\bString\s*\[\s*\]\s*(\w+)/g, "char *$1[]");
    body = body.replace(/\bString\b/g, "const char *");
    body = body.replace(/\bSystem\.out\.println\b/g, "println");
    body = body.replace(/\bSystem\.out\.print\b/g, "print");
    body = body.replace(/\bMath\./g, "");
    body = body.replace(/\bnull\b/g, "NULL");
  }

  return { normCode: body, headers, className };
}

export function renderOptimizedCppOrJavaTS(
  renderedC: string,
  language: "cpp" | "java",
  headers: string[],
  className: string | null
): string {
  const bodyLines = renderedC.split("\n").filter((ln) => !ln.trim().startsWith("#include"));
  let codeBody = bodyLines.join("\n").trim();

  if (language === "cpp") {
    codeBody = codeBody.replace(/\bcout\(([^;)]*)\);/g, (_m, rawArgs: string) => {
      const parts = rawArgs
        .split(",")
        .map((a) => a.trim())
        .filter(Boolean)
        .map((a) => (a === '"\\n"' || a === "'\\n'" ? "endl" : a));
      return `cout << ${parts.join(" << ")};`;
    });
    codeBody = codeBody.replace(/\bcin\(([^;)]*)\);/g, (_m, rawArgs: string) => {
      const parts = rawArgs.split(",").map((a) => a.trim()).filter(Boolean);
      return `cin >> ${parts.join(" >> ")};`;
    });
    const hdr = headers.length ? headers.join("\n") : "#include <iostream>\nusing namespace std;";
    return `${hdr}\n\n${codeBody}\n`;
  }

  codeBody = codeBody.replace(/\bprintln\s*\(/g, "System.out.println(");
  codeBody = codeBody.replace(/\bprint\s*\(/g, "System.out.print(");
  codeBody = codeBody.replace(/\bbool\b/g, "boolean");
  codeBody = codeBody.replace(/\bchar\s*\*(\w+)\[\]/g, "String[] $1");
  codeBody = codeBody.replace(/\bconst\s+char\s*\*/g, "String");
  codeBody = codeBody.replace(/\bNULL\b/g, "null");
  codeBody = codeBody.replace(
    /^(?!\s*(?:if|for|while|switch|return|else)\b)(?:static\s+)?(void|int|long|double|float|boolean|String)\s+(\w+\s*\()/gm,
    "public static $1 $2"
  );
  const indented = codeBody
    .split("\n")
    .map((ln) => (ln.trim() ? `    ${ln}` : ""))
    .join("\n");
  const hdr = headers.length ? `${headers.join("\n")}\n\n` : "";
  return `${hdr}public class ${className || "Main"} {\n${indented}\n}\n`;
}

// =========================================================================
// Python Front-End (Indentation-Aware Lexer + Recursive-Descent AST + Emitter)
// =========================================================================

const PY_KEYWORDS = new Set([
  "def", "return", "if", "elif", "else", "for", "while", "in", "break", "continue",
  "pass", "and", "or", "not", "True", "False", "None", "import", "from", "as",
]);

const PY_BUILTINS = new Set([
  "print", "input", "range", "len", "int", "float", "str", "abs", "min", "max", "sum", "pow",
  "round", "__name__", "__main__",
]);

export function tokenizePythonTS(source: string): { tokens: Token[]; errors: CompilerDiagnostic[] } {
  const tokens: Token[] = [];
  const errors: CompilerDiagnostic[] = [];
  const lines = source.split("\n");
  const indentStack = [0];
  let tid = 1;

  for (let idx = 0; idx < lines.length; idx++) {
    const lineNum = idx + 1;
    const raw = lines[idx].replace(/\r$/, "");
    const stripped = raw.trim();
    if (!stripped || stripped.startsWith("#")) continue;

    let indent = 0;
    while (indent < raw.length && raw[indent] === " ") indent += 1;
    if (indent < raw.length && raw[indent] === "\t") {
      errors.push({ stage: "lexer", message: "Use spaces for Python indentation", line: lineNum, column: indent + 1, severity: "error" });
      break;
    }

    const topIndent = indentStack[indentStack.length - 1];
    if (indent > topIndent) {
      indentStack.push(indent);
      tokens.push({ id: tid++, type: "INDENT", value: "<INDENT>", line: lineNum, column: 1 });
    } else {
      while (indent < indentStack[indentStack.length - 1]) {
        indentStack.pop();
        tokens.push({ id: tid++, type: "DEDENT", value: "<DEDENT>", line: lineNum, column: 1 });
      }
      if (indent !== indentStack[indentStack.length - 1]) {
        errors.push({ stage: "lexer", message: "Inconsistent Python indentation", line: lineNum, column: 1, severity: "error" });
        break;
      }
    }

    let i = indent;
    while (i < raw.length) {
      const ch = raw[i];
      if (ch === " ") {
        i += 1;
        continue;
      }
      if (ch === "#") break;
      if (ch === '"' || ch === "'") {
        const q = ch;
        const startCol = i + 1;
        let j = i + 1;
        let closed = false;
        while (j < raw.length) {
          if (raw[j] === "\\" && j + 1 < raw.length) {
            j += 2;
            continue;
          }
          if (raw[j] === q) {
            closed = true;
            j += 1;
            break;
          }
          j += 1;
        }
        if (!closed) {
          errors.push({ stage: "lexer", message: "Unterminated Python string literal", line: lineNum, column: startCol, severity: "error" });
          break;
        }
        tokens.push({ id: tid++, type: "STRING_LITERAL", value: raw.slice(i, j), line: lineNum, column: startCol });
        i = j;
        continue;
      }
      if (/\d/.test(ch)) {
        const m = raw.slice(i).match(/^(?:\d+\.\d+|\d+)/);
        const val = m ? m[0] : ch;
        tokens.push({ id: tid++, type: val.includes(".") ? "FLOAT_LITERAL" : "INT_LITERAL", value: val, line: lineNum, column: i + 1 });
        i += val.length;
        continue;
      }
      if (/[A-Za-z_]/.test(ch)) {
        const m = raw.slice(i).match(/^[A-Za-z_][A-Za-z0-9_]*/);
        const val = m ? m[0] : ch;
        tokens.push({ id: tid++, type: PY_KEYWORDS.has(val) ? "KEYWORD" : "IDENTIFIER", value: val, line: lineNum, column: i + 1 });
        i += val.length;
        continue;
      }
      const pyOps = ["//=", "**=", "==", "!=", "<=", ">=", "+=", "-=", "*=", "/=", "%=", "//", "**", "->"];
      const matched = pyOps.find((op) => raw.startsWith(op, i));
      if (matched) {
        tokens.push({ id: tid++, type: "OPERATOR", value: matched, line: lineNum, column: i + 1 });
        i += matched.length;
        continue;
      }
      if ("+-*/%=<>!&|^~".includes(ch)) {
        tokens.push({ id: tid++, type: "OPERATOR", value: ch, line: lineNum, column: i + 1 });
        i += 1;
        continue;
      }
      if ("()[]:,.".includes(ch)) {
        tokens.push({ id: tid++, type: "PUNCTUATOR", value: ch, line: lineNum, column: i + 1 });
        i += 1;
        continue;
      }
      errors.push({ stage: "lexer", message: `Unexpected character '${ch}'`, line: lineNum, column: i + 1, severity: "error" });
      i += 1;
    }
    tokens.push({ id: tid++, type: "NEWLINE", value: "<NEWLINE>", line: lineNum, column: raw.length + 1 });
  }

  while (indentStack.length > 1) {
    indentStack.pop();
    tokens.push({ id: tid++, type: "DEDENT", value: "<DEDENT>", line: lines.length, column: 1 });
  }

  return { tokens, errors };
}

export class PythonParserTS {
  tokens: Token[];
  pos = 0;
  errors: CompilerDiagnostic[] = [];

  constructor(tokens: Token[]) {
    this.tokens = tokens;
  }

  peek(offset = 0): Token | null {
    const idx = this.pos + offset;
    return idx >= 0 && idx < this.tokens.length ? this.tokens[idx] : null;
  }

  advance(): Token | null {
    const t = this.peek();
    if (t) this.pos += 1;
    return t;
  }

  match(type: string, value?: string): boolean {
    const t = this.peek();
    if (!t || t.type !== type) return false;
    if (value !== undefined && t.value !== value) return false;
    return true;
  }

  consumeNewlines() {
    while (this.match("NEWLINE")) this.advance();
  }

  parseProgram(): ASTNode {
    const topStmts: ASTNode[] = [];
    const funcs: ASTNode[] = [];
    while (this.peek()) {
      this.consumeNewlines();
      if (!this.peek()) break;
      const st = this.parseStmt();
      if (st) {
        if (st.nodeType === "FunctionDecl") funcs.push(st);
        else topStmts.push(st);
      } else {
        this.advance();
      }
    }
    if (topStmts.length > 0) {
      funcs.push({
        nodeType: "FunctionDecl",
        line: topStmts[0].line ?? 1,
        returnType: "void",
        name: "__module__",
        params: [],
        body: { nodeType: "Block", line: topStmts[0].line ?? 1, statements: topStmts },
      });
    }
    return { nodeType: "Program", line: 1, includes: [], defines: [], declarations: funcs };
  }

  parseBlock(line: number): ASTNode {
    if (!this.match("INDENT")) {
      this.errors.push({ stage: "parser", message: "Expected indented Python block", line, column: 1, severity: "error" });
      return { nodeType: "Block", line, statements: [] };
    }
    this.advance();
    const stmts: ASTNode[] = [];
    while (this.peek() && !this.match("DEDENT")) {
      this.consumeNewlines();
      if (this.match("DEDENT") || !this.peek()) break;
      const s = this.parseStmt();
      if (s) stmts.push(s);
      else this.advance();
    }
    if (this.match("DEDENT")) this.advance();
    return { nodeType: "Block", line, statements: stmts };
  }

  parseStmt(): ASTNode | null {
    const t = this.peek();
    if (!t) return null;
    if (t.type === "KEYWORD" && t.value === "def") {
      this.advance();
      const nameTok = this.advance();
      const fnName = nameTok?.value ?? "fn";
      if (this.match("PUNCTUATOR", "(")) this.advance();
      const params: ASTNode[] = [];
      while (this.peek() && !this.match("PUNCTUATOR", ")")) {
        const p = this.advance();
        if (p && p.type === "IDENTIFIER") params.push({ nodeType: "Param", line: p.line, varType: "auto", name: p.value, arraySuffix: "" });
        if (this.match("PUNCTUATOR", ",")) this.advance();
      }
      if (this.match("PUNCTUATOR", ")")) this.advance();
      if (this.match("PUNCTUATOR", ":")) this.advance();
      this.consumeNewlines();
      const body = this.parseBlock(t.line);
      return { nodeType: "FunctionDecl", line: t.line, returnType: "auto", name: fnName, params, body };
    }

    if (t.type === "KEYWORD" && t.value === "if") {
      return this.parseIfChain();
    }

    if (t.type === "KEYWORD" && t.value === "while") {
      this.advance();
      const cond = this.parseExpr();
      if (this.match("PUNCTUATOR", ":")) this.advance();
      this.consumeNewlines();
      const body = this.parseBlock(t.line);
      return { nodeType: "WhileStmt", line: t.line, condition: cond, body };
    }

    if (t.type === "KEYWORD" && t.value === "for") {
      this.advance();
      const loopVar = this.advance()?.value ?? "i";
      if (this.match("KEYWORD", "in")) this.advance();
      const iterExpr = this.parseExpr();
      if (this.match("PUNCTUATOR", ":")) this.advance();
      this.consumeNewlines();
      const body = this.parseBlock(t.line);
      let startExpr: ASTNode = { nodeType: "Literal", line: t.line, value: 0, literalType: "int" };
      let endExpr: ASTNode = iterExpr;
      if (iterExpr.nodeType === "CallExpr" && iterExpr.callee === "range") {
        const args = (iterExpr.arguments as ASTNode[]) ?? [];
        if (args.length >= 2) {
          startExpr = args[0];
          endExpr = args[1];
        } else if (args.length === 1) {
          endExpr = args[0];
        }
      }
      return {
        nodeType: "ForStmt",
        line: t.line,
        init: { nodeType: "VarDecl", line: t.line, varType: "int", name: loopVar, arraySize: null, init: startExpr },
        condition: { nodeType: "BinaryExpr", line: t.line, operator: "<", left: { nodeType: "Identifier", line: t.line, name: loopVar }, right: endExpr },
        update: { nodeType: "UnaryExpr", line: t.line, operator: "++", operand: { nodeType: "Identifier", line: t.line, name: loopVar }, prefix: false },
        body,
      };
    }

    if (t.type === "KEYWORD" && t.value === "return") {
      this.advance();
      let val: ASTNode | null = null;
      if (!this.match("NEWLINE") && this.peek()) val = this.parseExpr();
      this.consumeNewlines();
      return { nodeType: "ReturnStmt", line: t.line, value: val };
    }

    if (t.type === "KEYWORD" && (t.value === "break" || t.value === "continue" || t.value === "pass")) {
      this.advance();
      this.consumeNewlines();
      if (t.value === "break") return { nodeType: "BreakStmt", line: t.line };
      if (t.value === "continue") return { nodeType: "ContinueStmt", line: t.line };
      return { nodeType: "EmptyStmt", line: t.line };
    }

    if (t.type === "KEYWORD" && (t.value === "import" || t.value === "from")) {
      while (this.peek() && !this.match("NEWLINE")) this.advance();
      this.consumeNewlines();
      return { nodeType: "EmptyStmt", line: t.line };
    }

    const expr = this.parseExpr();
    const opTok = this.peek();
    if (opTok && opTok.type === "OPERATOR" && ["=", "+=", "-=", "*=", "/=", "%=", "//="].includes(opTok.value)) {
      this.advance();
      const rhs = this.parseExpr();
      this.consumeNewlines();
      if (opTok.value === "=" && expr.nodeType === "Identifier") {
        return { nodeType: "VarDecl", line: t.line, varType: "auto", name: expr.name, arraySize: null, init: rhs };
      }
      return { nodeType: "AssignStmt", line: t.line, operator: opTok.value === "//=" ? "/=" : opTok.value, target: expr, value: rhs };
    }
    this.consumeNewlines();
    return { nodeType: "ExprStmt", line: t.line, expression: expr };
  }

  parseIfChain(): ASTNode {
    const t = this.advance()!;
    const cond = this.parseExpr();
    if (this.match("PUNCTUATOR", ":")) this.advance();
    this.consumeNewlines();
    const thenBranch = this.parseBlock(t.line);
    let elseBranch: ASTNode | null = null;
    if (this.match("KEYWORD", "elif")) {
      elseBranch = this.parseIfChain();
    } else if (this.match("KEYWORD", "else")) {
      this.advance();
      if (this.match("PUNCTUATOR", ":")) this.advance();
      this.consumeNewlines();
      elseBranch = this.parseBlock(t.line);
    }
    return { nodeType: "IfStmt", line: t.line, condition: cond, thenBranch, elseBranch };
  }

  parseExpr(): ASTNode {
    return this.parseOr();
  }
  parseOr(): ASTNode {
    let l = this.parseAnd();
    while (this.match("KEYWORD", "or")) {
      const op = this.advance()!;
      l = { nodeType: "BinaryExpr", line: op.line, operator: "||", left: l, right: this.parseAnd() };
    }
    return l;
  }
  parseAnd(): ASTNode {
    let l = this.parseNot();
    while (this.match("KEYWORD", "and")) {
      const op = this.advance()!;
      l = { nodeType: "BinaryExpr", line: op.line, operator: "&&", left: l, right: this.parseNot() };
    }
    return l;
  }
  parseNot(): ASTNode {
    if (this.match("KEYWORD", "not")) {
      const op = this.advance()!;
      return { nodeType: "UnaryExpr", line: op.line, operator: "!", operand: this.parseNot(), prefix: true };
    }
    return this.parseCmp();
  }
  parseCmp(): ASTNode {
    let l = this.parseAdd();
    while (this.peek() && this.peek()!.type === "OPERATOR" && ["==", "!=", "<", "<=", ">", ">="].includes(this.peek()!.value)) {
      const op = this.advance()!;
      l = { nodeType: "BinaryExpr", line: op.line, operator: op.value, left: l, right: this.parseAdd() };
    }
    return l;
  }
  parseAdd(): ASTNode {
    let l = this.parseMul();
    while (this.peek() && this.peek()!.type === "OPERATOR" && ["+", "-"].includes(this.peek()!.value)) {
      const op = this.advance()!;
      l = { nodeType: "BinaryExpr", line: op.line, operator: op.value, left: l, right: this.parseMul() };
    }
    return l;
  }
  parseMul(): ASTNode {
    let l = this.parseUnary();
    while (this.peek() && this.peek()!.type === "OPERATOR" && ["*", "/", "//", "%"].includes(this.peek()!.value)) {
      const op = this.advance()!;
      l = { nodeType: "BinaryExpr", line: op.line, operator: op.value === "//" ? "/" : op.value, left: l, right: this.parseUnary() };
    }
    return l;
  }
  parseUnary(): ASTNode {
    if (this.peek() && this.peek()!.type === "OPERATOR" && ["+", "-", "~"].includes(this.peek()!.value)) {
      const op = this.advance()!;
      return { nodeType: "UnaryExpr", line: op.line, operator: op.value, operand: this.parseUnary(), prefix: true };
    }
    return this.parsePostfix();
  }
  parsePostfix(): ASTNode {
    let expr = this.parsePrimary();
    while (this.peek()) {
      if (this.match("PUNCTUATOR", "(") && expr.nodeType === "Identifier") {
        const t = this.advance()!;
        const args: ASTNode[] = [];
        while (this.peek() && !this.match("PUNCTUATOR", ")")) {
          args.push(this.parseExpr());
          if (this.match("PUNCTUATOR", ",")) this.advance();
        }
        if (this.match("PUNCTUATOR", ")")) this.advance();
        expr = { nodeType: "CallExpr", line: t.line, callee: expr.name, arguments: args };
      } else if (this.match("PUNCTUATOR", "[")) {
        const t = this.advance()!;
        const idx = this.parseExpr();
        if (this.match("PUNCTUATOR", "]")) this.advance();
        expr = { nodeType: "ArrayAccess", line: t.line, name: expr.nodeType === "Identifier" ? expr.name : "", target: expr, index: idx };
      } else break;
    }
    return expr;
  }
  parsePrimary(): ASTNode {
    const t = this.peek();
    if (!t) return { nodeType: "Literal", line: 0, value: 0, literalType: "int" };
    if (t.type === "INT_LITERAL") {
      this.advance();
      return { nodeType: "Literal", line: t.line, value: parseInt(t.value, 10), literalType: "int" };
    }
    if (t.type === "FLOAT_LITERAL") {
      this.advance();
      return { nodeType: "Literal", line: t.line, value: parseFloat(t.value), literalType: "float" };
    }
    if (t.type === "STRING_LITERAL") {
      this.advance();
      const raw = t.value;
      const inner = raw.slice(1, -1);
      return { nodeType: "Literal", line: t.line, value: JSON.stringify(inner), literalType: "string" };
    }
    if (t.type === "KEYWORD" && (t.value === "True" || t.value === "False")) {
      this.advance();
      return { nodeType: "Literal", line: t.line, value: t.value === "True" ? 1 : 0, literalType: "int" };
    }
    if (t.type === "IDENTIFIER") {
      this.advance();
      return { nodeType: "Identifier", line: t.line, name: t.value };
    }
    if (this.match("PUNCTUATOR", "(")) {
      this.advance();
      const e = this.parseExpr();
      if (this.match("PUNCTUATOR", ")")) this.advance();
      return e;
    }
    if (this.match("PUNCTUATOR", "[")) {
      const start = this.advance()!;
      const elements: ASTNode[] = [];
      while (this.peek() && !this.match("PUNCTUATOR", "]")) {
        elements.push(this.parseExpr());
        if (this.match("PUNCTUATOR", ",")) this.advance();
      }
      if (this.match("PUNCTUATOR", "]")) this.advance();
      return { nodeType: "ArrayInit", line: start.line, elements };
    }
    this.advance();
    return { nodeType: "Literal", line: t.line, value: 0, literalType: "int" };
  }
}

export function astToPythonTS(ast: ASTNode, exprToC: (n: ASTNode | null | undefined) => string): string {
  const renderPyExpr = (n: ASTNode | null | undefined): string => {
    if (!n) return "0";
    if (n.nodeType === "BinaryExpr") {
      const op = n.operator === "&&" ? "and" : n.operator === "||" ? "or" : String(n.operator);
      return `(${renderPyExpr(n.left as ASTNode)} ${op} ${renderPyExpr(n.right as ASTNode)})`;
    }
    return exprToC(n);
  };

  const renderStmts = (stmts: ASTNode[], indent: number): string[] => {
    const pad = "    ".repeat(indent);
    const out: string[] = [];
    for (const s of stmts) {
      const nt = s.nodeType;
      if (nt === "VarDecl") {
        out.push(`${pad}${s.name} = ${s.init != null ? renderPyExpr(s.init as ASTNode) : "0"}`);
      } else if (nt === "AssignStmt") {
        out.push(`${pad}${renderPyExpr(s.target as ASTNode)} ${s.operator ?? "="} ${renderPyExpr(s.value as ASTNode)}`);
      } else if (nt === "ReturnStmt") {
        out.push(s.value != null ? `${pad}return ${renderPyExpr(s.value as ASTNode)}` : `${pad}return`);
      } else if (nt === "ExprStmt") {
        out.push(`${pad}${renderPyExpr(s.expression as ASTNode)}`);
      } else if (nt === "BreakStmt") {
        out.push(`${pad}break`);
      } else if (nt === "ContinueStmt") {
        out.push(`${pad}continue`);
      } else if (nt === "IfStmt") {
        const cond = renderPyExpr(s.condition as ASTNode);
        if (cond === '(__name__ == "__main__")' || cond === '__name__ == "__main__"') {
          out.push(`${pad}if __name__ == "__main__":`);
        } else {
          out.push(`${pad}if ${cond}:`);
        }
        const tb = s.thenBranch as ASTNode;
        const tStmts = renderStmts((tb?.statements as ASTNode[]) ?? [], indent + 1);
        out.push(...(tStmts.length ? tStmts : [`${pad}    pass`]));
        if (s.elseBranch) {
          out.push(`${pad}else:`);
          const eb = s.elseBranch as ASTNode;
          const eStmts = renderStmts((eb?.statements as ASTNode[]) ?? [], indent + 1);
          out.push(...(eStmts.length ? eStmts : [`${pad}    pass`]));
        }
      } else if (nt === "WhileStmt") {
        out.push(`${pad}while ${renderPyExpr(s.condition as ASTNode)}:`);
        const bodyStmts = renderStmts(((s.body as ASTNode)?.statements as ASTNode[]) ?? [], indent + 1);
        out.push(...(bodyStmts.length ? bodyStmts : [`${pad}    pass`]));
      } else if (nt === "ForStmt") {
        const init = s.init as ASTNode;
        const cond = s.condition as ASTNode;
        const vName = init?.name ? String(init.name) : "i";
        const startV = init?.init ? renderPyExpr(init.init as ASTNode) : "0";
        const stopV = cond?.right ? renderPyExpr(cond.right as ASTNode) : "0";
        const rangeExpr = startV === "0" ? `range(${stopV})` : `range(${startV}, ${stopV})`;
        out.push(`${pad}for ${vName} in ${rangeExpr}:`);
        const bodyStmts = renderStmts(((s.body as ASTNode)?.statements as ASTNode[]) ?? [], indent + 1);
        out.push(...(bodyStmts.length ? bodyStmts : [`${pad}    pass`]));
      }
    }
    return out;
  };

  const blocks: string[] = [];
  for (const d of (ast.declarations as ASTNode[]) ?? []) {
    if (d.nodeType === "FunctionDecl") {
      if (d.name === "__module__") {
        blocks.push(...renderStmts(((d.body as ASTNode)?.statements as ASTNode[]) ?? [], 0));
      } else {
        const params = ((d.params as ASTNode[]) ?? []).map((p) => String(p.name)).join(", ");
        blocks.push(`def ${d.name}(${params}):`);
        const b = renderStmts(((d.body as ASTNode)?.statements as ASTNode[]) ?? [], 1);
        blocks.push(...(b.length ? b : ["    pass"]));
        blocks.push("");
      }
    }
  }
  return blocks.join("\n").trim() + "\n";
}

export function irToAssemblyTS(ir: { instructions: IRInstruction[] } | null, language = "c"): string {
  if (!ir || !ir.instructions.length) return "; No IR instructions available for assembly lowering.";
  const lines: string[] = [];
  if (language === "python") {
    lines.push("; Target: CPython-Style Stack Bytecode (Lowered from IR)");
    for (const inst of ir.instructions) {
      const op = inst.op;
      if (op === "FUNC_BEGIN") lines.push(`\nDisassembly of <code object ${inst.dest}>:`);
      else if (op === "ASSIGN") lines.push(`  ${String(inst.index).padStart(3, " ")} LOAD_FAST   ${inst.arg1}  -> STORE_FAST ${inst.dest}`);
      else if (["+", "-", "*", "/", "%"].includes(op)) lines.push(`  ${String(inst.index).padStart(3, " ")} BINARY_OP   (${op}) ${inst.arg1}, ${inst.arg2} -> ${inst.dest}`);
      else if (op === "JZ") lines.push(`  ${String(inst.index).padStart(3, " ")} POP_JUMP_IF_FALSE -> ${inst.dest}`);
      else if (op === "JMP") lines.push(`  ${String(inst.index).padStart(3, " ")} JUMP_ABSOLUTE -> ${inst.dest}`);
      else if (op === "CALL") lines.push(`  ${String(inst.index).padStart(3, " ")} CALL_FUNCTION ${inst.arg1} (${inst.arg2} args)`);
      else if (op === "RET") lines.push(`  ${String(inst.index).padStart(3, " ")} RETURN_VALUE ${inst.arg1 ?? ""}`.trimEnd());
    }
    return lines.join("\n");
  }
  if (language === "java") {
    lines.push("; Target: JVM Bytecode (Lowered from Three-Address IR)");
    for (const inst of ir.instructions) {
      const op = inst.op;
      if (op === "FUNC_BEGIN") lines.push(`\n.method public static ${inst.dest}():`);
      else if (op === "FUNC_END") lines.push(`.end method ; ${inst.dest}`);
      else if (op === "LABEL") lines.push(`  ${inst.dest}:`);
      else if (op === "ASSIGN") lines.push(`    iload ${inst.arg1} ; istore ${inst.dest}`);
      else if (["+", "-", "*", "/", "%"].includes(op)) {
        const m: Record<string, string> = { "+": "iadd", "-": "isub", "*": "imul", "/": "idiv", "%": "irem" };
        lines.push(`    iload ${inst.arg1}; iload ${inst.arg2}; ${m[op]} -> ${inst.dest}`);
      } else if (op === "JZ") lines.push(`    ifeq ${inst.dest}`);
      else if (op === "JMP") lines.push(`    goto ${inst.dest}`);
      else if (op === "CALL") lines.push(`    invokestatic ${inst.arg1}(${inst.arg2} args) -> ${inst.dest}`);
      else if (op === "RET") lines.push(`    ireturn ${inst.arg1 ?? ""}`.trimEnd());
    }
    return lines.join("\n");
  }
  lines.push("; Target: x86-64 Intel Assembly (Lowered from Three-Address IR)");
  lines.push("    .intel_syntax noprefix");
  for (const inst of ir.instructions) {
    const op = inst.op;
    if (op === "FUNC_BEGIN") {
      lines.push(`\n${inst.dest}:`);
      lines.push("    push    rbp");
      lines.push("    mov     rbp, rsp");
    } else if (op === "FUNC_END") {
      lines.push("    pop     rbp");
      lines.push("    ret");
    } else if (op === "LABEL") {
      lines.push(`.${inst.dest}:`);
    } else if (op === "ASSIGN") {
      lines.push(`    mov     [${inst.dest}], ${inst.arg1}`);
    } else if (op === "+" || op === "-" || op === "*") {
      const ins = op === "+" ? "add" : op === "-" ? "sub" : "imul";
      lines.push(`    mov     rax, ${inst.arg1}`);
      lines.push(`    ${ins}     rax, ${inst.arg2}`);
      lines.push(`    mov     [${inst.dest}], rax`);
    } else if (op === "/" || op === "%") {
      lines.push(`    mov     rax, ${inst.arg1}`);
      lines.push("    cqo");
      lines.push(`    idiv    ${inst.arg2}`);
      lines.push(`    mov     [${inst.dest}], ${op === "/" ? "rax" : "rdx"}`);
    } else if (["==", "!=", "<", "<=", ">", ">="].includes(op)) {
      lines.push(`    cmp     ${inst.arg1}, ${inst.arg2}`);
      lines.push(`    setcc   ${inst.dest} ; ${op}`);
    } else if (op === "JZ") {
      lines.push(`    cmp     ${inst.arg1}, 0`);
      lines.push(`    je      .${inst.dest}`);
    } else if (op === "JMP") {
      lines.push(`    jmp     .${inst.dest}`);
    } else if (op === "PARAM") {
      lines.push(`    push    ${inst.arg1}`);
    } else if (op === "CALL") {
      lines.push(`    call    ${inst.arg1}`);
      lines.push(`    mov     [${inst.dest}], rax`);
    } else if (op === "RET") {
      if (inst.arg1) lines.push(`    mov     rax, ${inst.arg1}`);
      lines.push("    leave");
      lines.push("    ret");
    }
  }
  return lines.join("\n");
}

export function analyzePythonSemanticsTS(ast: ASTNode): {
  symbols: SymbolEntry[];
  errors: CompilerDiagnostic[];
  warnings: CompilerDiagnostic[];
  diagnostics: CompilerDiagnostic[];
} {
  const symbols: SymbolEntry[] = [];
  const diagnostics: CompilerDiagnostic[] = [];
  const scopeMap = new Map<string, SymbolEntry>();

  const record = (name: string, kind: string, scope: string, line: number, write: boolean) => {
    const key = `${scope}::${name}`;
    const existing = scopeMap.get(key);
    if (!existing) {
      const entry: SymbolEntry = {
        name,
        dataType: kind === "function" ? "function" : "dynamic",
        kind,
        scope,
        line,
        initialized: write || kind === "function" || kind === "parameter",
        reads: write ? 0 : 1,
        writes: write ? 1 : 0,
      };
      scopeMap.set(key, entry);
      symbols.push(entry);
    } else {
      if (write) {
        existing.writes += 1;
        existing.initialized = true;
      } else {
        existing.reads += 1;
      }
    }
  };

  const walkExpr = (e: ASTNode | null | undefined, scope: string) => {
    if (!e) return;
    if (e.nodeType === "Identifier") {
      const nm = String(e.name);
      if (!PY_BUILTINS.has(nm)) record(nm, "variable", scope, e.line ?? 0, false);
    } else if (e.nodeType === "BinaryExpr") {
      walkExpr(e.left as ASTNode, scope);
      walkExpr(e.right as ASTNode, scope);
    } else if (e.nodeType === "UnaryExpr") {
      walkExpr(e.operand as ASTNode, scope);
    } else if (e.nodeType === "CallExpr") {
      for (const a of (e.arguments as ASTNode[]) ?? []) walkExpr(a, scope);
    } else if (e.nodeType === "ArrayAccess") {
      walkExpr(e.target as ASTNode, scope);
      walkExpr(e.index as ASTNode, scope);
    }
  };

  const walkStmt = (s: ASTNode, scope: string) => {
    const nt = s.nodeType;
    if (nt === "Block") {
      for (const st of (s.statements as ASTNode[]) ?? []) walkStmt(st, scope);
    } else if (nt === "VarDecl") {
      if (s.init != null) walkExpr(s.init as ASTNode, scope);
      record(String(s.name), "variable", scope, s.line ?? 0, true);
    } else if (nt === "AssignStmt") {
      walkExpr(s.value as ASTNode, scope);
      const tgt = s.target as ASTNode;
      if (tgt?.nodeType === "Identifier") record(String(tgt.name), "variable", scope, s.line ?? 0, true);
    } else if (nt === "ReturnStmt") {
      if (s.value != null) walkExpr(s.value as ASTNode, scope);
    } else if (nt === "IfStmt") {
      walkExpr(s.condition as ASTNode, scope);
      walkStmt(s.thenBranch as ASTNode, scope);
      if (s.elseBranch) walkStmt(s.elseBranch as ASTNode, scope);
    } else if (nt === "WhileStmt") {
      walkExpr(s.condition as ASTNode, scope);
      walkStmt(s.body as ASTNode, scope);
    } else if (nt === "ForStmt") {
      if (s.init) walkStmt(s.init as ASTNode, scope);
      if (s.condition) walkExpr(s.condition as ASTNode, scope);
      walkStmt(s.body as ASTNode, scope);
    } else if (nt === "ExprStmt") {
      walkExpr(s.expression as ASTNode, scope);
    }
  };

  for (const decl of (ast.declarations as ASTNode[]) ?? []) {
    if (decl.nodeType === "FunctionDecl") {
      if (decl.name !== "__module__") {
        record(String(decl.name), "function", "module", decl.line ?? 0, true);
      }
      const fnScope = decl.name === "__module__" ? "module" : `module.${decl.name}`;
      for (const p of (decl.params as ASTNode[]) ?? []) {
        record(String(p.name), "parameter", fnScope, p.line ?? 0, true);
      }
      walkStmt(decl.body as ASTNode, fnScope);
    }
  }

  for (const sym of symbols) {
    if (sym.kind === "variable" && sym.reads === 0 && !sym.name.startsWith("_")) {
      diagnostics.push({
        stage: "semantic",
        message: `Variable '${sym.name}' is assigned but never read`,
        line: sym.line,
        column: 1,
        severity: "warning",
      });
    }
  }

  return {
    symbols,
    errors: diagnostics.filter((d) => d.severity === "error"),
    warnings: diagnostics.filter((d) => d.severity === "warning"),
    diagnostics,
  };
}
