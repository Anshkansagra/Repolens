import React, { useEffect, useState, useRef } from "react";
import { createRoot } from "react-dom/client";
import { ReactFlow, Background, Controls } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import hljs from "highlight.js/lib/common";

import "./studio.css";

type Api = {
  request: (url: string, method?: string, data?: unknown) => Promise<any>;
  sourceSearch: (
    base: string,
    id: string,
    path?: string,
    question?: string,
  ) => Promise<HTMLElement>;
  title: (name: string) => void;
};
type Repo = {
  description?:string;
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
  updated_at: number;
};
type FileRow = { path: string; language: string; size: number };
type Sym = {
  name: string;
  path: string;
  start: number;
  end: number;
  kind: string;
};
type Dep = {
  name: string;
  path: string;
  kind: string;
  version: string;
  ecosystem: string;
};
type Run = {
  _id: string;
  task: string;
  status: string;
  created_at: number;
  errors: string[];
};
type Intel = {
  landmarks:{path:string,line:number,label:string,kind:string}[];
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
type Finding = {
  tool: string;
  title: string;
  severity: string;
  file_path: string;
  start_line: number;
  evidence: string;
  url: string;
};
type Data = { repo: Repo; jobs: Job[]; version: string; intel: Intel };
const primaryViews: Record<string,string> = {"Overview":"Overview", "AI Chat":"Ask", "Code Explorer":"Explore"};
const tabs = [
  "Overview",
  "Architecture",
  "Code Explorer",
  "AI Chat",
  "Security",
  "Dependencies",
  "Documentation",
  "Reports",
  "History",
];
const date = (n: number) => new Date(n * 1000).toLocaleString();
async function load(
  api: Api,
  id: string,
  selected?: string | null,
): Promise<Data> {
  const base = "/repositories/" + id;
  const [repo, jobs]: [Repo, Job[]] = await Promise.all([
    api.request(base),
    api.request(base + "/analysis"),
  ]);
  const job = jobs.find(
    (j) => j.status === "completed" && (!selected || j.version_id === selected),
  );
  if (!job && !selected && location.pathname === base) {
    location.replace(base + "/analyzing");
  }
  if (!job)
    throw new Error(
      "This repository has no completed analysis for the selected snapshot.",
    );
  return {
    repo,
    jobs,
    version: job.version_id,
    intel: await api.request(
      base + "/intelligence?version_id=" + job.version_id,
    ),
  };
}
function Bars({ counts }: { counts: Record<string, number> }) {
  const max = Math.max(1, ...Object.values(counts));
  return (
    <div className="bars">
      {Object.entries(counts)
        .sort((a, b) => b[1] - a[1])
        .map(([k, n]) => (
          <div key={k}>
            <span>{k}</span>
            <meter min={0} max={max} value={n} />
            <b>{n}</b>
          </div>
        ))}
    </div>
  );
}
function counts(items: string[]) {
  return items.reduce<Record<string, number>>((o, k) => {
    o[k] = (o[k] ?? 0) + 1;
    return o;
  }, {});
}
function Chat({
  api,
  base,
  version,
  path,
  question,
}: {
  api: Api;
  base: string;
  version: string;
  path?: string;
  question?: string;
}) {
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
  return <div ref={host} />;
}
function Tree({
  paths,
  open,
  selectedFile,
  prefix = "",
}: {
  paths: string[];
  open: (p: string) => void;
  selectedFile: string;
  prefix?: string;
}) {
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
        <details key={d}>
          <summary>{d}</summary>
          <Tree paths={ps} prefix={prefix + d} open={open} selectedFile={selectedFile} />
        </details>
      ))}
      {leaves.map((p) => (
        <button key={p} aria-current={selectedFile === p ? "true" : undefined} onClick={() => open(p)}>
          {p.slice(prefix.length)}
        </button>
      ))}
    </>
  );
}
function Studio({ api, data }: { api: Api; data: Data }) {
  const { repo, intel, jobs, version } = data,
    base = "/repositories/" + repo.id,
    q = "?version_id=" + version;
  const [tab, T] = useState(
    tabs.includes(location.hash.slice(1).replaceAll("%20"," "))
      ? location.hash.slice(1).replaceAll("%20"," ")
      : "Overview",
  );
  const query = new URLSearchParams(location.search);
  const [needle, setNeedle]=useState("");
  const [file, F] = useState(intel.files.find(f=>f.path===query.get("file"))?.path || ""),
    [line, L] = useState(Math.max(1, Number(query.get("line")) || 1)),
    [source, S] = useState(""),
    [filter, Q] = useState(""),
    [question, A] = useState("");
  const [busy, B] = useState(false),
    [error, E] = useState(""),
    [runs, R] = useState(intel.runs),
    [findings, V] = useState<Finding[]>([]),
    [issues, I] = useState<string[]>([]),
    [securityReady, Y] = useState(false),
    [report, P] = useState(""),
    [prior, H] = useState<Intel | null>(null);
  const lines=source.split("\n");
  const offset=Math.floor((Math.min(line,lines.length)-1)/200)*200;
  const matches=needle?lines.flatMap((text,i)=>text.toLowerCase().includes(needle.toLowerCase())?[i+1]:[]):[];
  function select(t: string) {
    T(t);
    history.replaceState(null, "", "#" + encodeURIComponent(t));
    E("");
  }
  function open(path: string, n = 1) {
    F(path);
    L(n);
    select("Code Explorer");
  }
  useEffect(() => {
    if (!file) return;
    let active = true;
    S("");
    api
      .request(
        base + "/files/content" + q + "&path=" + encodeURIComponent(file),
      )
      .then((r) => {
        if (active) S(r.content);
      })
      .catch((e) => {
        if (active) E(e.message);
      });
    return () => {
      active = false;
    };
  }, [file]);
  useEffect(() => {
    document
      .getElementById("src-" + line)
      ?.scrollIntoView({ block: "nearest" });
  }, [line, source, tab]);
  const latest = runs.find((r) => r.task === "security" || r.task === "full");
  useEffect(() => {
    if (tab !== "Security" || !latest) return;
    let active = true;
    api
      .request(base + "/security/findings" + q)
      .then((r) => {
        if (active) {
          V(r.findings);
          I(r.errors);
          Y(true);
        }
      })
      .catch((e) => {
        if (active) E(e.message);
      });
    return () => {
      active = false;
    };
  }, [tab, latest?._id]);
  async function task(fn: () => Promise<void>) {
    B(true);
    E("");
    try {
      await fn();
    } catch (e) {
      E(String(e));
    } finally {
      B(false);
    }
  }
  async function generate(kind: string) {
    const r = await api.request(base + "/agent-runs", "POST", {
      version_id: version,
      task: kind,
    });
    R((prev) => [r, ...prev]);
    P(r.report);
    I(r.errors);
  }
  async function save(r: Run, fmt: string) {
    const blob = await api.request(
      base + "/agent-runs/" + r._id + "/report" + q + "&format=" + fmt,
    );
    const u = URL.createObjectURL(blob),
      a = document.createElement("a");
    a.href = u;
    a.download = repo.name + "-" + intel.commit_sha.slice(0, 8) + "." + fmt;
    a.click();
    setTimeout(() => URL.revokeObjectURL(u), 5000);
  }
  const paths = intel.files.map((f) => f.path),
    job = jobs.find(
      (j) => j.version_id === version && j.status === "completed",
    )!;
  const lang =
    intel.files.find((f) => f.path === file)?.language.toLowerCase() || "";
  return (
    <>
      <div className="commit">
        <a href={repo.github_url}>
          {repo.owner}/{repo.name}
        </a>
        <span>
          {job.branch} · {intel.commit_sha.slice(0, 12)} · {repo.visibility}
        </span>
      </div>
      <div className="repository-layout">
      <nav className="studio-tabs" aria-label="Repository views">
        {Object.entries(primaryViews).map(([t,label]) => (
          <button
            key={t}
            aria-current={t === tab ? "page" : undefined}
            onClick={() => select(t)}
          >
            {label}
          </button>
        ))}
        <div className="analysis-links">
          <span className="section-label">Analysis</span>
          {tabs.filter(t => !(t in primaryViews)).map(t => (
            <button key={t} aria-current={t === tab ? "page" : undefined} onClick={() => select(t)}>{t}</button>
          ))}
        </div>
        <label className="analysis-picker">
          Analysis views
          <select value={tab in primaryViews ? "" : tab} onChange={e => { if (e.target.value) select(e.target.value); }}>
            <option value="">Choose a view</option>
            {tabs.filter(t => !(t in primaryViews)).map(t => <option key={t}>{t}</option>)}
          </select>
        </label>
      </nav>
      <section className="repository-content" aria-label="Current view">
      <h2>{tab === "AI Chat" ? "Ask RepoLens" : tab}</h2>
      {error && <p role="alert">{error}</p>}
      {busy && <p role="status">Working on this snapshot…</p>}
      {tab === "Overview" && (
        <>
          {repo.description&&<p>{repo.description}</p>}
          <div className="stats">
            {[
              [intel.files.length, "Files"],
              [intel.directories.length, "Directories"],
              [intel.symbols.length, "Symbols"],
              [intel.packages.length, "Declared dependencies"],
            ].map(([v, k]) => (
              <div key={k}>
                <strong>{v}</strong>
                {k}
              </div>
            ))}
          </div>
          <p>
            Analyzed {date(job.updated_at)} · Default branch{" "}
            {repo.default_branch}
          </p>
          <p>
            Detected frameworks:{" "}
            {intel.frameworks.join(", ") ||
              "None identified in supported manifests"}
          </p>
          <h3>Files by language</h3>
          <Bars counts={intel.languages} />
          <h3>Files by module</h3>
          <Bars
            counts={counts(
              paths.map((p) =>
                p.includes("/") ? p.split("/")[0] : "Repository root",
              ),
            )}
          />
          {intel.warnings.length > 0 && (
            <p className="warning">Parsing was incomplete for {intel.warnings.join(", ")}.</p>
          )}
        </>
      )}
      {tab === "Architecture" && (
        <>
          <p>
            {intel.edges.length} resolved local imports. Select a file to open
            its source.
          </p>
          {intel.landmarks.map((s,i)=><button key={i} onClick={()=>open(s.path,s.line)}>{s.kind} · {s.label}</button>)}
          {paths.length > 0 && (
            <div className="graph">
              <ReactFlow
                nodes={paths.map((p, i) => ({
                  id: p,
                  data: { label: p },
                  position: { x: (i % 3) * 280, y: Math.floor(i / 3) * 80 },
                }))}
                edges={intel.edges.map(([source, target]) => ({
                  id: JSON.stringify([source, target]),
                  source,
                  target,
                  animated: false,
                }))}
                fitView
                nodesDraggable={false}
                onNodeClick={(_, node) => open(node.id)}
              >
                <Background />
                <Controls />
              </ReactFlow>
            </div>
          )}
        </>
      )}
      {tab === "Code Explorer" && (
        <div className="explorer">
          <aside>
            <label>
              Find file
              <input value={filter} onChange={(e) => Q(e.target.value)} />
            </label>
            <Tree
              selectedFile={file}
              paths={paths.filter((p) =>
                p.toLowerCase().includes(filter.toLowerCase()),
              )}
              open={(p) => open(p)}
            />
          </aside>
          <div>
            {file ? (
              <>
                <h3>{file}</h3>
                <label>
                  Jump to symbol
                  <select value="" onChange={(e) => L(Number(e.target.value))}>
                    <option value="">Select a symbol</option>
                    {intel.symbols
                      .filter((s) => s.path === file)
                      .map((s) => (
                        <option key={s.start + s.name} value={s.start}>
                          {s.name} · L{s.start}
                        </option>
                      ))}
                  </select>
                </label>
                <label>Find in file<input value={needle} onChange={e=>setNeedle(e.target.value)}/></label>
                {needle&&<button disabled={!matches.length} onClick={()=>L(matches.find(n=>n>line)??matches[0])}>{matches.length} matches · Next</button>}
                {lines.length>200&&<div><button disabled={offset===0} onClick={()=>L(offset-199)}>Previous lines</button><button disabled={offset+200>=lines.length} onClick={()=>L(offset+201)}>Next lines</button></div>}
                <div className="source">
                  {lines.slice(offset,offset+200).map((s, j) => {const i=offset+j;return (
                    <div
                      id={"src-" + (i + 1)}
                      key={i}
                      className={i + 1 === line ? "selected" : ""}
                      onClick={() => L(i + 1)}
                    >
                      <button aria-label={"Select line " + (i + 1)}>
                        {i + 1}
                      </button>
                      {hljs.getLanguage(lang) ? (
                        <code
                          dangerouslySetInnerHTML={{
                            __html: hljs.highlight(s, { language: lang }).value,
                          }}
                        />
                      ) : (
                        <code>{s}</code>
                      )}
                    </div>
                  )})}
                </div>
                <button
                  onClick={() => {
                    A(
                      "Explain " +
                        file +
                        " at line " +
                        line +
                        " using repository evidence.",
                    );
                    select("AI Chat");
                  }}
                >
                  Ask about selected line
                </button>
              </>
            ) : (
              <p>Select a file to read its source.</p>
            )}
          </div>
        </div>
      )}
      {tab === "AI Chat" && (
        <Chat
          api={api}
          base={base}
          version={version}
          path={question ? file : undefined}
          question={question}
        />
      )}
      {tab === "Dependencies" && (
        <>
          <Bars counts={counts(intel.packages.map((d) => d.kind))} />
          {intel.packages.length ? (
            <table>
              <thead>
                <tr>
                  <th>Package</th>
                  <th>Version</th>
                  <th>Ecosystem</th>
                  <th>Manifest</th>
                </tr>
              </thead>
              <tbody>
                {intel.packages.map((d, i) => (
                  <tr key={i}>
                    <td>{d.name}</td>
                    <td>
                      {d.version}
                      {intel.security
                        .filter(
                          (f) =>
                            f.tool === "osv-scanner" &&
                            f.file_path === d.path &&
                            f.title.startsWith(d.name + " "),
                        )
                        .map((f) => (
                          <small key={f.title}>{f.title}</small>
                        ))}
                    </td>
                    <td>{d.ecosystem}</td>
                    <td>
                      <button onClick={() => open(d.path)}>{d.path}</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p>No supported package declarations in this snapshot.</p>
          )}
        </>
      )}
      {tab === "Security" && (
        <>
          <button
            disabled={busy}
            onClick={() => task(() => generate("security"))}
          >
            Run security analysis
          </button>
          {issues.map((x) => (
            <p className="warning" key={x}>{x}</p>
          ))}
          <Bars counts={counts(findings.map((f) => f.severity))} />
          {!findings.length && (
            <p>
              {securityReady
                ? "No verified findings returned."
                : latest
                  ? "Loading findings…"
                  : "No scan recorded for this snapshot."}
            </p>
          )}
          {findings.map((f, i) => (
            <article key={i}>
              <h3>{f.title}</h3>
              <p className="finding-level" data-severity={f.severity.toLowerCase()}>
                {f.severity} · {f.tool}
              </p>
              <button onClick={() => open(f.file_path, f.start_line)}>
                {f.file_path} · L{f.start_line}
              </button>
              <pre>{f.evidence}</pre>
              <p>
                {f.tool === "gitleaks"
                  ? "Review the suspected credential. Revoke and rotate it if it is valid."
                  : f.tool === "semgrep"
                    ? "Review certificate verification and configure a trusted CA bundle."
                    : "Review the advisory and update the pinned dependency to a supported fixed version."}
              </p>
              <a href={f.url}>Verify source at this commit</a>
            </article>
          ))}
        </>
      )}
      {tab === "Documentation" && (
        <>
          <button disabled={busy} onClick={() => task(() => generate("full"))}>
            Generate project documentation
          </button>
          {report && <pre>{report}</pre>}
          {issues.map((e) => (
            <p className="warning" key={e}>{e}</p>
          ))}
          <h3>Developer onboarding</h3>
          <p>
            Start with the repository documentation below, then inspect the
            manifest and follow local imports in Architecture.
          </p>
          <h3>Installation and configuration</h3>
          {[...new Set(intel.packages.map((d) => d.path))].map((p) => (
            <button key={p} onClick={() => open(p)}>
              {p}
            </button>
          ))}
          {!intel.packages.length && (
            <p>
              No supported package manifest was identified. Check the repository
              documentation for setup instructions.
            </p>
          )}
          <h3>Connected modules</h3>
          {intel.edges.slice(0, 20).map(([a, b]) => (
            <p key={a + ":" + b}>
              <button onClick={() => open(a)}>{a}</button> imports{" "}
              <button onClick={() => open(b)}>{b}</button>
            </p>
          ))}
          {!intel.edges.length && <p>No resolved local imports.</p>}
          <h3>Repository documentation</h3>
          {paths
            .filter((p) => /readme|\.md$/i.test(p))
            .map((p) => (
              <p key={p}>
                <button onClick={() => open(p)}>{p}</button>
              </p>
            ))}
        </>
      )}
      {tab === "Reports" && (
        <>
          <button disabled={busy} onClick={() => task(() => generate("full"))}>
            Generate report
          </button>
          {!runs.length && <p>No saved reports for this commit.</p>}
          {runs.map((r) => (
            <article key={r._id}>
              <strong>{r.task} analysis</strong>
              <p>
                {r.status} · {date(r.created_at)}
              </p>
              {["pdf", "md", "json"].map((f) => (
                <button
                  disabled={busy}
                  key={f}
                  onClick={() => task(() => save(r, f))}
                >
                  {f.toUpperCase()}
                </button>
              ))}
            </article>
          ))}
        </>
      )}
      {tab === "History" && (
        <>
          <label>
            Compare this commit with
            <select
              defaultValue=""
              onChange={(e) => {
                const id = e.target.value;
                H(null);
                if (id)
                  task(async () =>
                    H(
                      await api.request(
                        base + "/intelligence?version_id=" + id,
                      ),
                    ),
                  );
              }}
            >
              <option value="">Choose another snapshot</option>
              {jobs
                .filter(
                  (j) => j.status === "completed" && j.version_id !== version,
                )
                .map((j) => (
                  <option key={j.id} value={j.version_id}>
                    {j.branch} · {j.commit_sha.slice(0, 12)}
                  </option>
                ))}
            </select>
          </label>
          {prior && (
            <>
              <p>
                Files {prior.files.length} → {paths.length} · Import
                relationships {prior.edges.length} → {intel.edges.length}
              </p>
              {prior.scan_status === "completed" &&
              intel.scan_status === "completed" ? (
                <p>
                  New findings:{" "}
                  {
                    intel.security.filter(
                      (f) =>
                        !prior.security.some(
                          (p) =>
                            p.title === f.title && p.file_path === f.file_path,
                        ),
                    ).length
                  }{" "}
                  · Resolved:{" "}
                  {
                    prior.security.filter(
                      (f) =>
                        !intel.security.some(
                          (p) =>
                            p.title === f.title && p.file_path === f.file_path,
                        ),
                    ).length
                  }
                </p>
              ) : (
                <p>
                  Two completed security scans are required to compare findings.
                </p>
              )}
            </>
          )}
        </>
      )}
      {tab === "History" &&
        jobs.map((j) => (
          <article key={j.id}>
            <a
              href={
                j.status === "completed"
                  ? base + "?version=" + j.version_id
                  : base + "/analyzing?job=" + j.id
              }
            >
              {j.branch} · {j.commit_sha.slice(0, 12)}
            </a>
            <p>
              {j.status} · {date(j.updated_at)}
            </p>
          </article>
        ))}
      </section>
      </div>
    </>
  );
}
function Compare({ api }: { api: Api }) {
  const [repos, R] = useState<Repo[]>([]),
    [ids, S] = useState<string[]>([]),
    [rows, D] = useState<Data[]>([]),
    [err, E] = useState(""),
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
    })().catch((e) => E(e.message));
  }, []);
  return (
    <>
      <label>
        Select repositories
        <select
          multiple
          value={ids}
          onChange={(e) => {
            S([...e.target.selectedOptions].map((o) => o.value));
            D([]);
          }}
        >
          {repos.map((r) => (
            <option value={r.id} key={r.id}>
              {r.owner}/{r.name}
            </option>
          ))}
        </select>
      </label>
      <button
        disabled={busy || ids.length < 2}
        onClick={async () => {
          B(true);
          E("");
          try {
            D(await Promise.all(ids.map((id) => load(api, id))));
          } catch (e) {
            E(String(e));
          } finally {
            B(false);
          }
        }}
      >
        Compare snapshots
      </button>
      {err && <p role="alert">{err}</p>}
      <div className="stats">
        {rows.map((d) => (
          <article key={d.repo.id}>
            <h3>{d.repo.name}</h3>
            <p>{d.intel.commit_sha.slice(0, 12)}</p>
            <Bars counts={d.intel.languages} />
            <p>
              {d.intel.directories.length} directories · {d.intel.edges.length}{" "}
              import relationships · {d.intel.packages.length} dependencies
            </p>
            <p>
              Frameworks: {d.intel.frameworks.join(", ") || "None detected"} ·
              Documentation files:{" "}
              {d.intel.files.filter((f) => /readme|\.md$/i.test(f.path)).length}
            </p>
            <p>
              Security:{" "}
              {d.intel.scan_status
                ? d.intel.security.length +
                  " findings (" +
                  d.intel.scan_status +
                  ")"
                : "No scan"}{" "}
              · Parse warnings: {d.intel.warnings.length}
            </p>
            <a href={"/repositories/" + d.repo.id + "?version=" + d.version}>
              Open workspace
            </a>
          </article>
        ))}
      </div>
    </>
  );
}
export async function mount(node: HTMLElement, api: Api) {
  const css = document.createElement("link");
  css.rel = "stylesheet";
  css.href = "/workspace-assets/studio.css";
  document.head.append(css);
  document.body.classList.add("studio");
  if (location.pathname === "/compare") {
    api.title("Compare repositories");
    createRoot(node).render(<Compare api={api} />);
    return;
  }
  const data = await load(
    api,
    location.pathname.split("/")[2],
    new URLSearchParams(location.search).get("version"),
  );
  api.title(data.repo.name);
  createRoot(node).render(<Studio data={data} api={api} />);
}
