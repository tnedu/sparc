import { Activity, CheckCircle2, CircleAlert, Clock3, Database, Download, RefreshCw, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "../components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "../components/ui/card";
import { api, clearRecentApiFailures, getRecentApiFailures, type ApiFailureRecord } from "../lib/api";
import type { SystemDiagnostics } from "../types/api";

export function DiagnosticsPage() {
  const [diagnostics, setDiagnostics] = useState<SystemDiagnostics | null>(null);
  const [browserFailures, setBrowserFailures] = useState<ApiFailureRecord[]>(getRecentApiFailures);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function refresh() {
    setLoading(true);
    setError(null);
    try {
      setDiagnostics(await api.diagnostics());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load diagnostics");
    } finally {
      setBrowserFailures(getRecentApiFailures());
      setLoading(false);
    }
  }

  useEffect(() => {
    void refresh();
  }, []);

  function downloadReport() {
    const report = {
      generated_at: new Date().toISOString(),
      sparc: diagnostics,
      browser_api_failures: browserFailures,
      note: "Browser failures are stored locally in this browser. No credentials, request bodies, or query-string values are included.",
    };
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = `sparc-diagnostics-${new Date().toISOString().replace(/[:.]/g, "-")}.json`;
    link.click();
    URL.revokeObjectURL(objectUrl);
  }

  function clearFailures() {
    clearRecentApiFailures();
    setBrowserFailures([]);
  }

  const checks = diagnostics
    ? [
        {
          title: "SPARC app",
          status: diagnostics.app.status,
          detail: `${diagnostics.app.environment} · ${diagnostics.app.version || "version unknown"}`,
          icon: Activity,
        },
        {
          title: "Database",
          status: diagnostics.database.status,
          detail: diagnostics.database.status === "ok" ? `Responded in ${diagnostics.database.latency_ms} ms` : "Connection check failed",
          icon: Database,
        },
        {
          title: "Jira integration",
          status: diagnostics.jira.configuration_status,
          detail: diagnostics.jira.configuration_status === "configured"
            ? `Scheduler ${diagnostics.jira.scheduler_status} · daily at ${diagnostics.jira.automatic_sync_time} ${diagnostics.jira.automatic_sync_timezone}`
            : `Missing ${diagnostics.jira.missing_settings.join(", ")}`,
          icon: Clock3,
        },
      ]
    : [];

  return (
    <div className="space-y-5">
      <section className="flex flex-col justify-between gap-4 border-b pb-5 sm:flex-row sm:items-end">
        <div>
          <h2 className="text-xl font-semibold">System Diagnostics</h2>
          <p className="mt-1 text-sm text-muted-foreground">Read-only checks for SPARC, the database, Jira setup, and recent syncs.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={refresh} disabled={loading}>
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
            {loading ? "Checking" : "Refresh checks"}
          </Button>
          <Button onClick={downloadReport} disabled={!diagnostics}>
            <Download className="h-4 w-4" />
            Download report
          </Button>
        </div>
      </section>

      <p className="text-sm text-muted-foreground">
        Reports include no passwords, tokens, request bodies, or query-string values. Browser errors stay in this browser until cleared.
        {diagnostics ? ` Last checked ${formatTimestamp(diagnostics.checked_at)}.` : ""}
      </p>

      {error ? <div className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</div> : null}

      <div className="grid gap-4 lg:grid-cols-3">
        {checks.map((check) => {
          const Icon = check.icon;
          const ok = check.status === "ok" || check.status === "configured";
          return (
            <Card key={check.title}>
              <CardHeader>
                <CardTitle className="flex items-center justify-between">
                  <span className="flex items-center gap-2"><Icon className="h-4 w-4" />{check.title}</span>
                  {ok ? <CheckCircle2 className="h-5 w-5 text-emerald-600" /> : <CircleAlert className="h-5 w-5 text-amber-600" />}
                </CardTitle>
              </CardHeader>
              <CardContent>
                <div className="text-sm font-medium capitalize">{check.status}</div>
                <div className="mt-1 break-words text-sm text-muted-foreground">{check.detail}</div>
              </CardContent>
            </Card>
          );
        })}
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Recent Jira Actuals Syncs</CardTitle>
          <p className="text-sm text-muted-foreground">The most recent five runs, including whether a timed-out browser request later completed.</p>
        </CardHeader>
        <CardContent>
          {!diagnostics ? (
            <p className="text-sm text-muted-foreground">Refresh checks to load recent syncs.</p>
          ) : diagnostics.jira.recent_syncs.length === 0 ? (
            <p className="text-sm text-muted-foreground">No Jira Actuals syncs are recorded.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[620px] text-left text-sm">
                <thead className="border-b text-xs uppercase text-muted-foreground">
                  <tr><th className="py-2 pr-4">Status</th><th className="py-2 pr-4">Started</th><th className="py-2 pr-4">Completed</th><th className="py-2 pr-4">Duration</th><th className="py-2 pr-4">Imported</th><th className="py-2">Skipped</th></tr>
                </thead>
                <tbody>
                  {diagnostics.jira.recent_syncs.map((sync, index) => (
                    <tr className="border-b last:border-0" key={`${sync.started_at}-${index}`}>
                      <td className="py-3 pr-4 font-medium capitalize">{sync.status}</td>
                      <td className="py-3 pr-4">{formatTimestamp(sync.started_at)}</td>
                      <td className="py-3 pr-4">{sync.completed_at ? formatTimestamp(sync.completed_at) : "Still running or did not finish"}</td>
                      <td className="py-3 pr-4">{sync.duration_seconds === null ? "—" : `${sync.duration_seconds}s`}</td>
                      <td className="py-3 pr-4">{sync.imported_count}</td>
                      <td className="py-3">{sync.skipped_count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex-row items-center justify-between">
          <div>
            <CardTitle>Recent API Failures in This Browser</CardTitle>
            <p className="mt-1 text-sm text-muted-foreground">Last 20 HTTP 5xx or connection failures; routes only, without query values.</p>
          </div>
          <Button variant="outline" size="sm" onClick={clearFailures} disabled={browserFailures.length === 0}>
            <Trash2 className="h-4 w-4" />Clear
          </Button>
        </CardHeader>
        <CardContent>
          {browserFailures.length === 0 ? (
            <p className="text-sm text-muted-foreground">No recent API failures recorded in this browser.</p>
          ) : (
            <ul className="space-y-2">
              {browserFailures.map((failure, index) => (
                <li className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-md border px-3 py-2 text-sm" key={`${failure.occurred_at}-${index}`}>
                  <span className="font-mono">{failure.status ? `HTTP ${failure.status}` : "Network failure"} · {failure.path}</span>
                  <span className="text-muted-foreground">{formatTimestamp(failure.occurred_at)}{failure.reference ? ` · Ref ${failure.reference}` : ""}</span>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function formatTimestamp(value: string) {
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}
