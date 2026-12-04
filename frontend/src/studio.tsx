import React, { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { ReactFlow, Background, Controls, MarkerType, Position } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import hljs from "highlight.js/lib/common";

import "./studio.css";

type Api = {
  request: (url: string, method?: string, data?: unknown) => Promise<any>;
  sourceSearch: (base: string, id: string, path?: string, question?: string) => Promise<HTMLElement>;
  title: (name: string, eyebrow?: string) => void;
};
type Repo = {
  description?: string;
  id: string;
  name: string;
  owner: string;
  visibility: string;
  default_branch: string;
  github_url: string;
};
type Job = {
  id: string;
  version_id: string;
  branch: string;
  commit_sha: string;
  status: string;
  stage?: string;
  error?: string | null;
  updated_at: number;
};
type FileRow = { path: string; language: string; size: number };
type Sym = { name: string; path: string; start: number; end: number; kind: string };
type Dep = { name: string; path: string; kind: string; version: string; ecosystem: string; line?: number };
type Run = { _id: string; task: string | null; status: string; created_at: number; errors: string[] };
type Landmark = { path: string; line: number; label: string; kind: string };
type Finding = {
  tool: string;
  title: string;
  severity: string;
  file_path: string;
  start_line: number;
  end_line?: number;
  evidence: string;
  url: string;
};
type Intel = {
  landmarks: Landmark[];
  frameworks: string[];
  security: Finding[];
  scan_status: string | null;
  files: FileRow[];
  symbols: Sym[];
  languages: Record<string, number>;
  directories: string[];
  edges: [string, string][];
  packages: Dep[];
  runs: Run[];
  warnings: string[];
  commit_sha: string;
};
type Data = { repo: Repo; jobs: Job[]; version: string; intel: Intel };

const tabs = ["Overview", "Code Explorer", "AI Chat", "Architecture", "Security", "Dependencies", "Documentation", "Reports", "History"];
const groups: [string, string[]][] = [
  ["Explore", ["Overview", "Code Explorer", "AI Chat"]],
  ["Analysis", ["Architecture", "Security", "Dependencies", "Documentation"]],
  ["Records", ["Reports", "History"]],
];
const labels: Record<string, string> = { "AI Chat": "Ask" };
const severities = ["critical", "high", "medium", "low", "info", "unknown"];
const toolNames: Record<string, string> = {
  "builtin-rules": "Built-in rules",
  "builtin-secrets": "Secret patterns",
  semgrep: "Semgrep",
  gitleaks: "Gitleaks",
  "osv-scanner": "OSV advisories",
};
const date = (n: number) => new Date(n * 1000).toLocaleString();
const short = (sha: string) => sha.slice(0, 12);
const isDoc = (p: string) => /(^|\/)readme|\.md$|\.rst$/i.test(p);
const topDir = (p: string) => (p.includes("/") ? p.split("/")[0] : "(root)");
const scanned = (s: string | null) => s === "completed" || s === "partial";

const icons: Record<string, string> = {
  Overview: "M3 3h7v9H3zM14 3h7v5h-7zM14 12h7v9h-7zM3 16h7v5H3z",
  "Code Explorer": "M8 6 2 12l6 6M16 6l6 6-6 6",
  "AI Chat": "M4 5h16v11H9l-5 4z",
  Architecture: "M12 3v6M6 15v-3h12v3M4 15h4v5H4zM16 15h4v5h-4zM10 3h4v6h-4z",
  Security: "M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z",
  Dependencies: "M12 2 3 7l9 5 9-5zM3 12l9 5 9-5M3 17l9 5 9-5",
  Documentation: "M6 3h9l4 4v14H6zM14 3v5h5M9 13h7M9 17h7",
  Reports: "M5 21V9M12 21V3M19 21v-7",
  History: "M3 12a9 9 0 1 0 3-6.7M3 4v5h5M12 7v5l3 2",
};
function Icon({ name }: { name: string }) {
  return (
    <svg className="icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d={icons[name] || icons.Overview} />
    </svg>
  );
}

async function load(api: Api, id: string, selected?: string | null): Promise<Data> {
  const base = "/repositories/" + id;
  const [repo, jobs]: [Repo, Job[]] = await Promise.all([api.request(base), api.request(base + "/analysis")]);
  const job = jobs.find((j) => j.status === "completed" && (!selected || j.version_id === selected));
  if (!job && !selected && location.pathname === base) location.replace(base + "/analyzing");
  if (!job) throw new Error(repo.owner + "/" + repo.name + (selected ? " has no completed analysis for the selected snapshot." : " has no completed analysis yet. Analyze it first."));
  return { repo, jobs, version: job.version_id, intel: await api.request(base + "/intelligence?version_id=" + job.version_id) };
}
function saveText(name: string, text: string, type = "text/markdown") {
  saveBlob(name, new Blob([text], { type }));
}
function saveBlob(name: string, blob: Blob) {
  const u = URL.createObjectURL(blob),
    a = document.createElement("a");
  a.href = u;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(u), 5000);
}
function counts(items: string[]) {
  return items.reduce<Record<string, number>>((o, k) => {
    o[k] = (o[k] ?? 0) + 1;
    return o;
  }, {});
}

function Bars({ counts, limit = 12 }: { counts: Record<string, number>; limit?: number }) {
  const rows = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  const max = Math.max(1, ...rows.map((r) => r[1]));
  if (!rows.length) return <p className="muted">Nothing to show.</p>;
  return (
    <div className="bars">
      {rows.slice(0, limit).map(([k, n]) => (
        <div key={k}>
          <span title={k}>{k}</span>
          <span className="bar-track" role="meter" aria-label={k} aria-valuemin={0} aria-valuemax={max} aria-valuenow={n}>
            <span className="bar-fill" style={{ width: Math.max(3, (n / max) * 100) + "%" }} />
          </span>
          <b>{n}</b>
        </div>
      ))}
      {rows.length > limit && <p className="muted">+{rows.length - limit} more</p>}
    </div>
  );
}
function Stat({ value, label, tone }: { value: React.ReactNode; label: string; tone?: string }) {
  return (
    <div className={"stat" + (tone ? " " + tone : "")}>
      <strong>{value}</strong>
      <span>{label}</span>
    </div>
  );
}
function Card({ title, children, action, className }: { title?: string; children: React.ReactNode; action?: React.ReactNode; className?: string }) {
  return (
    <section className={"card" + (className ? " " + className : "")}>
      {(title || action) && (
        <div className="card-head">
          {title && <h3>{title}</h3>}
          {action}
        </div>
      )}
      {children}
    </section>
  );
}
function Empty({ children }: { children: React.ReactNode }) {
  return <div className="empty">{children}</div>;
}
function Sev({ level }: { level: string }) {
  return <span className={"sev sev-" + level.toLowerCase()}>{level}</span>;
}

function Chat({ api, base, version, path, question }: { api: Api; base: string; version: string; path?: string; question?: string }) {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let active = true;
    api
      .sourceSearch(base, version, path, question)
      .then((el) => {
        if (active) host.current?.replaceChildren(el);
      })
      .catch((e) => {
        if (active && host.current) host.current.textContent = e.message;
      });
    return () => {
      active = false;
    };
  }, [api, base, version, path, question]);
  return <div ref={host} className="chat-host" />;
}

function Tree({ paths, open, selectedFile, prefix = "" }: { paths: string[]; open: (p: string) => void; selectedFile: string; prefix?: string }) {
  const groups = new Map<string, string[]>();
  const leaves: string[] = [];
  for (const path of paths) {
    const rel = path.slice(prefix.length),
      i = rel.indexOf("/");
    if (i < 0) leaves.push(path);
    else {
      const d = rel.slice(0, i + 1);
      groups.set(d, [...(groups.get(d) || []), path]);
    }
  }
  return (
    <>
      {[...groups].map(([d, ps]) => (
        <details key={d} open={selectedFile.startsWith(prefix + d) || paths.length < 25}>
          <summary>{d}</summary>
          <Tree paths={ps} prefix={prefix + d} open={open} selectedFile={selectedFile} />
        </details>
      ))}
      {leaves.map((p) => (
        <button key={p} className="tree-file" aria-current={selectedFile === p ? "true" : undefined} onClick={() => open(p)}>
          {p.slice(prefix.length)}
        </button>
      ))}
    </>
  );
}

function advice(f: Finding) {
  const rule = /\[([\w-]+)\]$/.exec(f.title)?.[1] || "";
  const byRule: Record<string, string> = {
    "tls-verify-disabled": "Keep certificate verification on and configure a trusted CA bundle instead.",
    "node-tls-reject": "Keep certificate verification on and configure a trusted CA bundle instead.",
    "python-eval": "Avoid evaluating dynamic strings; parse input explicitly (for example with ast.literal_eval or json).",
    "js-eval": "Avoid eval and new Function; use JSON.parse or explicit dispatch tables.",
    "shell-true": "Pass the command as an argument list without shell=True, and validate any user input.",
    "os-system": "Use subprocess.run with an argument list instead of a shell string.",
    "pickle-load": "Only unpickle trusted data; prefer JSON or a schema-validated format.",
    "yaml-load": "Use yaml.safe_load or pass Loader=yaml.SafeLoader.",
    "weak-hash": "Use SHA-256 or stronger; for passwords use a dedicated KDF such as Argon2 or bcrypt.",
    "debug-enabled": "Disable debug mode outside local development.",
    "sql-format": "Use parameterized queries instead of formatting values into SQL text.",
    "inner-html": "Render untrusted content as text, or sanitize it before inserting HTML.",
    "cors-wildcard": "Restrict allowed origins to the sites that need access.",
    "bind-all": "Bind to localhost unless the service must be reachable from other hosts.",
  };
  if (byRule[rule]) return byRule[rule];
  if (f.tool === "gitleaks" || f.tool === "builtin-secrets") return "Review the suspected credential. If it is real, revoke and rotate it and load secrets from the environment.";
  if (f.tool === "semgrep") return "Review certificate verification and configure a trusted CA bundle.";
  if (f.tool === "osv-scanner") return "Update the pinned dependency to a version that fixes the advisory.";
  return "Review this code at the cited commit.";
}

function layoutGraph(paths: string[], edges: [string, string][]) {
  const dirs = [...new Set(paths.map(topDir))].sort();
  const set = new Set(paths);
  const links = edges.filter(([a, b]) => set.has(a) && set.has(b) && a !== b);
  // Layered layout: a file sits right of the files that import it. Edges that close a cycle are ignored.
  const out = new Map<string, string[]>();
  for (const [a, b] of links) out.set(a, [...(out.get(a) || []), b]);
  const state = new Map<string, number>(),
    order: string[] = [],
    dag: [string, string][] = [];
  const visit = (start: string) => {
    const stack: [string, number][] = [[start, 0]];
    state.set(start, 1);
    while (stack.length) {
      const top = stack[stack.length - 1],
        next = (out.get(top[0]) || [])[top[1]++];
      if (next === undefined) {
        state.set(top[0], 2);
        order.push(top[0]);
        stack.pop();
      } else if (!state.has(next)) {
        dag.push([top[0], next]);
        state.set(next, 1);
        stack.push([next, 0]);
      } else if (state.get(next) === 2) dag.push([top[0], next]);
    }
  };
  for (const p of paths) if (!state.has(p)) visit(p);
  const level = new Map(paths.map((p) => [p, 0]));
  const incoming = new Map<string, string[]>();
  for (const [a, b] of dag) incoming.set(b, [...(incoming.get(b) || []), a]);
  for (const p of order.reverse()) for (const a of incoming.get(p) || []) level.set(p, Math.max(level.get(p)!, level.get(a)! + 1));
  const deepest = Math.max(0, ...level.values());
  if (deepest > 4) for (const [p, l] of level) level.set(p, Math.round((l * 4) / deepest));
  const columns = new Map<number, string[]>();
  for (const p of [...paths].sort((x, y) => topDir(x).localeCompare(topDir(y)) || x.localeCompare(y))) {
    const l = level.get(p) ?? 0;
    columns.set(l, [...(columns.get(l) || []), p]);
  }
  const perColumn = Math.max(8, Math.ceil(Math.sqrt(paths.length) * 1.4));
  const nodes: { id: string; data: { label: string }; position: { x: number; y: number }; className: string; sourcePosition: Position; targetPosition: Position }[] = [];
  let x = 0;
  for (const l of [...columns.keys()].sort((a, b) => a - b)) {
    const items = columns.get(l)!;
    for (let i = 0; i < items.length; i += perColumn) {
      items.slice(i, i + perColumn).forEach((p, row) =>
        nodes.push({ id: p, data: { label: p }, position: { x, y: row * 62 }, className: "module-" + (dirs.indexOf(topDir(p)) % 5), sourcePosition: Position.Right, targetPosition: Position.Left }),
      );
      x += 235;
    }
    x += 45;
  }
  return {
    nodes,
    edges: links.map(([source, target]) => ({ id: source + "→" + target, source, target, animated: false, markerEnd: { type: MarkerType.ArrowClosed } })),
    dirs,
  };
}

function Studio({ api, data }: { api: Api; data: Data }) {
  const { repo, jobs, version } = data,
    base = "/repositories/" + repo.id,
    q = "?version_id=" + version;
  const initialTab = decodeURIComponent(location.hash.slice(1));
  const [tab, T] = useState(tabs.includes(initialTab) ? initialTab : "Overview");
  const query = new URLSearchParams(location.search);
  const [intel, setIntel] = useState<Intel>(data.intel);
  const [needle, setNeedle] = useState("");
  const [file, F] = useState(data.intel.files.find((f) => f.path === query.get("file"))?.path || "");
  const [line, L] = useState(Math.max(1, Number(query.get("line")) || 1));
  const [source, S] = useState("");
  const [filter, Q] = useState("");
  const [question, A] = useState("");
  const [busy, B] = useState(""),
    [error, E] = useState(""),
    [notice, N] = useState(""),
    [findings, V] = useState<Finding[]>([]),
    [scanInfo, SI] = useState<{ errors: string[]; status?: string; created_at?: number } | null>(null),
    [sevFilter, SF] = useState("all"),
    [toolFilter, TF] = useState("all"),
    [depSearch, DS] = useState(""),
    [depKind, DK] = useState("all"),
    [preview, PV] = useState<{ id: string; text: string } | null>(null),
    [readme, RM] = useState<string | null>(null),
    [manifests, MF] = useState<Record<string, string>>({}),
    [showAll, SA] = useState(false),
    [compareWith, CW] = useState(""),
    [prior, H] = useState<Intel | null>(null);
  const runs = intel.runs;
  const paths = useMemo(() => intel.files.map((f) => f.path), [intel]);
  const job = jobs.find((j) => j.version_id === version && j.status === "completed")!;
  const lines = source.split("\n");
  const offset = Math.floor((Math.min(line, lines.length) - 1) / 200) * 200;
  const matches = needle ? lines.flatMap((text, i) => (text.toLowerCase().includes(needle.toLowerCase()) ? [i + 1] : [])) : [];
  const latest = runs.find((r) => r.task === "security" || r.task === "full");

  function select(t: string) {
    T(t);
    history.replaceState(null, "", location.pathname + location.search + "#" + encodeURIComponent(t));
    E("");
    N("");
  }
  function open(path: string, n = 1) {
    F(path);
    L(n);
    select("Code Explorer");
  }
  async function refresh() {
    setIntel(await api.request(base + "/intelligence" + q));
  }
  async function task(label: string, fn: () => Promise<void>) {
    B(label);
    E("");
    N("");
    try {
      await fn();
    } catch (e) {
      E(e instanceof Error ? e.message : String(e));
    } finally {
      B("");
    }
  }
  async function generate(kind: string) {
    const r = await api.request(base + "/agent-runs", "POST", { version_id: version, task: kind });
    await refresh();
    N(
      (kind === "full" ? "Full analysis" : kind[0].toUpperCase() + kind.slice(1) + " analysis") +
        " finished with " + r.findings.length + " verified findings" +
        (r.errors.length ? " and " + r.errors.length + " notes." : "."),
    );
    return r;
  }
  async function download(r: Run, fmt: string) {
    const blob = await api.request(base + "/agent-runs/" + r._id + "/report" + q + "&format=" + fmt);
    saveBlob(repo.name + "-" + (r.task || "analysis") + "-" + intel.commit_sha.slice(0, 8) + "." + fmt, blob);
  }
  async function showPreview(r: Run) {
    if (preview?.id === r._id) return PV(null);
    const blob: Blob = await api.request(base + "/agent-runs/" + r._id + "/report" + q + "&format=md");
    PV({ id: r._id, text: await blob.text() });
  }

  useEffect(() => {
    const follow = () => {
      const t = decodeURIComponent(location.hash.slice(1));
      if (tabs.includes(t)) {
        T(t);
        E("");
        N("");
      }
    };
    addEventListener("hashchange", follow);
    return () => removeEventListener("hashchange", follow);
  }, []);
  useEffect(() => {
    if (!file) return;
    let active = true;
    S("");
    api
      .request(base + "/files/content" + q + "&path=" + encodeURIComponent(file))
      .then((r) => active && S(r.content))
      .catch((e) => active && E(e.message));
    return () => {
      active = false;
    };
  }, [file]);
  useEffect(() => {
    document.getElementById("src-" + line)?.scrollIntoView({ block: "nearest" });
  }, [line, source, tab]);
  useEffect(() => {
    const active = document.querySelector<HTMLElement>(".studio-tabs [aria-current]");
    const bar = active?.closest<HTMLElement>(".studio-tabs");
    if (active && bar && bar.scrollWidth > bar.clientWidth) bar.scrollLeft = active.offsetLeft - bar.clientWidth / 2 + active.clientWidth / 2;
  }, [tab]);
  useEffect(() => {
    if (tab !== "Security" || !latest) return;
    let active = true;
    api
      .request(base + "/security/findings" + q)
      .then((r) => {
        if (!active) return;
        V(r.findings);
        SI({ errors: r.errors, status: r.status, created_at: r.created_at });
      })
      .catch((e) => active && E(e.message));
    return () => {
      active = false;
    };
  }, [tab, latest?._id]);
  useEffect(() => {
    if (tab !== "Documentation" || readme !== null) return;
    const readmePath = paths.find((p) => /^readme(\.\w+)?$/i.test(p)) || paths.find((p) => /(^|\/)readme(\.\w+)?$/i.test(p));
    const wanted = paths.filter((p) => /(^|\/)(package\.json|requirements[\w.-]*\.txt|pyproject\.toml|Dockerfile|compose\.ya?ml|docker-compose\.ya?ml|Makefile)$/i.test(p)).slice(0, 6);
    const get = (p: string) => api.request(base + "/files/content" + q + "&path=" + encodeURIComponent(p)).then((r) => r.content as string);
    (readmePath ? get(readmePath) : Promise.resolve("")).then(RM).catch(() => RM(""));
    Promise.all(wanted.map((p) => get(p).then((c) => [p, c] as const).catch(() => [p, ""] as const))).then((rows) => MF(Object.fromEntries(rows)));
  }, [tab]);

  const lang = intel.files.find((f) => f.path === file)?.language.toLowerCase() || "";
  const sevCounts = counts(findings.map((f) => f.severity.toLowerCase()));
  const shownFindings = findings
    .filter((f) => (sevFilter === "all" || f.severity.toLowerCase() === sevFilter) && (toolFilter === "all" || f.tool === toolFilter))
    .sort((a, b) => severities.indexOf(a.severity.toLowerCase()) - severities.indexOf(b.severity.toLowerCase()));
  const inDegree = counts(intel.edges.map((e) => e[1]));
  const outDegree = counts(intel.edges.map((e) => e[0]));
  const connected = new Set(intel.edges.flat());
  const graphPaths = (showAll || !intel.edges.length ? paths : paths.filter((p) => connected.has(p))).slice(0, 400);
  const graph = useMemo(() => layoutGraph(graphPaths, intel.edges), [graphPaths.join("|"), intel.edges]);
  const moduleLinks = counts(intel.edges.filter(([a, b]) => topDir(a) !== topDir(b)).map(([a, b]) => topDir(a) + " → " + topDir(b)));
  const vulnFor = (d: Dep) => intel.security.filter((f) => f.tool === "osv-scanner" && f.file_path === d.path && f.title.startsWith(d.name + " "));
  const depKinds = [...new Set(intel.packages.map((d) => d.kind))];
  const shownDeps = intel.packages.filter(
    (d) => (depKind === "all" || d.kind === depKind) && (!depSearch || d.name.toLowerCase().includes(depSearch.toLowerCase())),
  );
  const docs = paths.filter(isDoc);
  const routes = intel.landmarks.filter((l) => l.kind === "API route");
  const entries = intel.landmarks.filter((l) => l.kind === "Entry point" && !/(^|\/)(tests?|benchmarks?|scripts?)\//i.test(l.path));
  const databases = intel.landmarks.filter((l) => l.kind === "Database import");
  const topLevel = counts(paths.map(topDir));

  function setupSteps() {
    const steps: string[] = [];
    for (const [p, text] of Object.entries(manifests)) {
      const dir = p.includes("/") ? p.slice(0, p.lastIndexOf("/")) : "";
      const prefix = dir ? "cd " + dir + " && " : "";
      if (/package\.json$/.test(p)) {
        steps.push(prefix + "npm install");
        try {
          const scripts = Object.keys(JSON.parse(text).scripts || {});
          for (const s of ["dev", "start", "build", "test"]) if (scripts.includes(s)) steps.push(prefix + "npm run " + s);
        } catch {
          /* unparsable manifest */
        }
      } else if (/requirements[\w.-]*\.txt$/i.test(p)) {
        // Prefer the canonical requirements.txt of a folder over its variants.
        const main = (dir ? dir + "/" : "") + "requirements.txt";
        if (p === main || !(main in manifests)) steps.push(prefix + "pip install -r " + p.split("/").pop());
      }
      else if (/pyproject\.toml$/.test(p)) steps.push(prefix + "pip install -e .");
      else if (/compose\.ya?ml$/i.test(p)) steps.push(prefix + "docker compose up --build");
      else if (/Dockerfile$/.test(p)) steps.push(prefix + "docker build -t " + repo.name.toLowerCase() + " .");
      else if (/Makefile$/.test(p)) steps.push(prefix + "make");
    }
    for (const e of entries.slice(0, 3)) steps.push("python " + e.path);
    return [...new Set(steps)];
  }
  function guideMarkdown() {
    const out = [
      "# " + repo.owner + "/" + repo.name,
      "",
      repo.description || "",
      "",
      "- Commit: `" + intel.commit_sha + "` (" + job.branch + ")",
      "- Source: " + repo.github_url,
      "",
      "## Tech stack",
      "",
      ...Object.entries(intel.languages).sort((a, b) => b[1] - a[1]).map(([l, n]) => "- " + l + ": " + n + " files"),
      intel.frameworks.length ? "- Frameworks: " + intel.frameworks.join(", ") : "",
      "",
      "## Getting started",
      "",
      ...(setupSteps().length ? ["```sh", ...setupSteps(), "```"] : ["No supported manifest found; see the README."]),
      "",
      "## Project structure",
      "",
      ...Object.entries(topLevel).sort((a, b) => b[1] - a[1]).map(([d, n]) => "- `" + d + "` - " + n + " files"),
      "",
    ];
    if (entries.length || routes.length || databases.length) {
      out.push("## Entry points and services", "");
      for (const l of [...entries, ...routes, ...databases]) out.push("- " + l.kind + ": `" + l.label + "` (" + l.path + ":" + l.line + ")");
      out.push("");
    }
    if (intel.edges.length) {
      out.push("## Most imported modules", "");
      for (const [p, n] of Object.entries(inDegree).sort((a, b) => b[1] - a[1]).slice(0, 10)) out.push("- `" + p + "` - imported by " + n + " files");
      out.push("");
    }
    if (intel.packages.length) {
      out.push("## Dependencies", "", "| Package | Version | Ecosystem | Manifest |", "| --- | --- | --- | --- |");
      for (const d of intel.packages.filter((d) => !d.kind.startsWith("locked transitive")).slice(0, 80)) out.push("| " + d.name + " | " + d.version + " | " + d.ecosystem + " | " + d.path + " |");
      out.push("");
    }
    if (docs.length) out.push("## Further documentation", "", ...docs.map((d) => "- " + d), "");
    return out.filter((l, i, a) => !(l === "" && a[i - 1] === "")).join("\n");
  }

  const diff = useMemo(() => {
    if (!prior) return null;
    const before = new Map(prior.files.map((f) => [f.path, f.size]));
    const after = new Map(intel.files.map((f) => [f.path, f.size]));
    const added = [...after.keys()].filter((p) => !before.has(p));
    const removed = [...before.keys()].filter((p) => !after.has(p));
    const changed = [...after.keys()].filter((p) => before.has(p) && before.get(p) !== after.get(p));
    const key = (d: Dep) => d.ecosystem + ":" + d.name;
    const pd = new Map(prior.packages.map((d) => [key(d), d.version]));
    const cd = new Map(intel.packages.map((d) => [key(d), d.version]));
    const fid = (f: Finding) => f.tool + "|" + f.title + "|" + f.file_path;
    return {
      added,
      removed,
      changed,
      depAdded: [...cd.keys()].filter((k) => !pd.has(k)),
      depRemoved: [...pd.keys()].filter((k) => !cd.has(k)),
      depChanged: [...cd.keys()].filter((k) => pd.has(k) && pd.get(k) !== cd.get(k)).map((k) => k + ": " + pd.get(k) + " → " + cd.get(k)),
      newFindings: intel.security.filter((f) => !prior.security.some((p) => fid(p) === fid(f))),
      resolved: prior.security.filter((f) => !intel.security.some((p) => fid(p) === fid(f))),
    };
  }, [prior, intel]);
  const priorJob = jobs.find((j) => j.version_id === compareWith);

  return (
    <div className="studio-shell">
      <header className="repo-header">
        <div className="repo-ident">
          <span className="repo-avatar big" aria-hidden="true">{repo.name.slice(0, 2)}</span>
          <div>
            <a className="repo-title" href={repo.github_url} target="_blank" rel="noopener noreferrer">
              {repo.owner}/<b>{repo.name}</b>
            </a>
            {repo.description && <p>{repo.description}</p>}
            <div className="chips">
              <span className="chip">⎇ {job.branch}</span>
              <span className="chip mono">{short(intel.commit_sha)}</span>
              <span className="chip">{repo.visibility}</span>
              <span className="chip">Analyzed {date(job.updated_at)}</span>
            </div>
          </div>
        </div>
        <div className="repo-header-actions">
          <a className="button-link secondary" href={base + "/analyzing"}>Analysis history</a>
          <button disabled={!!busy} onClick={() => task("Running full analysis…", () => generate("full").then(() => undefined))}>
            Run full analysis
          </button>
        </div>
      </header>
      <div className="repository-layout">
        <nav className="studio-tabs" aria-label="Repository views">
          {groups.map(([group, items]) => (
            <div className="tab-group" key={group}>
              <span className="tab-group-label">{group}</span>
              {items.map((t) => (
                <button key={t} aria-current={t === tab ? "page" : undefined} onClick={() => select(t)}>
                  <Icon name={t} />
                  <span>{labels[t] || t}</span>
                </button>
              ))}
            </div>
          ))}
        </nav>
        <section className="repository-content" aria-label="Current view">
          <div className="view-head">
            <h2>{tab === "AI Chat" ? "Ask RepoLens" : tab}</h2>
          </div>
          {error && <p className="alert error" role="alert">{error}</p>}
          {notice && <p className="alert ok" role="status">{notice}</p>}
          {busy && <p className="alert busy" role="status"><span className="spinner" aria-hidden="true" />{busy}</p>}

          {tab === "Overview" && (
            <>
              <div className="stats">
                <Stat value={intel.files.length} label="Files" />
                <Stat value={intel.directories.length} label="Directories" />
                <Stat value={intel.symbols.length} label="Symbols" />
                <Stat value={intel.packages.length} label="Declared dependencies" />
                <Stat value={intel.edges.length} label="Import links" />
                <Stat value={intel.scan_status ? intel.security.length : "–"} label="Security findings" tone={intel.security.some((f) => ["high", "critical"].includes(f.severity)) ? "danger" : undefined} />
              </div>
              <div className="grid-2">
                <Card title="Files by language"><Bars counts={intel.languages} /></Card>
                <Card title="Files by module"><Bars counts={topLevel} /></Card>
              </div>
              <div className="grid-2">
                <Card title="Detected frameworks">
                  {intel.frameworks.length ? (
                    <div className="chips">{intel.frameworks.map((f) => <span className="chip strong" key={f}>{f}</span>)}</div>
                  ) : (
                    <p className="muted">None identified in supported manifests.</p>
                  )}
                </Card>
                <Card title="Landmarks">
                  {intel.landmarks.length ? (
                    <ul className="link-list">
                      {intel.landmarks.slice(0, 8).map((l, i) => (
                        <li key={i}><button className="linkish" onClick={() => open(l.path, l.line)}><span className="kind">{l.kind}</span> {l.label}</button></li>
                      ))}
                    </ul>
                  ) : (
                    <p className="muted">No routes, entry points or database imports detected.</p>
                  )}
                </Card>
              </div>
              {intel.warnings.length > 0 && <p className="warning">Parsing was incomplete for {intel.warnings.join(", ")}.</p>}
            </>
          )}

          {tab === "Architecture" && (
            <>
              <div className="stats">
                <Stat value={connected.size} label="Connected files" />
                <Stat value={intel.edges.length} label="Resolved imports" />
                <Stat value={graph.dirs.length} label="Modules shown" />
                <Stat value={intel.landmarks.length} label="Landmarks" />
              </div>
              <Card
                title="Import graph"
                action={
                  <label className="toggle">
                    <input type="checkbox" checked={showAll || !intel.edges.length} disabled={!intel.edges.length} onChange={(e) => SA(e.target.checked)} />
                    Show unconnected files
                  </label>
                }
              >
                <p className="muted">
                  Columns are dependency layers: each file sits to the right of the files that import it. Border colors mark top-level modules. Select a file to open its source.
                  {paths.length > 400 && showAll ? " Showing the first 400 files." : ""}
                </p>
                {graphPaths.length > 0 ? (
                  <div className="graph">
                    <ReactFlow nodes={graph.nodes} edges={graph.edges} fitView nodesDraggable={false} minZoom={0.05} fitViewOptions={{ padding: 0.08 }} onNodeClick={(_, node) => open(node.id)}>
                      <Background gap={20} />
                      <Controls />
                    </ReactFlow>
                  </div>
                ) : (
                  <Empty>No source files were parsed for this snapshot.</Empty>
                )}
              </Card>
              <div className="grid-2">
                <Card title="Most imported files">
                  {Object.keys(inDegree).length ? (
                    <ul className="link-list">
                      {Object.entries(inDegree).sort((a, b) => b[1] - a[1]).slice(0, 8).map(([p, n]) => (
                        <li key={p}><button className="linkish" onClick={() => open(p)}>{p}</button><span className="count">{n} importers · {outDegree[p] || 0} imports</span></li>
                      ))}
                    </ul>
                  ) : (
                    <p className="muted">No resolved local imports. Supported: Python, JavaScript and TypeScript relative imports.</p>
                  )}
                </Card>
                <Card title="Cross-module dependencies">
                  {Object.keys(moduleLinks).length ? <Bars counts={moduleLinks} limit={8} /> : <p className="muted">No imports cross module boundaries.</p>}
                </Card>
              </div>
              <Card title="Routes, entry points and data access">
                {intel.landmarks.length ? (
                  <table>
                    <thead><tr><th>Kind</th><th>Label</th><th>Location</th></tr></thead>
                    <tbody>
                      {intel.landmarks.map((s, i) => (
                        <tr key={i}>
                          <td><span className="kind">{s.kind}</span></td>
                          <td className="mono">{s.label}</td>
                          <td><button className="linkish" onClick={() => open(s.path, s.line)}>{s.path}:{s.line}</button></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <p className="muted">No Python HTTP routes, script entry points or database imports detected.</p>
                )}
              </Card>
            </>
          )}

          {tab === "Code Explorer" && (
            <div className="explorer">
              <aside>
                <label>
                  Find file
                  <input value={filter} placeholder="Filter by path" onChange={(e) => Q(e.target.value)} />
                </label>
                <div className="tree">
                  <Tree selectedFile={file} paths={paths.filter((p) => p.toLowerCase().includes(filter.toLowerCase()))} open={(p) => open(p)} />
                </div>
              </aside>
              <div className="explorer-main">
                {file ? (
                  <>
                    <div className="file-bar">
                      <h3>{file}</h3>
                      <a href={repo.github_url + "/blob/" + intel.commit_sha + "/" + file + "#L" + line} target="_blank" rel="noopener noreferrer">View on GitHub</a>
                    </div>
                    <div className="toolbar">
                      <label>
                        Jump to symbol
                        <select value="" onChange={(e) => L(Number(e.target.value))}>
                          <option value="">Select a symbol</option>
                          {intel.symbols.filter((s) => s.path === file).map((s) => (
                            <option key={s.start + s.name} value={s.start}>{s.name} · L{s.start}</option>
                          ))}
                        </select>
                      </label>
                      <label>
                        Find in file
                        <input value={needle} onChange={(e) => setNeedle(e.target.value)} />
                      </label>
                      {needle && (
                        <button className="secondary" disabled={!matches.length} onClick={() => L(matches.find((n) => n > line) ?? matches[0])}>
                          {matches.length} matches · Next
                        </button>
                      )}
                    </div>
                    {lines.length > 200 && (
                      <div className="pager">
                        <button className="secondary" disabled={offset === 0} onClick={() => L(offset - 199)}>Previous lines</button>
                        <span className="muted">Lines {offset + 1}–{Math.min(offset + 200, lines.length)} of {lines.length}</span>
                        <button className="secondary" disabled={offset + 200 >= lines.length} onClick={() => L(offset + 201)}>Next lines</button>
                      </div>
                    )}
                    <div className="source">
                      {lines.slice(offset, offset + 200).map((s, j) => {
                        const i = offset + j;
                        return (
                          <div id={"src-" + (i + 1)} key={i} className={i + 1 === line ? "selected" : ""} onClick={() => L(i + 1)}>
                            <button aria-label={"Select line " + (i + 1)}>{i + 1}</button>
                            {hljs.getLanguage(lang) ? (
                              <code dangerouslySetInnerHTML={{ __html: hljs.highlight(s, { language: lang }).value }} />
                            ) : (
                              <code>{s}</code>
                            )}
                          </div>
                        );
                      })}
                    </div>
                    <button
                      onClick={() => {
                        A("Explain " + file + " at line " + line + " using repository evidence.");
                        select("AI Chat");
                      }}
                    >
                      Ask about selected line
                    </button>
                  </>
                ) : (
                  <Empty>Select a file from the tree to read its source.</Empty>
                )}
              </div>
            </div>
          )}

          {tab === "AI Chat" && <Chat api={api} base={base} version={version} path={question ? file : undefined} question={question} />}

          {tab === "Dependencies" && (
            <>
              <div className="stats">
                <Stat value={intel.packages.length} label="Declarations" />
                {Object.entries(counts(intel.packages.map((d) => d.ecosystem))).map(([k, n]) => <Stat key={k} value={n} label={k + " packages"} />)}
                <Stat value={new Set(intel.packages.map((d) => d.path)).size} label="Manifests" />
                <Stat value={intel.packages.filter((d) => vulnFor(d).length).length} label="With advisories" tone={intel.packages.some((d) => vulnFor(d).length) ? "danger" : undefined} />
              </div>
              {intel.packages.length ? (
                <Card
                  title="Packages"
                  action={
                    <div className="filters">
                      <input aria-label="Search packages" placeholder="Search packages" value={depSearch} onChange={(e) => DS(e.target.value)} />
                      <select aria-label="Declaration type" value={depKind} onChange={(e) => DK(e.target.value)}>
                        <option value="all">All types</option>
                        {depKinds.map((k) => <option key={k} value={k}>{k}</option>)}
                      </select>
                    </div>
                  }
                >
                  <div className="table-wrap">
                    <table>
                      <thead><tr><th>Package</th><th>Version</th><th>Type</th><th>Ecosystem</th><th>Manifest</th></tr></thead>
                      <tbody>
                        {shownDeps.slice(0, 500).map((d, i) => (
                          <tr key={i}>
                            <td><b>{d.name}</b>{vulnFor(d).map((f) => <small className="advisory" key={f.title}>{f.title}</small>)}</td>
                            <td className="mono">{d.version === "Unpinned" ? <span className="badge warn">Unpinned</span> : d.version}</td>
                            <td><span className="kind">{d.kind}</span></td>
                            <td>{d.ecosystem}</td>
                            <td><button className="linkish" onClick={() => open(d.path, d.line || 1)}>{d.path}{d.line ? ":" + d.line : ""}</button></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {shownDeps.length > 500 && <p className="muted">Showing 500 of {shownDeps.length}. Narrow the search to see more.</p>}
                  {!shownDeps.length && <p className="muted">No packages match.</p>}
                </Card>
              ) : (
                <Empty>No supported package declarations in this snapshot. RepoLens reads package.json, package-lock.json and requirements*.txt files.</Empty>
              )}
              {intel.packages.length > 0 && !intel.security.some((f) => f.tool === "osv-scanner") && (
                <p className="hint">Advisory matches come from OSV-Scanner during a security analysis. Run one from the Security view to check pinned versions.</p>
              )}
            </>
          )}

          {tab === "Security" && (
            <>
              <div className="toolbar">
                <button disabled={!!busy} onClick={() => task("Scanning this snapshot…", () => generate("security").then(() => undefined))}>
                  Run security analysis
                </button>
                {scanInfo?.created_at && (
                  <span className="muted">
                    Last scan {date(scanInfo.created_at)} · <span className={"badge" + (scanInfo.status === "completed" ? "" : " warn")}>{scanInfo.status}</span>
                  </span>
                )}
              </div>
              {latest ? (
                <>
                  <div className="stats sev-stats">
                    {severities.slice(0, 5).map((s) => (
                      <button key={s} className={"stat sev-card sev-" + s} aria-pressed={sevFilter === s} onClick={() => SF(sevFilter === s ? "all" : s)}>
                        <strong>{sevCounts[s] || 0}</strong>
                        <span>{s}</span>
                      </button>
                    ))}
                  </div>
                  {findings.length > 0 && (
                    <div className="filters">
                      <select aria-label="Filter by scanner" value={toolFilter} onChange={(e) => TF(e.target.value)}>
                        <option value="all">All scanners</option>
                        {[...new Set(findings.map((f) => f.tool))].map((t) => <option key={t} value={t}>{toolNames[t] || t}</option>)}
                      </select>
                      {(sevFilter !== "all" || toolFilter !== "all") && <button className="ghost" onClick={() => { SF("all"); TF("all"); }}>Clear filters</button>}
                    </div>
                  )}
                  {!findings.length && <Empty>{scanInfo ? "No verified findings in this snapshot." : "Loading findings…"}</Empty>}
                  <div className="findings">
                    {shownFindings.map((f, i) => (
                      <article key={i} className={"finding sev-border-" + f.severity.toLowerCase()}>
                        <div className="finding-head">
                          <Sev level={f.severity.toLowerCase()} />
                          <h3>{f.title.replace(/\s*\[[\w-]+\]$/, "")}</h3>
                          <span className="tool">{toolNames[f.tool] || f.tool}</span>
                        </div>
                        <button className="linkish mono" onClick={() => open(f.file_path, f.start_line)}>{f.file_path} · L{f.start_line}</button>
                        <pre>{f.evidence}</pre>
                        <p className="advice"><b>Recommendation:</b> {advice(f)}</p>
                        <a href={f.url} target="_blank" rel="noopener noreferrer">Verify source at this commit</a>
                      </article>
                    ))}
                  </div>
                  {scanInfo && scanInfo.errors.length > 0 && (
                    <Card title="Scanner notes" className="notes">
                      <ul>{scanInfo.errors.map((x) => <li key={x}>{x}</li>)}</ul>
                    </Card>
                  )}
                </>
              ) : (
                <Empty>No scan recorded for this snapshot. Run a security analysis to check for unsafe code patterns, hard-coded credentials and vulnerable dependencies.</Empty>
              )}
            </>
          )}

          {tab === "Documentation" && (
            <>
              <div className="toolbar">
                <button onClick={() => saveText(repo.name + "-guide.md", guideMarkdown())}>Download guide (Markdown)</button>
                <button className="secondary" disabled={!!busy} onClick={() => task("Generating project documentation…", () => generate("full").then(() => undefined))}>
                  Generate project documentation
                </button>
                <span className="muted">The full analysis is saved under Reports.</span>
              </div>
              <div className="doc">
                <Card title="About this project">
                  {repo.description && <p className="lead">{repo.description}</p>}
                  {readme === null ? <p className="muted">Loading README…</p> : readme ? <pre className="readme">{readme.split("\n").slice(0, 60).join("\n")}</pre> : <p className="muted">No README in this snapshot.</p>}
                </Card>
                <div className="grid-2">
                  <Card title="Tech stack">
                    <Bars counts={intel.languages} limit={8} />
                    {intel.frameworks.length > 0 && <div className="chips">{intel.frameworks.map((f) => <span className="chip strong" key={f}>{f}</span>)}</div>}
                  </Card>
                  <Card title="Getting started">
                    {setupSteps().length ? <pre className="commands">{setupSteps().join("\n")}</pre> : <p className="muted">No supported manifest was identified. Check the repository documentation for setup instructions.</p>}
                    <div className="chips">{Object.keys(manifests).map((p) => <button key={p} className="chip button-chip" onClick={() => open(p)}>{p}</button>)}</div>
                  </Card>
                </div>
                <div className="grid-2">
                  <Card title="Project structure">
                    <ul className="link-list">
                      {Object.entries(topLevel).sort((a, b) => b[1] - a[1]).slice(0, 12).map(([d, n]) => <li key={d}><span className="mono">{d}</span><span className="count">{n} files</span></li>)}
                    </ul>
                  </Card>
                  <Card title="Entry points and services">
                    {[...entries, ...routes, ...databases].length ? (
                      <ul className="link-list">
                        {[...entries, ...routes, ...databases].slice(0, 12).map((l, i) => (
                          <li key={i}><button className="linkish" onClick={() => open(l.path, l.line)}><span className="kind">{l.kind}</span> {l.kind === "Entry point" ? l.path : l.label}</button></li>
                        ))}
                      </ul>
                    ) : (
                      <p className="muted">Start with the README, then inspect the manifest and follow local imports in Architecture.</p>
                    )}
                  </Card>
                </div>
                <Card title="Connected modules">
                  {intel.edges.length ? (
                    <ul className="link-list">
                      {intel.edges.slice(0, 20).map(([a, b]) => (
                        <li key={a + ":" + b}><button className="linkish" onClick={() => open(a)}>{a}</button><span className="muted"> imports </span><button className="linkish" onClick={() => open(b)}>{b}</button></li>
                      ))}
                    </ul>
                  ) : (
                    <p className="muted">No resolved local imports.</p>
                  )}
                </Card>
                <Card title="Repository documentation">
                  {docs.length ? <div className="chips">{docs.map((p) => <button key={p} className="chip button-chip" onClick={() => open(p)}>{p}</button>)}</div> : <p className="muted">No Markdown documentation files.</p>}
                </Card>
              </div>
            </>
          )}

          {tab === "Reports" && (
            <>
              <div className="toolbar">
                <button disabled={!!busy} onClick={() => task("Generating report…", () => generate("full").then(() => undefined))}>Generate report</button>
                <button className="secondary" disabled={!!busy} onClick={() => task("Generating architecture report…", () => generate("architecture").then(() => undefined))}>Architecture only</button>
                <button className="secondary" disabled={!!busy} onClick={() => task("Generating security report…", () => generate("security").then(() => undefined))}>Security only</button>
              </div>
              {!runs.length && <Empty>No saved reports for this commit. Generate one to download it as PDF, Markdown or JSON.</Empty>}
              <div className="report-list">
                {runs.map((r) => (
                  <article key={r._id} className="report-card">
                    <div className="report-meta">
                      <strong>{(r.task || "analysis")[0].toUpperCase() + (r.task || "analysis").slice(1)} analysis</strong>
                      <span className={"badge" + (r.status === "completed" ? "" : " warn")}>{r.status}</span>
                      <span className="muted">{date(r.created_at)}</span>
                      {r.errors.length > 0 && <span className="muted">{r.errors.length} notes</span>}
                    </div>
                    <div className="report-actions">
                      <button className="secondary" disabled={!!busy} onClick={() => task("", () => showPreview(r))}>{preview?.id === r._id ? "Hide preview" : "Preview"}</button>
                      {["pdf", "md", "json"].map((f) => (
                        <button disabled={!!busy} key={f} onClick={() => task("", () => download(r, f))}>{f.toUpperCase()}</button>
                      ))}
                    </div>
                    {preview?.id === r._id && <pre className="report-preview">{preview.text}</pre>}
                  </article>
                ))}
              </div>
            </>
          )}

          {tab === "History" && (
            <>
              <Card title="Compare snapshots">
                <label>
                  Compare this commit with
                  <select
                    value={compareWith}
                    onChange={(e) => {
                      const id = e.target.value;
                      CW(id);
                      H(null);
                      if (id) task("Loading snapshot…", async () => H(await api.request(base + "/intelligence?version_id=" + id)));
                    }}
                  >
                    <option value="">Choose another snapshot</option>
                    {jobs.filter((j) => j.status === "completed" && j.version_id !== version).map((j) => (
                      <option key={j.id} value={j.version_id}>{j.branch} · {short(j.commit_sha)} · {date(j.updated_at)}</option>
                    ))}
                  </select>
                </label>
                {!jobs.some((j) => j.status === "completed" && j.version_id !== version) && (
                  <p className="muted">Analyze another branch or commit of this repository to compare snapshots.</p>
                )}
                {prior && diff && (
                  <div className="diff">
                    <p className="muted">
                      {priorJob ? short(priorJob.commit_sha) : "Selected"} → {short(intel.commit_sha)} (this snapshot)
                    </p>
                    <table>
                      <thead><tr><th>Metric</th><th>Selected</th><th>This snapshot</th><th>Change</th></tr></thead>
                      <tbody>
                        {([
                          ["Files", prior.files.length, intel.files.length],
                          ["Directories", prior.directories.length, intel.directories.length],
                          ["Symbols", prior.symbols.length, intel.symbols.length],
                          ["Import relationships", prior.edges.length, intel.edges.length],
                          ["Dependencies", prior.packages.length, intel.packages.length],
                          ["Security findings", scanned(prior.scan_status) ? prior.security.length : "–", scanned(intel.scan_status) ? intel.security.length : "–"],
                        ] as [string, number | string, number | string][]).map(([k, a, b]) => (
                          <tr key={k}>
                            <td>{k}</td>
                            <td>{a}</td>
                            <td>{b}</td>
                            <td className={typeof a === "number" && typeof b === "number" ? (b > a ? "up" : b < a ? "down" : "") : ""}>
                              {typeof a === "number" && typeof b === "number" ? (b - a > 0 ? "+" : "") + (b - a) : "–"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <div className="grid-3">
                      <Card title={"Added files (" + diff.added.length + ")"}><ul className="link-list">{diff.added.slice(0, 15).map((p) => <li key={p}><button className="linkish" onClick={() => open(p)}>{p}</button></li>)}</ul></Card>
                      <Card title={"Removed files (" + diff.removed.length + ")"}><ul className="link-list">{diff.removed.slice(0, 15).map((p) => <li key={p} className="mono">{p}</li>)}</ul></Card>
                      <Card title={"Changed files (" + diff.changed.length + ")"}><ul className="link-list">{diff.changed.slice(0, 15).map((p) => <li key={p}><button className="linkish" onClick={() => open(p)}>{p}</button></li>)}</ul></Card>
                    </div>
                    {(diff.depAdded.length > 0 || diff.depRemoved.length > 0 || diff.depChanged.length > 0) && (
                      <Card title="Dependency changes">
                        <ul className="link-list plain">
                          {diff.depAdded.map((d) => <li key={"a" + d}><span className="badge">added</span> {d}</li>)}
                          {diff.depRemoved.map((d) => <li key={"r" + d}><span className="badge err">removed</span> {d}</li>)}
                          {diff.depChanged.map((d) => <li key={"c" + d}><span className="badge info">changed</span> {d}</li>)}
                        </ul>
                      </Card>
                    )}
                    {scanned(prior.scan_status) && scanned(intel.scan_status) ? (
                      <p>
                        New findings: <b>{diff.newFindings.length}</b> · Resolved: <b>{diff.resolved.length}</b>
                      </p>
                    ) : (
                      <p className="hint">Two completed security scans are required to compare findings. Run a security analysis on both snapshots.</p>
                    )}
                  </div>
                )}
              </Card>
              <Card title="Analysis timeline">
                <ol className="timeline">
                  {jobs.map((j) => (
                    <li key={j.id} className={j.version_id === version ? "current" : ""}>
                      <a href={j.status === "completed" ? base + "?version=" + j.version_id : base + "/analyzing?job=" + j.id}>
                        {j.branch} · {short(j.commit_sha)}
                      </a>
                      <span className={"badge" + (j.status === "completed" ? "" : j.status === "failed" ? " err" : " warn")}>{j.status}</span>
                      <span className="muted">{date(j.updated_at)}{j.version_id === version ? " · viewing" : ""}</span>
                    </li>
                  ))}
                </ol>
              </Card>
            </>
          )}
        </section>
      </div>
    </div>
  );
}

function Compare({ api }: { api: Api }) {
  const [repos, R] = useState<Repo[]>([]),
    [ids, S] = useState<string[]>([]),
    [rows, D] = useState<Data[]>([]),
    [failed, X] = useState<string[]>([]),
    [filter, Q] = useState(""),
    [err, E] = useState(""),
    [loading, Lo] = useState(true),
    [busy, B] = useState(false);
  useEffect(() => {
    (async () => {
      const all: Repo[] = [];
      for (;;) {
        const page = await api.request("/repositories?offset=" + all.length);
        all.push(...page);
        if (page.length < 50) break;
      }
      R(all);
    })()
      .catch((e) => E(e.message))
      .finally(() => Lo(false));
  }, []);
  async function compare() {
    B(true);
    E("");
    X([]);
    try {
      const settled = await Promise.allSettled(ids.map((id) => load(api, id)));
      D(settled.flatMap((r) => (r.status === "fulfilled" ? [r.value] : [])));
      X(settled.flatMap((r) => (r.status === "rejected" ? [r.reason instanceof Error ? r.reason.message : String(r.reason)] : [])));
    } finally {
      B(false);
    }
  }
  const metrics: [string, (d: Data) => React.ReactNode][] = [
    ["Commit", (d) => <span className="mono">{short(d.intel.commit_sha)}</span>],
    ["Files", (d) => d.intel.files.length],
    ["Directories", (d) => d.intel.directories.length],
    ["Symbols", (d) => d.intel.symbols.length],
    ["Import relationships", (d) => d.intel.edges.length],
    ["Dependencies", (d) => d.intel.packages.length],
    ["Main language", (d) => Object.entries(d.intel.languages).sort((a, b) => b[1] - a[1])[0]?.[0] || "–"],
    ["Frameworks", (d) => d.intel.frameworks.join(", ") || "None detected"],
    ["Documentation files", (d) => d.intel.files.filter((f) => isDoc(f.path)).length],
    ["API routes", (d) => d.intel.landmarks.filter((l) => l.kind === "API route").length],
    ["Security", (d) => (d.intel.scan_status ? d.intel.security.length + " findings (" + d.intel.scan_status + ")" : "No scan")],
    ["Parse warnings", (d) => d.intel.warnings.length],
  ];
  const visible = repos.filter((r) => (r.owner + "/" + r.name).toLowerCase().includes(filter.toLowerCase()));
  return (
    <div className="compare">
      <Card
        title="Select repositories"
        action={<span className="muted">{ids.length} selected · choose two or more</span>}
      >
        {loading && <p className="muted">Loading repositories…</p>}
        {!loading && !repos.length && <Empty>No repositories yet. Analyze a repository first.</Empty>}
        {repos.length > 8 && <input className="compare-filter" aria-label="Filter repositories" placeholder="Filter repositories" value={filter} onChange={(e) => Q(e.target.value)} />}
        <fieldset className="repo-picker" aria-label="Select repositories">
          {visible.map((r) => (
            <label key={r.id} className={ids.includes(r.id) ? "picked" : ""}>
              <input
                type="checkbox"
                checked={ids.includes(r.id)}
                onChange={(e) => {
                  S(e.target.checked ? [...ids, r.id] : ids.filter((x) => x !== r.id));
                  D([]);
                  X([]);
                }}
              />
              <span className="repo-avatar" aria-hidden="true">{r.name.slice(0, 2)}</span>
              <span>
                <b>{r.owner}/{r.name}</b>
                <small>{r.default_branch} · {r.visibility}</small>
              </span>
            </label>
          ))}
        </fieldset>
        <div className="toolbar">
          <button disabled={busy || ids.length < 2} onClick={compare}>{busy ? "Comparing…" : "Compare snapshots"}</button>
          {ids.length > 0 && <button className="ghost" onClick={() => { S([]); D([]); X([]); }}>Clear selection</button>}
        </div>
      </Card>
      {err && <p className="alert error" role="alert">{err}</p>}
      {failed.map((m) => <p className="alert error" role="alert" key={m}>{m}</p>)}
      {rows.length > 0 && (
        <>
          <Card title="Side-by-side metrics">
            <div className="table-wrap">
              <table className="compare-table">
                <thead>
                  <tr>
                    <th>Metric</th>
                    {rows.map((d) => <th key={d.repo.id}>{d.repo.owner}/{d.repo.name}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {metrics.map(([k, fn]) => (
                    <tr key={k}>
                      <td>{k}</td>
                      {rows.map((d) => <td key={d.repo.id}>{fn(d)}</td>)}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="muted">Observed metrics only; RepoLens does not compute a composite quality score.</p>
          </Card>
          <div className="compare-cards">
            {rows.map((d) => (
              <article key={d.repo.id} className="card">
                <div className="card-head">
                  <h3>{d.repo.name}</h3>
                  <a className="button-link secondary" href={"/repositories/" + d.repo.id + "?version=" + d.version}>Open workspace</a>
                </div>
                <p className="muted">{d.repo.description || d.repo.owner + "/" + d.repo.name}</p>
                <Bars counts={d.intel.languages} limit={6} />
              </article>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

export async function mount(node: HTMLElement, api: Api) {
  const css = document.createElement("link");
  css.rel = "stylesheet";
  css.href = "/workspace-assets/studio.css";
  document.head.append(css);
  document.body.classList.add("studio");
  if (location.pathname === "/compare") {
    api.title("Compare repositories", "Side by side");
    createRoot(node).render(<Compare api={api} />);
    return;
  }
  const data = await load(api, location.pathname.split("/")[2], new URLSearchParams(location.search).get("version"));
  api.title(data.repo.name, "Repository workspace");
  createRoot(node).render(<Studio data={data} api={api} />);
}
