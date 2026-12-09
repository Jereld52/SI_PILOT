import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  ArrowUpCircle,
  ExternalLink,
  Play,
  Power,
  RefreshCw,
  RotateCcw,
  ServerCog,
  Square,
  Terminal,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { PageHeader } from "@/components/ui/page-header";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/features/auth/AuthProvider";
import { ApiError, apiFetch } from "@/lib/api";
import { cn, formatDate, formatDateTime, formatNumber } from "@/lib/utils";
import type {
  ControlPanelActionResult,
  ControlPanelApp,
  ControlPanelLog,
  ControlPanelStatus,
  ControlPanelUpdateItem,
  ControlPanelUpdates,
} from "@/types/api";

const statusLabels: Record<string, string> = {
  running: "En marche",
  starting: "Démarrage",
  stopped: "Arrêtée",
  error: "Erreur",
};

const statusTones: Record<string, "success" | "warning" | "danger" | "neutral"> = {
  running: "success",
  starting: "warning",
  stopped: "neutral",
  error: "danger",
};

type Pending =
  | { kind: "action"; app: ControlPanelApp; action: "stop" | "restart" }
  | { kind: "update"; file: ControlPanelUpdateItem; appId: string };

function formatBytes(value: number): string {
  if (!value) return "—";
  const units = ["o", "Ko", "Mo", "Go"];
  let size = value;
  let index = 0;
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024;
    index += 1;
  }
  return `${size.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
}

export function ControlPanelPage() {
  const { hasPermission } = useAuth();
  const canManage = hasPermission("infrastructure.update");
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [targets, setTargets] = useState<Record<string, string>>({});
  const [lastResult, setLastResult] = useState<{
    message: string;
    output?: string | null;
  } | null>(null);

  const statusQuery = useQuery({
    queryKey: ["control-panel", "status"],
    queryFn: () => apiFetch<ControlPanelStatus>("/control-panel/status"),
    refetchInterval: 15_000,
    retry: false,
  });
  const updatesQuery = useQuery({
    queryKey: ["control-panel", "updates"],
    queryFn: () => apiFetch<ControlPanelUpdates>("/control-panel/updates"),
    refetchInterval: 60_000,
    retry: false,
    enabled: statusQuery.isSuccess,
  });
  const logQuery = useQuery({
    queryKey: ["control-panel", "log"],
    queryFn: () => apiFetch<ControlPanelLog>("/control-panel/log"),
    refetchInterval: 30_000,
    retry: false,
    enabled: statusQuery.isSuccess,
  });

  const status = statusQuery.data;
  const apps = useMemo(() => status?.apps ?? [], [status]);
  const updates = useMemo(() => updatesQuery.data?.items ?? [], [updatesQuery.data]);
  const running = apps.filter((app) => app.status === "running").length;

  const defaultTarget = (item: ControlPanelUpdateItem) =>
    apps.find((app) => app.update_kind && app.update_kind === item.kind)?.id ??
    apps[0]?.id ??
    "";

  useEffect(() => {
    setTargets((current) => {
      const next = { ...current };
      updates.forEach((item) => {
        if (!next[item.name]) next[item.name] = defaultTarget(item);
      });
      return next;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [updates, apps]);

  const refreshAll = () => {
    void statusQuery.refetch();
    void updatesQuery.refetch();
    void logQuery.refetch();
  };

  const executeAction = async (app: ControlPanelApp, action: "start" | "stop" | "restart") => {
    setBusy(true);
    try {
      const result = await apiFetch<ControlPanelActionResult>(
        `/control-panel/apps/${encodeURIComponent(app.id)}/${action}`,
        { method: "POST", body: JSON.stringify({}) },
      );
      toast.success(result.message);
      setLastResult({ message: result.message });
      setPending(null);
      void statusQuery.refetch();
      void logQuery.refetch();
    } catch (error) {
      toast.error(
        error instanceof ApiError ? error.message : "Action impossible sur l'application.",
      );
    } finally {
      setBusy(false);
    }
  };

  const executeUpdate = async (file: ControlPanelUpdateItem, appId: string) => {
    const target = apps.find((app) => app.id === appId);
    if (!target) {
      toast.error("Choisissez l'application cible.");
      return;
    }
    setBusy(true);
    try {
      const result = await apiFetch<ControlPanelActionResult>(
        "/control-panel/updates/apply",
        {
          method: "POST",
          body: JSON.stringify({ file: file.name, app: appId }),
        },
      );
      toast.success(result.message);
      setLastResult({ message: result.message, output: result.output });
      setPending(null);
      void statusQuery.refetch();
      void updatesQuery.refetch();
      void logQuery.refetch();
    } catch (error) {
      toast.error(
        error instanceof ApiError ? error.message : "Mise à jour impossible.",
      );
    } finally {
      setBusy(false);
    }
  };

  const confirmPending = () => {
    if (!pending) return;
    if (pending.kind === "action") {
      void executeAction(pending.app, pending.action);
    } else {
      void executeUpdate(pending.file, pending.appId);
    }
  };

  const errorMessage =
    statusQuery.error instanceof ApiError
      ? statusQuery.error.message
      : "Impossible de joindre le panneau de contrôle.";

  return (
    <div className="space-y-4">
      <PageHeader
        eyebrow="Infrastructure"
        title="Contrôle des applications"
        description="Démarrez, arrêtez, redémarrez et mettez à jour les applications du serveur, sans quitter SI PILOT."
        actions={
          <>
            {status?.url ? (
              <a
                href={status.url}
                target="_blank"
                rel="noreferrer"
                className={cn(
                  "inline-flex h-8 items-center gap-2 rounded-lg border border-border bg-surface-2/70 px-3 text-xs font-medium text-foreground transition-colors hover:border-primary/35 hover:bg-surface-3",
                )}
              >
                <ExternalLink className="h-3.5 w-3.5" />
                Ouvrir le panneau
              </a>
            ) : null}
            <Button
              variant="secondary"
              size="sm"
              loading={statusQuery.isFetching}
              onClick={refreshAll}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Actualiser
            </Button>
          </>
        }
      />

      {statusQuery.isError ? (
        <Card>
          {statusQuery.error instanceof ApiError && statusQuery.error.status === 422 ? (
            <EmptyState
              icon={ServerCog}
              title="Panneau de contrôle non disponible"
              description={errorMessage}
            />
          ) : (
            <ErrorState message={errorMessage} onRetry={() => void statusQuery.refetch()} />
          )}
          {hasPermission("admin.settings.manage") ? (
            <div className="flex justify-center pb-4">
              <Link
                to="/admin/sources?tab=panel"
                className="text-[11px] font-medium text-accent underline-offset-4 hover:underline"
              >
                Configurer le panneau dans l'administration
              </Link>
            </div>
          ) : null}
        </Card>
      ) : statusQuery.isLoading || !status ? (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 3 }).map((_, index) => (
            <Skeleton key={index} className="h-56 rounded-xl" />
          ))}
        </div>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {[
              { label: "Applications", value: apps.length, icon: ServerCog, text: false },
              { label: "En marche", value: running, icon: Power, text: false },
              { label: "Mises à jour", value: updates.length, icon: ArrowUpCircle, text: false },
              {
                label: "Dernière lecture",
                value: formatDateTime(status.generated_at),
                icon: Activity,
                text: true,
              },
            ].map((metric) => {
              const Icon = metric.icon;
              return (
                <Card key={metric.label} className="p-4">
                  <p className="inline-flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-muted-2">
                    <Icon className="h-3 w-3" />
                    {metric.label}
                  </p>
                  <p
                    className={cn(
                      "mt-1 font-semibold text-foreground",
                      metric.text ? "text-sm" : "text-2xl",
                    )}
                  >
                    {metric.text ? metric.value : formatNumber(Number(metric.value))}
                  </p>
                </Card>
              );
            })}
          </div>

          <div className="grid gap-4 xl:grid-cols-[1.35fr_0.65fr]">
            <div className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-2">
                {apps.map((app) => (
                  <Card key={app.id} className="panel-sheen border-primary/20">
                    <CardHeader className="pb-2">
                      <div className="min-w-0">
                        <h2 className="truncate text-sm font-semibold text-foreground">
                          {app.name}
                        </h2>
                        <p className="mt-0.5 text-[10px] text-muted-2">
                          Port {app.port ?? "—"} · version {app.version || "—"}
                        </p>
                      </div>
                      <Badge tone={statusTones[app.status] ?? "neutral"}>
                        {statusLabels[app.status] ?? app.status}
                      </Badge>
                    </CardHeader>
                    <CardContent className="space-y-2 pt-0">
                      <div className="space-y-0.5 text-[10px] text-muted-2">
                        <p>
                          Tâche : {app.task || "—"} ({app.task_state || "inconnue"})
                        </p>
                        <p className="truncate font-mono" title={app.app_root}>
                          {app.app_root || "Dossier non détecté"}
                        </p>
                      </div>
                      <div className="flex flex-wrap gap-1.5 pt-1">
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={!canManage || busy || app.status === "running"}
                          onClick={() => void executeAction(app, "start")}
                        >
                          <Play className="h-3.5 w-3.5" />
                          Démarrer
                        </Button>
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={!canManage || busy || app.status === "stopped"}
                          onClick={() => setPending({ kind: "action", app, action: "stop" })}
                        >
                          <Square className="h-3.5 w-3.5" />
                          Arrêter
                        </Button>
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={!canManage || busy}
                          onClick={() =>
                            setPending({ kind: "action", app, action: "restart" })
                          }
                        >
                          <RotateCcw className="h-3.5 w-3.5" />
                          Redémarrer
                        </Button>
                      </div>
                    </CardContent>
                  </Card>
                ))}
              </div>

              <Card className="panel-sheen border-primary/20">
                <CardHeader className="pb-2">
                  <div>
                    <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
                      Mises à jour
                    </p>
                    <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                      <ArrowUpCircle className="h-4 w-4 text-accent" />
                      Paquets disponibles
                    </h2>
                    <p className="mt-1 text-[10px] text-muted">
                      Dossier : <span className="font-mono">{updatesQuery.data?.update_dir || "—"}</span>
                    </p>
                  </div>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label="Rafraîchir les paquets"
                    loading={updatesQuery.isFetching}
                    onClick={() => void updatesQuery.refetch()}
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                  </Button>
                </CardHeader>
                <CardContent className="space-y-2 pt-0">
                  {updatesQuery.isLoading ? (
                    <Skeleton className="h-16 rounded-lg" />
                  ) : updates.length === 0 ? (
                    <p className="rounded-lg border border-border-soft bg-background/40 px-3 py-2 text-[11px] text-muted-2">
                      Aucun paquet ZIP dans le dossier de mise à jour.
                    </p>
                  ) : (
                    updates.map((item) => (
                      <div
                        key={item.name}
                        className="flex flex-col gap-2 rounded-lg border border-border-soft bg-background/40 px-3 py-2 sm:flex-row sm:items-center"
                      >
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-xs font-medium text-foreground">
                            {item.name}
                          </p>
                          <p className="text-[10px] text-muted-2">
                            {formatBytes(item.size)} · {formatDate(item.mtime)}
                            {item.kind ? ` · ${item.kind}` : ""}
                          </p>
                        </div>
                        <div className="flex items-center gap-2">
                          <Select
                            value={targets[item.name] ?? ""}
                            onChange={(event) =>
                              setTargets((current) => ({
                                ...current,
                                [item.name]: event.target.value,
                              }))
                            }
                            aria-label={`Application cible pour ${item.name}`}
                            className="h-8 min-w-40 text-xs"
                          >
                            {apps.map((app) => (
                              <option key={app.id} value={app.id}>
                                {app.name}
                              </option>
                            ))}
                          </Select>
                          <Button
                            size="sm"
                            disabled={!canManage || busy}
                            onClick={() =>
                              setPending({
                                kind: "update",
                                file: item,
                                appId: targets[item.name] ?? defaultTarget(item),
                              })
                            }
                          >
                            Appliquer
                          </Button>
                        </div>
                      </div>
                    ))
                  )}
                </CardContent>
              </Card>
            </div>

            <div className="space-y-4">
              <Card className="panel-sheen border-primary/20">
                <CardHeader className="pb-2">
                  <div>
                    <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
                      Activité
                    </p>
                    <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                      <Terminal className="h-4 w-4 text-accent" />
                      Journal du panneau
                    </h2>
                  </div>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label="Rafraîchir le journal"
                    loading={logQuery.isFetching}
                    onClick={() => void logQuery.refetch()}
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                  </Button>
                </CardHeader>
                <CardContent className="pt-0">
                  <pre className="max-h-72 overflow-auto rounded-lg border border-border-soft bg-background/70 p-3 text-[10px] leading-4 text-muted">
                    {(logQuery.data?.lines ?? []).join("\n") || "Aucune activité."}
                  </pre>
                </CardContent>
              </Card>

              {lastResult ? (
                <Card className="panel-sheen border-primary/20">
                  <CardHeader className="pb-2">
                    <h2 className="text-sm font-semibold text-foreground">Dernier résultat</h2>
                  </CardHeader>
                  <CardContent className="space-y-2 pt-0">
                    <p className="text-xs text-foreground">{lastResult.message}</p>
                    {lastResult.output ? (
                      <details className="rounded-lg border border-border-soft bg-background/40 px-3 py-2">
                        <summary className="cursor-pointer text-[10px] font-medium text-muted">
                          Détails techniques
                        </summary>
                        <pre className="mt-2 max-h-60 overflow-auto text-[10px] leading-4 text-muted-2">
                          {lastResult.output}
                        </pre>
                      </details>
                    ) : null}
                  </CardContent>
                </Card>
              ) : null}

              <Card className="border-warning/20 bg-warning/[0.04] p-3">
                <p className="flex items-start gap-2 text-[10px] leading-4 text-warning">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  Une mise à jour arrête l'application, applique le paquet puis la redémarre.
                  Vérifiez qu'aucune opération critique n'est en cours.
                </p>
              </Card>
            </div>
          </div>
        </>
      )}

      <ConfirmDialog
        open={Boolean(pending)}
        onOpenChange={(open) => {
          if (!open) setPending(null);
        }}
        title={
          pending?.kind === "update"
            ? "Appliquer la mise à jour"
            : pending?.kind === "action" && pending.action === "stop"
              ? "Arrêter l'application"
              : "Redémarrer l'application"
        }
        description={
          pending?.kind === "update" ? (
            <>
              Appliquer <strong>{pending.file.name}</strong> sur{" "}
              <strong>{apps.find((app) => app.id === pending.appId)?.name ?? pending.appId}</strong> ?
              L'application sera arrêtée puis redémarrée.
            </>
          ) : pending?.kind === "action" ? (
            <>
              {pending.action === "stop" ? "Arrêter" : "Redémarrer"}{" "}
              <strong>{pending.app.name}</strong> ? Les utilisateurs seront déconnectés pendant
              l'opération.
            </>
          ) : null
        }
        confirmLabel={pending?.kind === "update" ? "Appliquer" : "Confirmer"}
        tone={pending?.kind === "action" && pending.action === "stop" ? "danger" : "primary"}
        loading={busy}
        onConfirm={confirmPending}
      />
    </div>
  );
}
