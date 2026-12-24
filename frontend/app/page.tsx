"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, authedImageUrl, download, getToken, screenshotUrl } from "../lib/api";

type Project = any;
type Detail = any;

const statusColor: Record<string, string> = {
  passed: "bg-emerald-900 text-emerald-300",
  failed: "bg-rose-900 text-rose-300",
  flaky: "bg-amber-900 text-amber-300",
  error: "bg-purple-900 text-purple-300",
  done: "bg-emerald-900 text-emerald-300",
  running: "bg-sky-900 text-sky-300",
  queued: "bg-slate-700 text-slate-200",
  critical: "bg-rose-600 text-white",
  high: "bg-rose-900 text-rose-300",
  medium: "bg-amber-900 text-amber-300",
  low: "bg-slate-700 text-slate-200",
};

function Badge({ value }: { value: string }) {
  return <span className={`badge ${statusColor[value] || "bg-slate-700 text-slate-200"}`}>{value}</span>;
}

export default function Home() {
  const [user, setUser] = useState<any>(null);
  const [email, setEmail] = useState("demo@testpilot.test");
  const [password, setPassword] = useState("Password123");
  const [projects, setProjects] = useState<Project[]>([]);
  const [detail, setDetail] = useState<Detail>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [shot, setShot] = useState("");
  const [monitorInterval, setMonitorInterval] = useState(24);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState("viewer");
  const [showNewProject, setShowNewProject] = useState(false);
  const [visualImages, setVisualImages] = useState<Record<string, string>>({});
  const pollRef = useRef<any>(null);

  // create-project form
  const [form, setForm] = useState({
    name: "", target_url: "", openapi_url: "", openapi_text: "",
    permission_confirmed: false, max_pages: 10, max_tests: 50,
    auth_header_name: "Authorization", auth_header_value: "",
  });

  const loadProjects = useCallback(async () => {
    setProjects(await api("/api/projects"));
  }, []);

  const loadDetail = useCallback(async (id: number) => {
    const d = await api(`/api/projects/${id}`);
    setDetail(d);
    const active = d.runs.some((r: any) => ["queued", "running"].includes(r.status));
    if (active && !pollRef.current) {
      pollRef.current = setInterval(async () => {
        const fresh = await api(`/api/projects/${id}`);
        setDetail(fresh);
        if (!fresh.runs.some((r: any) => ["queued", "running"].includes(r.status))) {
          clearInterval(pollRef.current);
          pollRef.current = null;
        }
      }, 1500);
    }
    return d;
  }, []);

  useEffect(() => {
    if (getToken()) {
      api("/api/auth/me")
        .then((u) => { setUser(u); loadProjects(); })
        .catch(() => window.localStorage.removeItem("testpilot_token"));
    }
  }, [loadProjects]);

  async function act(label: string, fn: () => Promise<void>) {
    setBusy(label);
    setError("");
    try {
      await fn();
    } catch (e: any) {
      setError(e.message || String(e));
    } finally {
      setBusy("");
    }
  }

  const login = () =>
    act("login", async () => {
      const r = await api("/api/auth/login", {
        method: "POST", body: JSON.stringify({ email, password }),
      });
      window.localStorage.setItem("testpilot_token", r.token);
      setUser(r.user);
      await loadProjects();
    });

  const register = () =>
    act("register", async () => {
      const r = await api("/api/auth/register", {
        method: "POST", body: JSON.stringify({ email, password }),
      });
      window.localStorage.setItem("testpilot_token", r.token);
      setUser(r.user);
      await loadProjects();
    });

  const createSample = () =>
    act("sample", async () => {
      const p = await api("/api/projects/sample", { method: "POST" });
      await loadProjects();
      setSelectedId(p.id);
      await loadDetail(p.id);
    });

  const createProject = () =>
    act("create", async () => {
      const p = await api("/api/projects", { method: "POST", body: JSON.stringify(form) });
      await loadProjects();
      setSelectedId(p.id);
      setShowNewProject(false);
      await loadDetail(p.id);
    });

  const projectAction = (action: string) =>
    act(action, async () => {
      if (!selectedId) return;
      await api(`/api/projects/${selectedId}/${action}`, { method: "POST" });
      await loadDetail(selectedId);
    });

  const toggleCase = (c: any) =>
    act(`case-${c.id}`, async () => {
      await api(`/api/projects/${selectedId}/cases/${c.id}`, {
        method: "PATCH", body: JSON.stringify({ enabled: !c.enabled }),
      });
      if (selectedId) await loadDetail(selectedId);
    });

  const renameCase = (c: any) => {
    const name = window.prompt("Test case name", c.name);
    if (!name) return;
    act(`case-${c.id}`, async () => {
      await api(`/api/projects/${selectedId}/cases/${c.id}`, {
        method: "PATCH", body: JSON.stringify({ name }),
      });
      if (selectedId) await loadDetail(selectedId);
    });
  };

  const saveMonitor = (enabled: boolean) =>
    act("monitor", async () => {
      if (!selectedId) return;
      await api(`/api/projects/${selectedId}/monitor`, {
        method: "PUT",
        body: JSON.stringify({ enabled, interval_hours: monitorInterval }),
      });
      await loadDetail(selectedId);
    });

  const monitorRunNow = () =>
    act("monitor-run", async () => {
      if (!selectedId) return;
      await api(`/api/projects/${selectedId}/monitor/run-now`, { method: "POST" });
      await loadDetail(selectedId);
    });

  const ackAlert = (alertId: number) =>
    act(`alert-${alertId}`, async () => {
      await api(`/api/projects/${selectedId}/alerts/${alertId}/ack`, { method: "POST" });
      if (selectedId) await loadDetail(selectedId);
    });

  const inviteMember = () =>
    act("invite", async () => {
      if (!selectedId || !inviteEmail) return;
      await api(`/api/projects/${selectedId}/members`, {
        method: "POST",
        body: JSON.stringify({ email: inviteEmail, role: inviteRole }),
      });
      setInviteEmail("");
      await loadDetail(selectedId);
      await loadProjects();
    });

  const removeMember = (memberId: number) =>
    act(`member-${memberId}`, async () => {
      await api(`/api/projects/${selectedId}/members/${memberId}`, { method: "DELETE" });
      if (selectedId) await loadDetail(selectedId);
    });

  const postBug = (provider: string, bug: any) => {
    if (!window.confirm(`Post this bug to ${provider}? This creates a real external issue.`)) return;
    act(`post-${provider}-${bug.id}`, async () => {
      await api(`/api/projects/${selectedId}/bugs/${bug.id}/${provider}`, {
        method: "POST",
        body: JSON.stringify({ approved: true }),
      });
      if (selectedId) await loadDetail(selectedId);
    });
  };

  const slackSummary = () => {
    if (!window.confirm("Post the latest run summary to Slack?")) return;
    act("slack", async () => {
      await api(`/api/projects/${selectedId}/integrations/slack/summary`, {
        method: "POST",
        body: JSON.stringify({ approved: true }),
      });
      if (selectedId) await loadDetail(selectedId);
    });
  };

  const promoteBaseline = (pageId: number) =>
    act(`baseline-${pageId}`, async () => {
      await api(`/api/projects/${selectedId}/visual/baseline/${pageId}`, { method: "POST" });
      if (selectedId) await loadDetail(selectedId);
    });

  const loadVisual = async (diff: any) => {
    const [baseline, current] = await Promise.all([
      authedImageUrl(`/api/projects/${selectedId}/visual/image/${diff.id}/baseline`),
      authedImageUrl(`/api/projects/${selectedId}/visual/image/${diff.id}/current`),
    ]);
    setVisualImages((prev) => ({
      ...prev,
      [`${diff.id}-baseline`]: baseline,
      [`${diff.id}-current`]: current,
    }));
  };

  if (!user) {
    return (
      <main className="mx-auto flex min-h-screen max-w-6xl items-center px-5 py-10">
        <div className="grid w-full overflow-hidden rounded-[28px] border border-white/[0.08] bg-[#0b1625]/95 shadow-[0_30px_100px_rgba(2,8,23,0.45)] lg:grid-cols-[1.15fr_0.85fr]">
          <section className="hidden min-h-[560px] flex-col justify-between p-10 lg:flex">
            <div className="flex items-center gap-3">
              <div className="brand-mark">TP</div>
              <span className="text-lg font-bold">TestPilot AI</span>
            </div>
            <div className="max-w-xl">
              <p className="mb-4 text-xs font-bold uppercase tracking-[0.24em] text-indigo-300">Autonomous quality engineering</p>
              <h1 className="text-5xl font-bold leading-[1.08] tracking-tight text-white">
                Test your product.<br />Ship with confidence.
              </h1>
              <p className="mt-5 max-w-lg text-base leading-7 text-slate-400">
                Explore web apps and APIs, generate approval-ready test cases,
                and turn failures into clear, evidence-backed reports.
              </p>
              <div className="mt-8 grid grid-cols-3 gap-3">
                <div className="metric-card"><div className="text-2xl font-bold text-white">Explore</div><div className="mt-1 text-xs text-slate-500">Discover pages</div></div>
                <div className="metric-card"><div className="text-2xl font-bold text-white">Generate</div><div className="mt-1 text-xs text-slate-500">Create test cases</div></div>
                <div className="metric-card"><div className="text-2xl font-bold text-white">Verify</div><div className="mt-1 text-xs text-slate-500">Report failures</div></div>
              </div>
            </div>
            <p className="text-xs text-slate-600">Observe · Plan · Approve · Act · Verify · Report</p>
          </section>

          <section className="border-l border-white/[0.06] bg-[#101d2e] p-6 sm:p-10">
            <div className="mb-8 flex items-center gap-3 lg:hidden">
              <div className="brand-mark">TP</div>
              <span className="text-lg font-bold">TestPilot AI</span>
            </div>
            <div className="mb-8">
              <p className="text-xs font-bold uppercase tracking-[0.18em] text-indigo-300">Welcome back</p>
              <h2 className="mt-2 text-3xl font-bold">Sign in to your workspace</h2>
              <p className="mt-2 text-sm text-slate-400">Use the demo account or create a local account.</p>
            </div>
            <div className="space-y-4">
              <label className="block text-xs font-semibold text-slate-400">
                Email
                <input className="input mt-2" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@company.com" />
              </label>
              <label className="block text-xs font-semibold text-slate-400">
                Password
                <input className="input mt-2" type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Password" />
              </label>
              {error && <div className="rounded-xl border border-rose-500/20 bg-rose-950/50 px-4 py-3 text-sm text-rose-300">{error}</div>}
              <button className="btn mt-2 w-full" onClick={login} disabled={!!busy}>
                {busy === "login" ? "Signing in…" : "Sign in"}
              </button>
              <button className="btn-ghost w-full" onClick={register} disabled={!!busy}>
                Create account
              </button>
              <div className="rounded-xl border border-slate-700/70 bg-slate-950/35 px-4 py-3 text-xs text-slate-500">
                Demo: <span className="font-medium text-slate-300">demo@testpilot.test</span> · Password123
              </div>
            </div>
          </section>
        </div>

      </main>
    );
  }

  const role = detail?.project?.role || "owner";
  const canEdit = role === "editor" || role === "owner";
  const isOwner = role === "owner";
  const latestRun = detail?.runs?.[0];
  const enabledCount = detail?.test_cases?.filter((c: any) => c.enabled).length || 0;

  return (
    <main className="mx-auto max-w-[1500px] px-4 py-5 sm:px-6 lg:px-8">
      <header className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-white/[0.06] bg-[#0b1625]/80 px-4 py-3 backdrop-blur-xl">
        <div className="flex items-center gap-3">
          <div className="brand-mark h-9 w-9">TP</div>
          <div>
            <h1 className="text-lg font-bold tracking-tight">TestPilot AI</h1>
            <p className="text-xs text-slate-500">Quality engineering workspace</p>
          </div>
        </div>
        <div className="flex items-center gap-3">
          <button className="btn" onClick={() => setShowNewProject(true)}>
            <span className="text-lg leading-none">+</span> New project
          </button>
          <div className="hidden text-right sm:block">
            <p className="text-xs font-semibold text-slate-200">{user.email}</p>
            <p className="text-[11px] text-slate-500">Signed in</p>
          </div>
          <button
            className="btn-ghost"
            onClick={() => { window.localStorage.removeItem("testpilot_token"); setUser(null); }}
          >
            Sign out
          </button>
        </div>
      </header>

      {error && <p className="mt-4 rounded-lg bg-rose-950 px-4 py-2 text-sm text-rose-300">{error}</p>}

      <div className="mt-5 grid gap-5 lg:grid-cols-[300px_1fr] xl:grid-cols-[320px_1fr]">
        {/* Left column: projects + create */}
        <section className="space-y-6">
          <div className="card">
            <div className="flex items-center justify-between">
              <h2 className="section-title">Projects</h2>
              <span className="rounded-full bg-slate-800 px-2 py-0.5 text-xs text-slate-400">{projects.length}</span>
            </div>
            <button className="btn mt-4 w-full" onClick={createSample} disabled={!!busy}>
              Try bundled sample
            </button>
            <ul className="mt-3 space-y-2">
              {projects.map((p) => (
                <li key={p.id}>
                  <button
                    className={`project-button ${p.id === selectedId ? "project-button-active" : "project-button-inactive"}`}
                    onClick={() => { setSelectedId(p.id); loadDetail(p.id); }}
                  >
                    <span className="block font-semibold">{p.name}</span>
                    {p.role && p.role !== "owner" && (
                      <span className="badge absolute right-3 top-3 bg-sky-900/80 text-sky-300">{p.role}</span>
                    )}
                    <span className="mt-1 block truncate text-xs text-slate-500">{p.target_url || p.openapi_url || "OpenAPI project"}</span>
                  </button>
                </li>
              ))}
              {projects.length === 0 && (
                <li className="rounded-xl border border-dashed border-slate-700 px-3 py-4 text-center text-sm text-slate-500">
                  No projects yet
                </li>
              )}
            </ul>
          </div>

        </section>

        {/* Right column: detail */}
        <section className="space-y-6">
          {!detail && (
            <div className="card min-h-[560px] overflow-hidden p-0">
              <div className="relative border-b border-white/[0.06] px-7 py-8 sm:px-10">
                <div className="absolute right-8 top-8 h-28 w-28 rounded-full bg-indigo-500/[0.08] blur-2xl" />
                <p className="text-xs font-bold uppercase tracking-[0.18em] text-indigo-300">Workspace</p>
                <h2 className="mt-2 text-2xl font-bold sm:text-3xl">Start your next quality run</h2>
                <p className="mt-2 max-w-xl text-sm leading-6 text-slate-400">
                  Add a website or OpenAPI specification, then let TestPilot discover,
                  generate, and verify test cases in a controlled workflow.
                </p>
              </div>

              <div className="grid gap-4 p-6 sm:p-8 md:grid-cols-3">
                <button
                  className="group rounded-2xl border border-indigo-400/20 bg-indigo-500/[0.08] p-5 text-left transition hover:-translate-y-1 hover:border-indigo-400/40 hover:bg-indigo-500/[0.12]"
                  onClick={() => setShowNewProject(true)}
                >
                  <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-500 text-xl font-light shadow-lg shadow-indigo-950/40">+</div>
                  <h3 className="mt-5 font-bold">Create a project</h3>
                  <p className="mt-2 text-sm leading-6 text-slate-400">Configure a target URL or upload an OpenAPI document.</p>
                  <span className="mt-4 inline-block text-xs font-semibold text-indigo-300 group-hover:text-indigo-200">Set up project →</span>
                </button>

                <button
                  className="group rounded-2xl border border-white/[0.07] bg-slate-900/40 p-5 text-left transition hover:-translate-y-1 hover:border-sky-400/30 hover:bg-slate-900/70"
                  onClick={createSample}
                  disabled={!!busy}
                >
                  <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-sky-400/20 bg-sky-500/10 text-sky-300">▶</div>
                  <h3 className="mt-5 font-bold">Try the demo shop</h3>
                  <p className="mt-2 text-sm leading-6 text-slate-400">Explore a safe sample app with known QA issues.</p>
                  <span className="mt-4 inline-block text-xs font-semibold text-sky-300 group-hover:text-sky-200">Launch demo →</span>
                </button>

                <div className="rounded-2xl border border-white/[0.07] bg-slate-900/40 p-5">
                  <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-emerald-400/20 bg-emerald-500/10 text-emerald-300">✓</div>
                  <h3 className="mt-5 font-bold">Approve before running</h3>
                  <p className="mt-2 text-sm leading-6 text-slate-400">Review every generated test and keep human control in the loop.</p>
                  <span className="mt-4 inline-block text-xs font-semibold text-emerald-300">Approval required</span>
                </div>
              </div>

              <div className="mx-6 mb-6 grid grid-cols-3 divide-x divide-white/[0.06] rounded-2xl border border-white/[0.06] bg-[#09131f]/70 sm:mx-8">
                <div className="px-4 py-4 text-center"><p className="text-lg font-bold">1</p><p className="mt-1 text-xs text-slate-500">Explore</p></div>
                <div className="px-4 py-4 text-center"><p className="text-lg font-bold">2</p><p className="mt-1 text-xs text-slate-500">Generate</p></div>
                <div className="px-4 py-4 text-center"><p className="text-lg font-bold">3</p><p className="mt-1 text-xs text-slate-500">Verify</p></div>
              </div>
            </div>
          )}
          {detail && (
            <>
              <div className="card">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <h2 className="truncate text-xl font-bold">{detail.project.name}</h2>
                      <span className="badge bg-slate-800 text-slate-300">{role}</span>
                    </div>
                    <p className="mt-1 max-w-xl truncate text-xs text-slate-500">
                      {detail.project.target_url || detail.project.openapi_url || "OpenAPI project"}
                      {detail.project.auth_header_masked && ` · Auth ${detail.project.auth_header_masked}`}
                    </p>
                  </div>
                  <div className="flex w-full flex-wrap gap-2 lg:w-auto">
                    <button className="btn" onClick={() => projectAction("explore")} disabled={!!busy || !canEdit}>
                      <span className="rounded-md bg-white/15 px-1.5 py-0.5 text-[10px]">1</span> Explore
                    </button>
                    <button className="btn-ghost" onClick={() => projectAction("generate")} disabled={!!busy || !canEdit}>
                      <span className="rounded-md bg-slate-700 px-1.5 py-0.5 text-[10px]">2</span> Generate
                    </button>
                    <button className="btn-ghost" onClick={() => projectAction("run")} disabled={!!busy || !canEdit || enabledCount === 0}>
                      <span className="rounded-md bg-slate-700 px-1.5 py-0.5 text-[10px]">3</span> Run {enabledCount}
                    </button>
                  </div>
                </div>
                <div className="mt-5 grid grid-cols-2 gap-3 border-t border-white/[0.06] pt-4 md:grid-cols-4">
                  <div className="metric-card"><p className="text-2xl font-bold">{detail.pages.length}</p><p className="mt-1 text-xs text-slate-500">Pages explored</p></div>
                  <div className="metric-card"><p className="text-2xl font-bold">{detail.test_cases.length}</p><p className="mt-1 text-xs text-slate-500">Test cases</p></div>
                  <div className="metric-card"><p className="text-2xl font-bold text-emerald-300">{enabledCount}</p><p className="mt-1 text-xs text-slate-500">Approved</p></div>
                  <div className="metric-card"><p className="text-2xl font-bold text-rose-300">{detail.bugs.length}</p><p className="mt-1 text-xs text-slate-500">Bugs found</p></div>
                </div>
                {latestRun && (
                  <div className="mt-4">
                    <p className="text-sm">
                      Latest {latestRun.kind} run <Badge value={latestRun.status} />{" "}
                      <span className="text-slate-400">{JSON.stringify(latestRun.summary)}</span>
                    </p>
                    <pre className="mt-2 max-h-48 overflow-auto rounded-lg bg-slate-950 p-3 text-xs leading-5 text-emerald-300">
                      {latestRun.step_log.join("\n") || "Queued…"}
                    </pre>
                  </div>
                )}
                <div className="mt-4 flex flex-wrap gap-2">
                  <button className="btn-ghost" onClick={() => download(`/api/projects/${selectedId}/export/report.html`, "testpilot-report.html")}>
                    ⬇ HTML report (print → PDF)
                  </button>
                  <button className="btn-ghost" onClick={() => download(`/api/projects/${selectedId}/export/issues.md`, "github-issues.md")}>
                    ⬇ GitHub issue drafts
                  </button>
                  <button className="btn-ghost" onClick={() => download(`/api/projects/${selectedId}/export/playwright.py`, "test_testpilot_generated.py")}>
                    ⬇ Playwright code
                  </button>
                </div>
              </div>

              {detail.evals && (
                <div className="card">
                  <h3 className="font-bold">🎯 Seeded-bug eval</h3>
                  <p className="mt-1 text-sm text-slate-300">
                    Detected <b>{detail.evals.detected}/{detail.evals.seeded_total}</b> seeded bugs
                    ({Math.round(detail.evals.detection_rate * 100)}%) · false positives: {detail.evals.false_positives}
                    {detail.evals.missed_ids.length > 0 && ` · missed: ${detail.evals.missed_ids.join(", ")}`}
                  </p>
                  <div className="mt-2 h-3 overflow-hidden rounded-full bg-slate-800">
                    <div className="h-full bg-emerald-500" style={{ width: `${detail.evals.detection_rate * 100}%` }} />
                  </div>
                </div>
              )}


              <div className="card">
                <h3 className="font-bold">⏰ Scheduled regression monitoring</h3>
                <p className="mt-1 text-sm text-slate-300">
                  {detail.project.monitor.enabled
                    ? `Enabled — re-runs approved tests every ${detail.project.monitor.interval_hours}h. Next: ${detail.project.monitor.next_run_at || "soon"}`
                    : "Disabled. Enable to re-run approved tests on a schedule and get alerts on new failures."}
                </p>
                {detail.project.llm_eval.proposed > 0 && (
                  <p className="mt-1 text-xs text-slate-400">
                    LLM generation eval: {detail.project.llm_eval.valid}/{detail.project.llm_eval.proposed} proposals
                    passed step-schema validation ({Math.round((detail.project.llm_eval.validity_rate || 0) * 100)}%).
                  </p>
                )}
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <label className="text-xs text-slate-400">Every (hours)
                    <input type="number" min="0.01" step="0.5" className="input ml-2 w-24"
                      value={monitorInterval}
                      onChange={(e) => setMonitorInterval(Number(e.target.value))} />
                  </label>
                  <button className="btn" disabled={!!busy || !canEdit}
                    onClick={() => saveMonitor(!detail.project.monitor.enabled)}>
                    {detail.project.monitor.enabled ? "Disable monitoring" : "Enable monitoring"}
                  </button>
                  <button className="btn-ghost" disabled={!!busy || !canEdit || enabledCount === 0}
                    onClick={monitorRunNow}>
                    ▶ Regression run now
                  </button>
                  {detail.integrations?.slack?.configured && (
                    <button className="btn-ghost" disabled={!!busy || !canEdit} onClick={slackSummary}>
                      Post run summary to Slack
                    </button>
                  )}
                </div>
                {detail.alerts.length > 0 && (
                  <ul className="mt-4 space-y-2">
                    {detail.alerts.map((a: any) => (
                      <li key={a.id} className={`flex items-start justify-between gap-3 rounded-lg px-3 py-2 text-sm ${a.acknowledged ? "bg-slate-800/40 text-slate-500" : "bg-amber-950 text-amber-200"}`}>
                        <span><b>[{a.kind}]</b> {a.message}</span>
                        {!a.acknowledged && canEdit && (
                          <button className="btn-ghost px-2 py-1 text-xs" onClick={() => ackAlert(a.id)}>Ack</button>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="card">
                <h3 className="font-bold">👥 Team</h3>
                <p className="mt-1 text-xs text-slate-400">
                  Viewers can read everything; editors can explore/generate/run; only the owner manages members and deletes.
                </p>
                {detail.members.length > 0 ? (
                  <ul className="mt-3 space-y-2">
                    {detail.members.map((m: any) => (
                      <li key={m.id} className="flex items-center justify-between rounded-lg bg-slate-800/60 px-3 py-2 text-sm">
                        <span>{m.email} <span className="badge ml-2 bg-sky-900 text-sky-300">{m.role}</span>
                          <span className="ml-2 text-xs text-slate-500">{m.status}</span></span>
                        {isOwner && (
                          <button className="btn-ghost px-2 py-1 text-xs" onClick={() => removeMember(m.id)}>Remove</button>
                        )}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="mt-2 text-sm text-slate-500">No teammates yet — only you.</p>
                )}
                {isOwner && (
                  <div className="mt-3 flex flex-wrap gap-2">
                    <input className="input w-64" placeholder="Teammate email" value={inviteEmail}
                      onChange={(e) => setInviteEmail(e.target.value)} />
                    <select className="input w-32" value={inviteRole}
                      onChange={(e) => setInviteRole(e.target.value)}>
                      <option value="viewer">viewer</option>
                      <option value="editor">editor</option>
                    </select>
                    <button className="btn" disabled={!!busy || !inviteEmail} onClick={inviteMember}>
                      Invite
                    </button>
                  </div>
                )}
              </div>

              {(detail.visual.baselines.length > 0 || detail.visual.diffs.length > 0) && (
                <div className="card">
                  <h3 className="font-bold">🖼 Visual regression</h3>
                  <p className="mt-1 text-xs text-slate-400">
                    {detail.visual.baselines.length} baseline(s) stored. Later explorations are pixel-diffed against them.
                  </p>
                  <ul className="mt-3 space-y-3">
                    {detail.visual.diffs.slice(0, 10).map((d: any) => (
                      <li key={d.id} className="rounded-lg bg-slate-800/60 px-3 py-2 text-sm">
                        <span className={d.changed ? "text-rose-300" : "text-emerald-300"}>
                          {d.changed ? "CHANGED" : "unchanged"}
                        </span>{" "}
                        {d.url} — {(d.diff_ratio * 100).toFixed(2)}% pixels differ
                        <button className="btn-ghost ml-3 px-2 py-1 text-xs" onClick={() => loadVisual(d)}>
                          Before / after
                        </button>
                        {visualImages[`${d.id}-baseline`] && (
                          <div className="mt-2 grid gap-2 md:grid-cols-2">
                            <figure>
                              <img src={visualImages[`${d.id}-baseline`]} alt="Baseline" className="max-w-full rounded border border-slate-700" />
                              <figcaption className="text-xs text-slate-500">Baseline</figcaption>
                            </figure>
                            <figure>
                              <img src={visualImages[`${d.id}-current`]} alt="Current" className="max-w-full rounded border border-slate-700" />
                              <figcaption className="text-xs text-slate-500">Current</figcaption>
                            </figure>
                          </div>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {detail.trends.length > 0 && (
                <div className="card">
                  <h3 className="font-bold">Run trends</h3>
                  <div className="mt-3 flex items-end gap-2">
                    {detail.trends.map((t: any) => (
                      <div key={t.run_id} className="text-center text-xs text-slate-400">
                        <div className="mx-auto flex w-10 flex-col-reverse overflow-hidden rounded bg-slate-800" style={{ height: 80 }}>
                          <div className="bg-emerald-500" style={{ height: `${((t.passed || 0) / Math.max(t.total || 1, 1)) * 80}px` }} />
                          <div className="bg-rose-500" style={{ height: `${((t.failed || 0) / Math.max(t.total || 1, 1)) * 80}px` }} />
                        </div>
                        #{t.run_id}
                        <div>{t.passed}✓ {t.failed}✗</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {detail.pages.length > 0 && (
                <div className="card overflow-x-auto">
                  <h3 className="font-bold">Explored pages ({detail.pages.length})</h3>
                  <table className="mt-3 w-full text-left text-sm">
                    <thead><tr className="text-slate-400"><th className="py-1">URL</th><th>Status</th><th>Links</th><th>Forms</th><th>Console errors</th><th></th></tr></thead>
                    <tbody>
                      {detail.pages.map((p: any) => (
                        <tr key={p.id} className="border-t border-slate-800">
                          <td className="max-w-xs truncate py-1">{p.url}</td>
                          <td className={p.status_code >= 400 ? "text-rose-400" : "text-emerald-400"}>{p.status_code}</td>
                          <td>{p.links.length}</td><td>{p.forms.length}</td>
                          <td className="text-rose-300">{p.console_errors.length}</td>
                          <td>
                            {p.screenshot && canEdit && (
                              <button className="btn-ghost px-2 py-1 text-xs" disabled={!!busy}
                                onClick={() => promoteBaseline(p.id)}>Set visual baseline</button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {detail.test_cases.length > 0 && (
                <div className="card">
                  <h3 className="font-bold">Test cases — approve before running ({enabledCount}/{detail.test_cases.length} enabled)</h3>
                  <ul className="mt-3 space-y-2">
                    {detail.test_cases.map((c: any) => (
                      <li key={c.id} className="flex items-start gap-3 rounded-lg bg-slate-800/60 px-3 py-2">
                        <input type="checkbox" checked={c.enabled} disabled={!canEdit} onChange={() => toggleCase(c)} className="mt-1" />
                        <div className="min-w-0 flex-1">
                          <p className="text-sm font-medium">
                            <span className="badge mr-2 bg-indigo-900 text-indigo-300">{c.kind.toUpperCase()}</span>
                            {c.name}
                            {c.source === "llm" && <span className="badge ml-2 bg-purple-900 text-purple-300">LLM</span>}
                          </p>
                          <p className="text-xs text-slate-400">{c.rationale}</p>
                        </div>
                        <button className="btn-ghost px-2 py-1 text-xs" onClick={() => renameCase(c)}>Edit</button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {detail.results.length > 0 && (
                <div className="card overflow-x-auto">
                  <h3 className="font-bold">Latest results</h3>
                  <table className="mt-3 w-full text-left text-sm">
                    <thead><tr className="text-slate-400"><th className="py-1">Test</th><th>Status</th><th>Time</th><th>Detail</th><th></th></tr></thead>
                    <tbody>
                      {detail.results.map((r: any) => (
                        <tr key={r.id} className="border-t border-slate-800 align-top">
                          <td className="py-1 pr-2">{r.name}</td>
                          <td><Badge value={r.status} /></td>
                          <td>{r.duration_ms}ms</td>
                          <td className="max-w-md text-xs text-slate-400">{r.detail}</td>
                          <td>
                            {r.screenshot && (
                              <button className="btn-ghost px-2 py-1 text-xs"
                                onClick={async () => setShot(await screenshotUrl(r.screenshot))}>
                                Screenshot
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {shot && <img src={shot} alt="Failure screenshot" className="mt-4 max-w-full rounded-lg border border-slate-700" />}
                </div>
              )}

              {detail.bugs.length > 0 && (
                <div className="card">
                  <h3 className="font-bold">🐞 Bugs ({detail.bugs.length})</h3>
                  <ul className="mt-3 space-y-3">
                    {detail.bugs.map((b: any) => (
                      <li key={b.id} className="rounded-lg bg-slate-800/60 px-3 py-2">
                        <p className="text-sm font-semibold"><Badge value={b.severity} /> {b.title}</p>
                        <p className="mt-1 whitespace-pre-line text-xs text-slate-400">{b.repro_steps}</p>
                        <p className="mt-1 text-xs"><span className="text-emerald-400">Expected:</span> {b.expected}</p>
                        <p className="text-xs"><span className="text-rose-400">Actual:</span> {b.actual}</p>
                        <div className="mt-2 flex flex-wrap gap-2">
                          {b.external_url ? (
                            <a className="text-xs text-sky-400 underline" href={b.external_url} target="_blank" rel="noreferrer">
                              {b.external_provider} issue {b.external_id} ↗
                            </a>
                          ) : (
                            <>
                              {detail.integrations?.github?.configured && canEdit && (
                                <button className="btn-ghost px-2 py-1 text-xs" disabled={!!busy}
                                  onClick={() => postBug("github", b)}>Create GitHub issue</button>
                              )}
                              {detail.integrations?.jira?.configured && canEdit && (
                                <button className="btn-ghost px-2 py-1 text-xs" disabled={!!busy}
                                  onClick={() => postBug("jira", b)}>Create Jira issue</button>
                              )}
                            </>
                          )}
                        </div>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {detail.audit_logs.length > 0 && (
                <div className="card">
                  <h3 className="font-bold">Agent audit log</h3>
                  <pre className="mt-2 max-h-56 overflow-auto rounded-lg bg-slate-950 p-3 text-xs leading-5 text-slate-300">
                    {detail.audit_logs.map((a: any) => `${a.tool}: ${a.detail}`).join("\n")}
                  </pre>
                </div>
              )}
            </>
          )}
        </section>
      </div>

      {showNewProject && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm" role="dialog" aria-modal="true">
          <div className="max-h-[92vh] w-full max-w-2xl overflow-y-auto rounded-3xl border border-white/[0.08] bg-[#0d1929] shadow-[0_30px_100px_rgba(2,8,23,0.65)]">
            <div className="sticky top-0 z-10 flex items-start justify-between border-b border-white/[0.06] bg-[#0d1929]/95 px-6 py-5 backdrop-blur">
              <div>
                <p className="text-xs font-bold uppercase tracking-[0.16em] text-indigo-300">New project</p>
                <h2 className="mt-1 text-xl font-bold">Configure your test target</h2>
              </div>
              <button className="btn-ghost h-9 w-9 px-0" onClick={() => setShowNewProject(false)} aria-label="Close">×</button>
            </div>
            <div className="grid gap-5 p-6 sm:grid-cols-2">
              <label className="block text-xs font-semibold text-slate-400 sm:col-span-2">
                Project name
                <input className="input mt-2" placeholder="e.g. Production checkout" value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })} />
              </label>
              <label className="block text-xs font-semibold text-slate-400 sm:col-span-2">
                Target URL
                <input className="input mt-2" placeholder="https://your-app.example" value={form.target_url}
                  onChange={(e) => setForm({ ...form, target_url: e.target.value })} />
              </label>
              <label className="block text-xs font-semibold text-slate-400 sm:col-span-2">
                OpenAPI URL <span className="font-normal text-slate-500">(optional)</span>
                <input className="input mt-2" placeholder="https://your-app.example/openapi.json" value={form.openapi_url}
                  onChange={(e) => setForm({ ...form, openapi_url: e.target.value })} />
              </label>
              <label className="block text-xs font-semibold text-slate-400 sm:col-span-2">
                Or upload an OpenAPI JSON/YAML file
                <input type="file" accept=".json,.yaml,.yml" className="input mt-2 cursor-pointer file:mr-3 file:border-0 file:bg-transparent file:text-sm file:font-semibold file:text-indigo-300"
                  onChange={async (e) => {
                    const f = e.target.files?.[0];
                    if (f) setForm({ ...form, openapi_text: await f.text() });
                  }} />
              </label>
              <label className="text-xs font-semibold text-slate-400">Max pages
                <input type="number" className="input mt-2" value={form.max_pages}
                  onChange={(e) => setForm({ ...form, max_pages: Number(e.target.value) })} />
              </label>
              <label className="text-xs font-semibold text-slate-400">Max tests
                <input type="number" className="input mt-2" value={form.max_tests}
                  onChange={(e) => setForm({ ...form, max_tests: Number(e.target.value) })} />
              </label>
              <label className="block text-xs font-semibold text-slate-400">
                Auth header name
                <input className="input mt-2" placeholder="Authorization" value={form.auth_header_name}
                  onChange={(e) => setForm({ ...form, auth_header_name: e.target.value })} />
              </label>
              <label className="block text-xs font-semibold text-slate-400">
                Auth header value
                <input className="input mt-2" type="password" placeholder="Stored securely and masked" value={form.auth_header_value}
                  onChange={(e) => setForm({ ...form, auth_header_value: e.target.value })} />
              </label>
              <label className="flex items-start gap-3 rounded-xl border border-amber-400/15 bg-amber-500/[0.06] px-4 py-3 text-xs leading-5 text-slate-300 sm:col-span-2">
                <input type="checkbox" checked={form.permission_confirmed} className="mt-1 accent-indigo-500"
                  onChange={(e) => setForm({ ...form, permission_confirmed: e.target.checked })} />
                I own this target or have permission to test it.
              </label>
            </div>
            <div className="sticky bottom-0 flex justify-end gap-3 border-t border-white/[0.06] bg-[#0d1929]/95 px-6 py-4 backdrop-blur">
              <button className="btn-ghost" onClick={() => setShowNewProject(false)}>Cancel</button>
              <button className="btn min-w-36" onClick={createProject} disabled={!!busy}>
                {busy === "create" ? "Creating…" : "Create project"}
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  );
}
