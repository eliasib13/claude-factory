#!/usr/bin/env node
// Helper of factory-mutate: finds which mutants don't compile.
// Usage: node factory-mutate-tsc.cjs <project dir> < mutants.json > invalid-ids.json
//   mutants: [{id, file (relative to the project), line, col, end_line, end_col, mutated}]
//   (1-based lines and columns, end exclusive)
// Only the mutated file is type-checked, so a mutant that breaks another file only is kept as a
// survivor (the safe direction).
const path = require('path');
const fs = require('fs');
const pdir = path.resolve(process.argv[2]);
const ts = require(require.resolve('typescript', { paths: [pdir] }));
const mutants = JSON.parse(fs.readFileSync(0, 'utf8'));

const cfgPath = path.join(pdir, 'tsconfig.json');
const cfg = ts.parseJsonConfigFileContent(ts.readConfigFile(cfgPath, ts.sys.readFile).config, ts.sys, pdir);
const options = { ...cfg.options, noEmit: true, incremental: false, composite: false, skipLibCheck: true };
const roots = cfg.fileNames.filter((f) => !/\.(test|spec)\.[cm]?tsx?$/.test(f));

const texts = new Map(); // absolute file -> mutated text
const versions = new Map();
const host = {
  getCompilationSettings: () => options,
  getScriptFileNames: () => roots,
  getScriptVersion: (f) => String(versions.get(f) || 0),
  getScriptSnapshot: (f) => {
    const t = texts.has(f) ? texts.get(f) : ts.sys.readFile(f);
    return t === undefined ? undefined : ts.ScriptSnapshot.fromString(t);
  },
  getCurrentDirectory: () => pdir,
  getDefaultLibFileName: (o) => ts.getDefaultLibFilePath(o),
  fileExists: ts.sys.fileExists,
  readFile: ts.sys.readFile,
  readDirectory: ts.sys.readDirectory,
  directoryExists: ts.sys.directoryExists,
  getDirectories: ts.sys.getDirectories,
};
const svc = ts.createLanguageService(host);
const setText = (f, t) => {
  if (t === null) texts.delete(f); else texts.set(f, t);
  versions.set(f, (versions.get(f) || 0) + 1);
};
const errors = (f) => svc.getSyntacticDiagnostics(f).length + svc.getSemanticDiagnostics(f).length;

const byFile = new Map();
for (const m of mutants) {
  const f = path.join(pdir, m.file);
  if (!byFile.has(f)) byFile.set(f, []);
  byFile.get(f).push(m);
}
const original = new Map();
for (const f of byFile.keys()) {
  original.set(f, fs.readFileSync(f, 'utf8'));
  if (errors(f)) { // unmutated code must be clean, or every mutant would look invalid
    process.stderr.write(`${f} has type errors before mutation; skipping its mutants\n`);
    byFile.delete(f);
  }
}
const mutate = (f, m) => {
  const text = original.get(f);
  const starts = ts.computeLineStarts(text);
  return text.slice(0, starts[m.line - 1] + m.col - 1) + m.mutated
    + text.slice(starts[m.end_line - 1] + m.end_col - 1);
};

// Pass 1: one mutant per file at a time, in the same program. Pass 2: confirm suspects alone, as
// another file's mutant may have caused the error.
const suspects = [];
const rounds = Math.max(0, ...[...byFile.values()].map((l) => l.length));
for (let i = 0; i < rounds; i++) {
  for (const [f, list] of byFile) setText(f, i < list.length ? mutate(f, list[i]) : null);
  for (const [f, list] of byFile) if (i < list.length && errors(f)) suspects.push([f, list[i]]);
}
for (const f of byFile.keys()) setText(f, null);
const invalid = [];
for (const [f, m] of suspects) {
  setText(f, mutate(f, m));
  if (errors(f)) invalid.push(m.id);
  setText(f, null);
}
process.stdout.write(JSON.stringify(invalid));
