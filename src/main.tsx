import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

type Status = "queued" | "scheduled" | "running" | "succeeded" | "failed";

type Job = {
  id: string;
  status: Status;
  gpu_type: string;
  gpus: number;
  priority: number;
  attempts: number;
  created_at: number;
  error?: string | null;
};

type Metrics = {
  jobs: { by_status: Record<Status, number> };
  gpus: {
    utilization: Record<string, { capacity: number; available: number; allocated: number }>;
  };
};

type Health = { status: string; database: string };

const API_BASE = (import.meta.env.VITE_API_URL ?? "http://localhost:8000").replace(/\/$/, "");
const POLL_INTERVAL = 5000;

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null;
    throw new Error(body?.detail ?? `Request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}

function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [form, setForm] = useState({ gpuType: "any", gpus: "1", priority: "0", duration: "30" });

  const refresh = useCallback(async (background = false) => {
    if (background) setRefreshing(true);
    else setLoading(true);
    try {
      const [nextHealth, nextMetrics, nextJobs] = await Promise.all([
        fetchJson<Health>("/health"),
        fetchJson<Metrics>("/metrics"),
        fetchJson<Job[]>("/jobs"),
      ]);
      setHealth(nextHealth);
      setMetrics(nextMetrics);
      setJobs(nextJobs);
      setError(null);
      setLastUpdated(new Date());
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Unable to reach GridForge");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(true), POLL_INTERVAL);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const totals = useMemo(() => {
    const inventory = metrics?.gpus.utilization ?? {};
    return Object.values(inventory).reduce(
      (result, gpu) => ({
        capacity: result.capacity + gpu.capacity,
        allocated: result.allocated + gpu.allocated,
        available: result.available + gpu.available,
      }),
      { capacity: 0, allocated: 0, available: 0 },
    );
  }, [metrics]);

  async function submitJob(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setFormError(null);
    try {
      await fetchJson<Job>("/jobs", {
        method: "POST",
        body: JSON.stringify({
          gpu_type: form.gpuType,
          gpus: Number(form.gpus),
          priority: Number(form.priority),
          sim: { duration_seconds: Number(form.duration) },
        }),
      });
      setForm({ ...form, priority: "0" });
      await refresh(true);
    } catch (requestError) {
      setFormError(requestError instanceof Error ? requestError.message : "Unable to submit job");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-lockup">
          <div className="brand-mark"><span /></div>
          <div>
            <div className="brand-name">GRIDFORGE</div>
            <div className="brand-subtitle">GPU OPERATIONS CONTROL</div>
          </div>
        </div>
        <div className="topbar-actions">
          <span className={`connection-pill ${health ? "online" : "offline"}`}>
            <span className="status-dot" /> {health ? "SYSTEM ONLINE" : "CONNECTING"}
          </span>
          <button className="icon-button" onClick={() => void refresh(true)} aria-label="Refresh dashboard" disabled={refreshing}>
            <span className={refreshing ? "spin" : ""}>↻</span>
          </button>
        </div>
      </header>

      <main className="content">
        <section className="page-heading">
          <div>
            <p className="eyebrow">OPERATIONS / OVERVIEW</p>
            <h1>Infrastructure overview</h1>
            <p className="heading-copy">Monitor GPU capacity and keep your workload queue moving.</p>
          </div>
          <div className="refresh-note">{lastUpdated ? `Updated ${lastUpdated.toLocaleTimeString()}` : "Awaiting telemetry"}<br /><span>Polling every 5 seconds</span></div>
        </section>

        {error && <div className="alert error-alert"><strong>Telemetry unavailable</strong><span>{error}</span><button onClick={() => void refresh()}>Retry</button></div>}

        {loading && !metrics ? <div className="loading-panel"><span className="loader" /> Loading infrastructure telemetry…</div> : (
          <>
            <section className="stat-grid">
              <StatCard label="System health" value={health?.status === "ok" ? "Operational" : "Degraded"} detail="API and database" tone={health?.status === "ok" ? "green" : "amber"} icon="⌁" />
              <StatCard label="GPU capacity" value={`${totals.capacity} GPUs`} detail={`${Object.keys(metrics?.gpus.utilization ?? {}).length} accelerator pools`} icon="▦" />
              <StatCard label="Allocated" value={`${totals.allocated} GPUs`} detail={`${totals.capacity ? Math.round((totals.allocated / totals.capacity) * 100) : 0}% of total capacity`} tone="blue" icon="◈" />
              <StatCard label="Available" value={`${totals.available} GPUs`} detail="Ready to schedule" tone="violet" icon="⊙" />
            </section>

            <section className="dashboard-grid">
              <div className="panel gpu-panel">
                <PanelHeading title="GPU capacity" subtitle="Live allocation by accelerator type" />
                <div className="gpu-list">
                  {Object.entries(metrics?.gpus.utilization ?? {}).map(([type, gpu]) => (
                    <div className="gpu-row" key={type}>
                      <div className="gpu-row-top"><div><span className="gpu-icon">▰</span><strong>{type.toUpperCase()}</strong></div><span>{gpu.allocated} / {gpu.capacity} allocated</span></div>
                      <div className="capacity-track"><div className="capacity-fill" style={{ width: `${gpu.capacity ? (gpu.allocated / gpu.capacity) * 100 : 0}%` }} /></div>
                      <div className="gpu-row-bottom"><span>{Math.round((gpu.capacity ? gpu.allocated / gpu.capacity : 0) * 100)}% utilization</span><span className="available-text">{gpu.available} available</span></div>
                    </div>
                  ))}
                  {!Object.keys(metrics?.gpus.utilization ?? {}).length && <EmptyState text="No GPU inventory reported" />}
                </div>
              </div>

              <div className="panel submit-panel">
                <PanelHeading title="Submit workload" subtitle="Reserve resources for a new job" />
                <form onSubmit={submitJob} className="job-form">
                  <label>GPU type<select value={form.gpuType} onChange={(event) => setForm({ ...form, gpuType: event.target.value })}><option value="any">Any available</option>{Object.keys(metrics?.gpus.utilization ?? {}).map((type) => <option value={type} key={type}>{type.toUpperCase()}</option>)}</select></label>
                  <div className="form-row"><label>GPUs<input type="number" min="1" max="8" value={form.gpus} onChange={(event) => setForm({ ...form, gpus: event.target.value })} /></label><label>Priority<input type="number" min="-100" max="100" value={form.priority} onChange={(event) => setForm({ ...form, priority: event.target.value })} /></label></div>
                  <label>Simulation duration <span className="label-hint">seconds</span><input type="number" min="0" max="3600" value={form.duration} onChange={(event) => setForm({ ...form, duration: event.target.value })} /></label>
                  {formError && <div className="form-error">{formError}</div>}
                  <button className="submit-button" type="submit" disabled={submitting}>{submitting ? "Submitting…" : "Submit job"}<span>↗</span></button>
                </form>
              </div>
            </section>

            <section className="panel jobs-panel">
              <PanelHeading title="Job queue" subtitle={`${jobs.length} most recent workloads`} action={<span className="live-label"><span className="status-dot" /> LIVE</span>} />
              {jobs.length ? <div className="table-wrap"><table><thead><tr><th>Job ID</th><th>Status</th><th>Priority</th><th>GPU requirements</th><th>Attempts</th><th>Submitted</th></tr></thead><tbody>{jobs.map((job) => <tr key={job.id}><td><span className="job-id">{job.id}</span></td><td><StatusBadge status={job.status} /></td><td><span className={`priority ${job.priority > 0 ? "high" : ""}`}>{job.priority > 0 ? `P${job.priority}` : "Normal"}</span></td><td><span className="gpu-requirement"><span>▰</span>{job.gpus} × {job.gpu_type.toUpperCase()}</span></td><td>{job.attempts} / 3</td><td className="muted-cell">{new Date(job.created_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</td></tr>)}</tbody></table></div> : <EmptyState text="No jobs have been submitted yet" />}
            </section>
          </>
        )}
      </main>
      <footer className="footer"><span>GRIDFORGE CONTROL PLANE</span><span>API {API_BASE}</span></footer>
    </div>
  );
}

function StatCard({ label, value, detail, tone = "cyan", icon }: { label: string; value: string; detail: string; tone?: string; icon: string }) {
  return <div className="stat-card"><div className={`stat-icon ${tone}`}>{icon}</div><div className="stat-label">{label}</div><div className="stat-value">{value}</div><div className="stat-detail">{detail}</div></div>;
}

function PanelHeading({ title, subtitle, action }: { title: string; subtitle: string; action?: React.ReactNode }) {
  return <div className="panel-heading"><div><h2>{title}</h2><p>{subtitle}</p></div>{action}</div>;
}

function StatusBadge({ status }: { status: Status }) {
  return <span className={`status-badge ${status}`}><span className="status-dot" />{status}</span>;
}

function EmptyState({ text }: { text: string }) {
  return <div className="empty-state">{text}</div>;
}

createRoot(document.getElementById("root")!).render(<App />);
