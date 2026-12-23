import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowUpCircle,
  CalendarClock,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Copy,
  Download,
  FileSpreadsheet,
  FileText,
  Files,
  FolderOpen,
  FolderSearch,
  GitCompare,
  HardDrive,
  RefreshCw,
  Search,
  Settings2,
  Users,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip as ChartTooltip,
  XAxis,
  YAxis,
} from "recharts";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Input } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/page-header";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useAuth } from "@/features/auth/AuthProvider";
import { FolderTree } from "@/features/file-analysis/FolderTree";
import { ApiError, apiFetch, buildQuery } from "@/lib/api";
import { cn, formatDate, formatDateTime, formatNumber } from "@/lib/utils";
import { useNow } from "@/lib/useNow";
import type {
  FileAnalysisFolderList,
  FileAnalysisOverview,
  FileAnalysisStatus,
  FileAnalysisTree,
  FileDuplicateGroup,
  FileEntryPage,
} from "@/types/api";

const PHASE_LABELS: Record<string, string> = {
  starting: "Démarrage",
  connexion: "Connexion au partage",
  enumeration: "Énumération des fichiers",
  empreintes: "Calcul des empreintes",
  done: "Terminé",
  error: "Erreur",
};

const SCAN_STATUS: Record<string, { label: string; tone: "success" | "warning" | "danger" }> = {
  success: { label: "Terminée", tone: "success" },
  running: { label: "En cours", tone: "warning" },
  error: { label: "Erreur", tone: "danger" },
};

function formatBytes(value: number | null | undefined): string {
  if (value == null) return "—";
  if (value < 1024) return `${value} o`;
  const units = ["Ko", "Mo", "Go", "To"];
  let amount = value / 1024;
  let index = 0;
  while (amount >= 1024 && index < units.length - 1) {
    amount /= 1024;
    index += 1;
  }
  return `${amount.toLocaleString("fr-FR", { maximumFractionDigits: amount >= 10 ? 0 : 1 })} ${units[index]}`;
}

function monthsAgoIso(months: number): string {
  const date = new Date();
  date.setMonth(date.getMonth() - months);
  return date.toISOString();
}

function shortPath(path: string): string {
  return path.length > 110 ? `…${path.slice(-107)}` : path;
}

function formatScanScope(scan: { scope_root?: string; scope_folder?: string }): string {
  if (!scan.scope_root) return "Tous les lecteurs";
  return scan.scope_folder
    ? `${scan.scope_root} / ${scan.scope_folder}`
    : scan.scope_root;
}

function formatScanMode(mode: string | undefined): string {
  if (mode === "incremental") return "Comparaison";
  return "Analyse complète";
}

function joinRelativeFolder(base: string, name: string): string {
  return base ? `${base.replace(/\/+$/, "")}/${name}` : name;
}

function parentRelativeFolder(value: string): string {
  const parts = value.replace(/\\/g, "/").split("/").filter(Boolean);
  parts.pop();
  return parts.join("/");
}

function BarsList({
  items,
  emptyLabel,
}: {
  items: Array<{ key: string; files: number; size: number }>;
  emptyLabel: string;
}) {
  const max = Math.max(1, ...items.map((item) => item.size));
  if (items.length === 0) {
    return <p className="py-4 text-center text-[11px] text-muted-2">{emptyLabel}</p>;
  }
  return (
    <div className="space-y-1.5">
      {items.map((item) => (
        <div key={item.key}>
          <div className="flex items-baseline justify-between gap-2 text-[11px]">
            <span className="min-w-0 truncate text-foreground">{item.key}</span>
            <span className="shrink-0 tabular-nums text-muted">
              {formatBytes(item.size)} · {formatNumber(item.files)}
            </span>
          </div>
          <div className="mt-0.5 h-1.5 overflow-hidden rounded-full bg-background/60">
            <div
              className="h-full rounded-full bg-accent/70"
              style={{ width: `${Math.max(3, Math.round((item.size / max) * 100))}%` }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

export function FileAnalysisPage() {
  const { hasPermission } = useAuth();
  const queryClient = useQueryClient();
  const canScan = hasPermission("infrastructure.update");
  const canConfigure = hasPermission("admin.settings.manage");
  const canExport =
    hasPermission("exports.run") && hasPermission("infrastructure.read");
  const now = useNow(1000);

  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [selectedRoots, setSelectedRoots] = useState<string[]>([]);
  const [folderFilter, setFolderFilter] = useState("");
  const [extensionFilter, setExtensionFilter] = useState("");
  const [creatorFilter, setCreatorFilter] = useState("");
  const [unusedOnly, setUnusedOnly] = useState(false);
  const [sort, setSort] = useState("size_desc");
  const [page, setPage] = useState(1);
  const [starting, setStarting] = useState(false);
  const [showAllDuplicates, setShowAllDuplicates] = useState(false);
  const [scanDialogOpen, setScanDialogOpen] = useState(false);
  const [scanMode, setScanMode] = useState<"auto" | "full">("auto");
  const [scanRoot, setScanRoot] = useState("");
  const [scanFolder, setScanFolder] = useState("");
  const [debouncedScanFolder, setDebouncedScanFolder] = useState("");

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedScanFolder(scanFolder.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [scanFolder]);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search.trim()), 350);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    setPage(1);
  }, [debouncedSearch, selectedRoots, folderFilter, extensionFilter, creatorFilter, unusedOnly, sort]);

  const analysisFilters = useMemo(
    () => ({
      roots: selectedRoots.length ? selectedRoots : undefined,
      folder: folderFilter || undefined,
      extension: extensionFilter || undefined,
      creator: creatorFilter || undefined,
      unused_only: unusedOnly ? "true" : undefined,
      q: debouncedSearch || undefined,
    }),
    [selectedRoots, folderFilter, extensionFilter, creatorFilter, unusedOnly, debouncedSearch],
  );
  const treeFilters = useMemo(
    () => ({
      roots: selectedRoots.length ? selectedRoots : undefined,
      extension: extensionFilter || undefined,
      creator: creatorFilter || undefined,
      unused_only: unusedOnly ? "true" : undefined,
      q: debouncedSearch || undefined,
    }),
    [selectedRoots, extensionFilter, creatorFilter, unusedOnly, debouncedSearch],
  );
  const hasActiveFilters = Boolean(
    selectedRoots.length > 0 || folderFilter || extensionFilter || creatorFilter || unusedOnly || debouncedSearch,
  );
  const exportUrl = (format: "xlsx" | "pdf") =>
    `/api/v1/exports/file-analysis${buildQuery({ ...analysisFilters, format })}`;

  const overviewQuery = useQuery({
    queryKey: ["file-analysis", "overview", analysisFilters],
    queryFn: () =>
      apiFetch<FileAnalysisOverview>(`/file-analysis/overview${buildQuery(analysisFilters)}`),
    placeholderData: keepPreviousData,
    refetchInterval: 30_000,
  });
  const statusQuery = useQuery({
    queryKey: ["file-analysis", "status"],
    queryFn: () => apiFetch<FileAnalysisStatus>("/file-analysis/status"),
    refetchInterval: 4_000,
  });
  const treeQuery = useQuery({
    queryKey: ["file-analysis", "tree", treeFilters],
    queryFn: () => apiFetch<FileAnalysisTree>(`/file-analysis/tree${buildQuery(treeFilters)}`),
    placeholderData: keepPreviousData,
    enabled: Boolean(overviewQuery.data?.latest_scan),
  });

  const runningScan = statusQuery.data?.running_scan ?? null;
  const runningId = runningScan?.id ?? null;
  const previousRunning = useRef<string | null>(null);
  useEffect(() => {
    if (previousRunning.current && !runningId) {
      void queryClient.invalidateQueries({ queryKey: ["file-analysis"] });
    }
    previousRunning.current = runningId;
  }, [runningId, queryClient]);

  const overview = overviewQuery.data;
  const latest = overview?.latest_scan ?? null;
  const singleRootFilter = selectedRoots.length === 1 ? selectedRoots[0] : "";
  const pageSize = 25;

  const filesQuery = useQuery({
    queryKey: [
      "file-analysis",
      "files",
      debouncedSearch,
      selectedRoots.join("|"),
      folderFilter,
      extensionFilter,
      creatorFilter,
      unusedOnly,
      sort,
      page,
    ],
    queryFn: () =>
      apiFetch<FileEntryPage>(
        `/file-analysis/files${buildQuery({
          q: debouncedSearch || undefined,
          roots: selectedRoots.length ? selectedRoots : undefined,
          folder: folderFilter || undefined,
          extension: extensionFilter || undefined,
          creator: creatorFilter || undefined,
          unused_only: unusedOnly ? "true" : undefined,
          sort,
          page,
          page_size: pageSize,
        })}`,
      ),
    placeholderData: keepPreviousData,
    enabled: Boolean(latest),
  });

  const extraDuplicatesQuery = useQuery({
    queryKey: ["file-analysis", "duplicates", analysisFilters],
    queryFn: () =>
      apiFetch<FileDuplicateGroup[]>(
        `/file-analysis/duplicates${buildQuery({ ...analysisFilters, limit: 50 })}`,
      ),
    enabled: showAllDuplicates && Boolean(latest),
  });

  const openScanDialog = (prefill?: {
    root?: string;
    folder?: string;
    mode?: "auto" | "full";
  }) => {
    setScanRoot(prefill?.root ?? "");
    setScanFolder(prefill?.folder ?? "");
    setDebouncedScanFolder(prefill?.folder ?? "");
    setScanMode(prefill?.mode ?? "auto");
    setScanDialogOpen(true);
  };

  const startScan = async () => {
    setStarting(true);
    try {
      await apiFetch("/file-analysis/scan", {
        method: "POST",
        body: JSON.stringify({
          mode: scanMode,
          root: scanRoot || null,
          folder: scanRoot ? scanFolder.trim() || null : null,
        }),
      });
      setScanDialogOpen(false);
      toast.success(
        "Analyse lancée en tâche de fond. Vous pouvez quitter la page : la progression continue côté serveur.",
      );
      void statusQuery.refetch();
      void overviewQuery.refetch();
    } catch (error) {
      toast.error(
        error instanceof ApiError ? error.message : "Lancement de l'analyse impossible.",
      );
    } finally {
      setStarting(false);
    }
  };

  const configuredRoots = overview?.filter_options?.configured_roots ?? [];
  const folderListQuery = useQuery({
    queryKey: ["file-analysis", "folders", scanRoot, debouncedScanFolder],
    queryFn: () =>
      apiFetch<FileAnalysisFolderList>(
        `/file-analysis/folders${buildQuery({
          root: scanRoot,
          path: debouncedScanFolder || undefined,
        })}`,
      ),
    enabled: scanDialogOpen && Boolean(scanRoot),
    retry: false,
    placeholderData: keepPreviousData,
  });

  const duplicateGroups = useMemo(
    () => (showAllDuplicates ? extraDuplicatesQuery.data ?? overview?.duplicate_groups ?? [] : overview?.duplicate_groups ?? []),
    [showAllDuplicates, extraDuplicatesQuery.data, overview],
  );
  const filterOptions = overview?.filter_options;
  const rootOptions = filterOptions?.roots ?? latest?.roots ?? [];
  const extensionOptions = filterOptions?.extensions ?? [];
  const creatorOptions = filterOptions?.creators ?? [];

  const elapsedSeconds = runningScan
    ? Math.max(0, Math.floor((now.getTime() - new Date(runningScan.started_at).getTime()) / 1000))
    : 0;
  const runningProgressLabel =
    runningScan?.progress_phase === "empreintes"
      ? "empreinte(s) calculée(s)"
      : "fichier(s) parcouru(s)";
  const lastAttempt = overview?.scans[0] ?? null;
  const lastFailedAttempt =
    !runningScan && lastAttempt?.status === "error" ? lastAttempt : null;
  const unusedCutoff = latest ? monthsAgoIso(overview?.unused_threshold_months ?? 24) : null;
  const totalPages = Math.max(1, Math.ceil((filesQuery.data?.total ?? 0) / pageSize));
  const evolutionMax = (overview?.evolution ?? []).reduce(
    (max, point) => Math.max(max, point.size),
    0,
  );
  const chartUnit = evolutionMax >= 1024 ** 3 ? "Go" : "Mo";
  const chartDivisor = chartUnit === "Go" ? 1024 ** 3 : 1024 ** 2;

  const headerActions = (
    <>
      {canConfigure ? (
        <Link
          to="/admin/sources?tab=files"
          className={cn(buttonVariants({ variant: "secondary", size: "sm" }))}
        >
          <Settings2 className="h-3.5 w-3.5" />
          Configuration
        </Link>
      ) : null}
      <Button
        variant="secondary"
        size="sm"
        loading={overviewQuery.isFetching}
        onClick={() => {
          void overviewQuery.refetch();
          void statusQuery.refetch();
          void filesQuery.refetch();
          void treeQuery.refetch();
        }}
      >
        <RefreshCw className="h-3.5 w-3.5" />
        Actualiser
      </Button>
      {canExport ? (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="secondary" size="sm" disabled={!latest}>
              <Download className="h-3.5 w-3.5" />
              Exporter
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => window.open(exportUrl("xlsx"), "_blank")}>
              <FileSpreadsheet className="h-3.5 w-3.5" />
              Excel — vue filtrée (XLSX)
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => window.open(exportUrl("pdf"), "_blank")}>
              <FileText className="h-3.5 w-3.5" />
              Synthèse PDF — vue filtrée
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
      {canScan ? (
        <Button
          size="sm"
          loading={starting}
          disabled={Boolean(runningScan)}
          onClick={() => openScanDialog()}
        >
          <FolderSearch className="h-3.5 w-3.5" />
          {runningScan ? "Analyse en cours…" : "Analyser maintenant"}
        </Button>
      ) : null}
    </>
  );

  return (
    <div className="space-y-4">
      <PageHeader
        eyebrow="Infrastructure"
        title="Gestion des fichiers"
        description="Analyse des lecteurs et partages réseau : volumétrie, doublons, fichiers inactifs et auteurs des documents."
        actions={headerActions}
      />

      {overviewQuery.isError ? (
        <Card>
          <ErrorState
            message={
              overviewQuery.error instanceof ApiError
                ? overviewQuery.error.message
                : "Impossible de charger l'analyse des fichiers."
            }
            onRetry={() => void overviewQuery.refetch()}
          />
        </Card>
      ) : overviewQuery.isLoading || !overview ? (
        <div className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-4">
            {Array.from({ length: 4 }).map((_, index) => (
              <Skeleton key={index} className="h-24 rounded-xl" />
            ))}
          </div>
          <Skeleton className="h-72 rounded-xl" />
        </div>
      ) : (
        <>
          {runningScan ? (
            <Card className="panel-sheen border-warning/30 bg-warning/[0.06] p-4">
              <div className="flex flex-wrap items-center gap-3">
                <RefreshCw className="h-4 w-4 animate-spin text-warning" />
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-semibold text-foreground">
                    Analyse en cours — {PHASE_LABELS[runningScan.progress_phase] ?? runningScan.progress_phase}
                  </p>
                  <p className="mt-0.5 text-[11px] text-muted">
                    {runningScan.progress_root
                      ? `Lecteur : ${runningScan.progress_root} · `
                      : ""}
                    {formatNumber(runningScan.progress_files)} {runningProgressLabel} ·{" "}
                    {formatNumber(elapsedSeconds)} s
                  </p>
                  {runningScan.progress_current ? (
                    <p
                      className="mt-0.5 truncate font-mono text-[10px] text-muted-2"
                      title={runningScan.progress_current}
                    >
                      {shortPath(runningScan.progress_current)}
                    </p>
                  ) : null}
                  <p className="mt-1 text-[10px] text-muted-2">
                    Périmètre : {formatScanScope(runningScan)} · {formatScanMode(runningScan.mode)}.
                    L'analyse s'exécute en tâche de fond côté serveur : vous pouvez quitter cette
                    page, elle continue et les résultats seront enregistrés.
                    {latest
                      ? " La dernière analyse enregistrée reste affichée ci-dessous."
                      : ""}
                  </p>
                </div>
                <Badge tone="warning">En cours</Badge>
              </div>
            </Card>
          ) : null}

          {lastFailedAttempt ? (
            <Card
              className={cn(
                "p-4",
                latest
                  ? "border-warning/30 bg-warning/[0.06]"
                  : "border-danger/30 bg-danger/[0.06]",
              )}
            >
              <div className="flex flex-wrap items-start gap-3">
                <AlertTriangle
                  className={cn(
                    "mt-0.5 h-4 w-4 shrink-0",
                    latest ? "text-warning" : "text-danger",
                  )}
                />
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-semibold text-foreground">
                    {latest
                      ? "La dernière tentative d'analyse a échoué"
                      : "Aucune analyse n'a encore abouti"}
                  </p>
                  <p className="mt-0.5 text-[11px] text-muted">
                    {formatDateTime(lastFailedAttempt.started_at)} ·{" "}
                    {formatScanScope(lastFailedAttempt)} ·{" "}
                    {formatScanMode(lastFailedAttempt.mode)}
                  </p>
                  <p className="mt-0.5 break-words text-[11px] text-danger">
                    {lastFailedAttempt.error ?? "Erreur inconnue."}
                  </p>
                  <p className="mt-1 text-[10px] text-muted-2">
                    {latest
                      ? `La dernière analyse réussie du ${formatDateTime(
                          latest.finished_at ?? latest.started_at,
                        )} reste enregistrée et consultable ci-dessous.`
                      : "Choisissez un dossier précis ou laissez l'analyse complète se poursuivre en tâche de fond ; le délai ne coupe plus une analyse qui progresse."}
                  </p>
                </div>
                {canScan ? (
                  <Button
                    variant="secondary"
                    size="sm"
                    loading={starting}
                    onClick={() =>
                      openScanDialog({
                        root: lastFailedAttempt.scope_root || "",
                        folder: lastFailedAttempt.scope_folder || "",
                        mode: lastFailedAttempt.mode === "full" ? "full" : "auto",
                      })
                    }
                  >
                    Relancer l'analyse
                  </Button>
                ) : null}
              </div>
            </Card>
          ) : null}

          {!latest && !runningScan ? (
            <Card>
              <EmptyState
                icon={FolderSearch}
                title={
                  lastFailedAttempt
                    ? "Aucune analyse réussie pour le moment"
                    : "Aucune analyse pour le moment"
                }
                description={
                  lastFailedAttempt
                    ? "La dernière tentative n'a pas abouti. Les analyses réussies seront conservées ici pour être consultées, filtrées et exportées, même après avoir quitté la page."
                    : canConfigure
                      ? "Renseignez les chemins à analyser et le compte Active Directory dans l'administration, puis lancez une première analyse."
                      : "Les chemins et le compte d'analyse sont configurés dans l'administration. Contactez un administrateur pour lancer la première analyse."
                }
              />
              {canConfigure ? (
                <div className="flex justify-center pb-4">
                  <Link
                    to="/admin/sources?tab=files"
                    className={cn(buttonVariants({ variant: "secondary", size: "sm" }))}
                  >
                    <Settings2 className="h-3.5 w-3.5" />
                    Configurer l'analyse
                  </Link>
                </div>
              ) : null}
            </Card>
          ) : null}

          {latest ? (
            <>
              {latest.mode === "incremental" && latest.previous_scan_id ? (
                <Card className="panel-sheen border-accent/25 bg-accent/[0.04] p-4">
                  <div className="flex flex-wrap items-start gap-3">
                    <GitCompare className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
                    <div className="min-w-0 flex-1">
                      <p className="text-xs font-semibold text-foreground">
                        Comparaison avec l'analyse précédente
                      </p>
                      <p className="mt-0.5 text-[10px] text-muted">
                        Analyse du {formatDateTime(latest.finished_at ?? latest.started_at)} ·
                        périmètre {formatScanScope(latest)} · auteurs et empreintes des fichiers
                        inchangés réutilisés.
                      </p>
                      <div className="mt-2 flex flex-wrap gap-2 text-[11px]">
                        <Badge tone={latest.added_files ? "success" : "neutral"}>
                          + {formatNumber(latest.added_files)} nouveau(x) ·{" "}
                          {formatBytes(latest.added_size)}
                        </Badge>
                        <Badge tone={latest.modified_files ? "warning" : "neutral"}>
                          ~ {formatNumber(latest.modified_files)} modifié(s) ·{" "}
                          {formatBytes(latest.modified_size)}
                        </Badge>
                        <Badge tone={latest.deleted_files ? "danger" : "neutral"}>
                          − {formatNumber(latest.deleted_files)} supprimé(s) ·{" "}
                          {formatBytes(latest.deleted_size)}
                        </Badge>
                      </div>
                      {latest.added_files === 0 &&
                      latest.modified_files === 0 &&
                      latest.deleted_files === 0 ? (
                        <p className="mt-1.5 text-[10px] text-success">
                          Aucun changement détecté depuis l'analyse précédente.
                        </p>
                      ) : null}
                    </div>
                  </div>
                </Card>
              ) : null}

              {hasActiveFilters ? (
                <Card className="border-warning/30 bg-warning/[0.06] p-3">
                  <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted">
                    <Badge tone="warning">Filtres actifs</Badge>
                    <span className="min-w-0">
                      Les indicateurs, tableaux et exports portent sur la sélection :{" "}
                      <span className="text-foreground">
                        {[
                          selectedRoots.length > 0
                            ? `lecteur(s) ${selectedRoots.join(", ")}`
                            : null,
                          folderFilter ? `dossier ${folderFilter}` : null,
                          extensionFilter
                            ? `extension ${
                                extensionFilter === "__none__"
                                  ? "(sans extension)"
                                  : `.${extensionFilter}`
                              }`
                            : null,
                          creatorFilter ? `créateur ${creatorFilter}` : null,
                          unusedOnly ? "fichiers inactifs" : null,
                          debouncedSearch ? `recherche « ${debouncedSearch} »` : null,
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                    </span>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="ml-auto"
                      onClick={() => {
                        setSearch("");
                        setDebouncedSearch("");
                        setSelectedRoots([]);
                        setFolderFilter("");
                        setExtensionFilter("");
                        setCreatorFilter("");
                        setUnusedOnly(false);
                        setPage(1);
                      }}
                    >
                      Réinitialiser les filtres
                    </Button>
                  </div>
                </Card>
              ) : null}

              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                <Card className="p-4">
                  <p className="inline-flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-muted-2">
                    <HardDrive className="h-3 w-3" />
                    Espace analysé
                  </p>
                  <p className="mt-1 text-2xl font-semibold text-foreground">
                    {formatBytes(latest.total_size)}
                  </p>
                  <p className="mt-0.5 text-[10px] text-muted-2">
                    {formatNumber(latest.total_files)} fichier(s) · {latest.roots.length} chemin(s)
                  </p>
                </Card>
                <Card className="p-4">
                  <p className="inline-flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-muted-2">
                    <Copy className="h-3 w-3" />
                    Doublons
                  </p>
                  <p className="mt-1 text-2xl font-semibold text-warning">
                    {formatBytes(latest.duplicate_waste_size)}
                  </p>
                  <p className="mt-0.5 text-[10px] text-muted-2">
                    {formatNumber(latest.duplicate_groups)} groupe(s) · espace récupérable
                  </p>
                </Card>
                <Card className="p-4">
                  <p className="inline-flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-muted-2">
                    <Clock className="h-3 w-3" />
                    Fichiers inactifs
                  </p>
                  <p className="mt-1 text-2xl font-semibold text-foreground">
                    {formatNumber(latest.unused_files)}
                  </p>
                  <p className="mt-0.5 text-[10px] text-muted-2">
                    {formatBytes(latest.unused_size)} · sans modification depuis{" "}
                    {overview.unused_threshold_months} mois
                  </p>
                </Card>
                <Card className="p-4">
                  <p className="inline-flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-muted-2">
                    <CalendarClock className="h-3 w-3" />
                    Dernière analyse enregistrée
                  </p>
                  <p className="mt-1 text-sm font-semibold text-foreground">
                    {formatDateTime(latest.finished_at ?? latest.started_at)}
                  </p>
                  <p className="mt-0.5 text-[10px] text-muted-2">
                    Durée {latest.duration_seconds ?? 0} s · {formatScanMode(latest.mode)}
                  </p>
                  <p
                    className="mt-0.5 truncate text-[10px] text-muted-2"
                    title={selectedRoots.length ? selectedRoots.join(", ") : "Tous les lecteurs analysés"}
                  >
                    {selectedRoots.length ? selectedRoots.join(", ") : "Tous les lecteurs analysés"}
                  </p>
                </Card>
              </div>

              <div className="grid gap-4 xl:grid-cols-[1.35fr_0.65fr]">
                <Card className="panel-sheen border-primary/20">
                  <CardHeader className="pb-2">
                    <div>
                      <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
                        Volumétrie
                      </p>
                      <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                        <ArrowUpCircle className="h-4 w-4 text-accent" />
                        Évolution de la volumétrie
                      </h2>
                      <p className="mt-1 text-[10px] text-muted">
                        Total analysé à chaque analyse réussie ({overview.evolution.length} point(s)).
                      </p>
                    </div>
                  </CardHeader>
                  <CardContent className="pt-0">
                    {overview.evolution.length === 0 ? (
                      <p className="py-10 text-center text-[11px] text-muted-2">
                        L'évolution apparaîtra après plusieurs analyses.
                      </p>
                    ) : (
                      <div className="h-56">
                        <ResponsiveContainer width="100%" height="100%">
                          <AreaChart
                            data={overview.evolution.map((point) => ({
                              date: formatDate(point.date),
                              sizeValue: Number((point.size / chartDivisor).toFixed(chartUnit === "Go" ? 2 : 1)),
                              files: point.files,
                            }))}
                            margin={{ top: 8, right: 8, left: 0, bottom: 0 }}
                          >
                            <defs>
                              <linearGradient id="filesVolume" x1="0" y1="0" x2="0" y2="1">
                                <stop offset="0%" stopColor="var(--color-accent)" stopOpacity={0.35} />
                                <stop offset="100%" stopColor="var(--color-accent)" stopOpacity={0.02} />
                              </linearGradient>
                            </defs>
                            <CartesianGrid strokeDasharray="3 3" stroke="var(--color-border-soft)" />
                            <XAxis dataKey="date" tick={{ fontSize: 10, fill: "var(--color-muted-2)" }} />
                            <YAxis
                              tick={{ fontSize: 10, fill: "var(--color-muted-2)" }}
                              tickFormatter={(value) => `${value} ${chartUnit}`}
                              width={64}
                            />
                            <ChartTooltip
                              formatter={(value, name) => [
                                `${value} ${chartUnit}`,
                                name === "sizeValue" ? "Volumétrie" : "Fichiers",
                              ]}
                              contentStyle={{
                                background: "var(--color-surface)",
                                border: "1px solid var(--color-border-soft)",
                                borderRadius: 8,
                                fontSize: 11,
                              }}
                            />
                            <Area
                              type="monotone"
                              dataKey="sizeValue"
                              stroke="var(--color-accent)"
                              fill="url(#filesVolume)"
                              strokeWidth={2}
                            />
                          </AreaChart>
                        </ResponsiveContainer>
                      </div>
                    )}
                  </CardContent>
                </Card>

                <Card className="panel-sheen border-primary/20">
                  <CardHeader className="pb-2">
                    <div>
                      <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
                        Répartition
                      </p>
                      <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                        <Files className="h-4 w-4 text-accent" />
                        Par extension
                      </h2>
                    </div>
                  </CardHeader>
                  <CardContent className="pt-0">
                    <BarsList
                      items={overview.extensions.map((item) => ({
                        key: item.key.startsWith(".") || item.key === "(sans extension)" ? item.key : `.${item.key}`,
                        files: item.files,
                        size: item.size,
                      }))}
                      emptyLabel="Aucune donnée."
                    />
                  </CardContent>
                </Card>
              </div>

              <div className="grid gap-4 xl:grid-cols-2">
                <Card className="panel-sheen border-primary/20">
                  <CardHeader className="pb-2">
                    <div>
                      <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
                        Auteurs
                      </p>
                      <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                        <Users className="h-4 w-4 text-accent" />
                        Personnes ayant créé les documents
                      </h2>
                      <p className="mt-1 text-[10px] text-muted">
                        Métadonnées Office (créateur) · {formatNumber(overview.creators.length)} auteur(s) identifié(s)
                      </p>
                    </div>
                  </CardHeader>
                  <CardContent className="pt-0">
                    <BarsList
                      items={[
                        ...overview.creators.map((item) => ({
                          key: item.key,
                          files: item.files,
                          size: item.size,
                        })),
                        ...(overview.unknown_creator_files > 0
                          ? [
                              {
                                key: "Non renseigné (hors documents Office)",
                                files: overview.unknown_creator_files,
                                size: overview.unknown_creator_size,
                              },
                            ]
                          : []),
                      ]}
                      emptyLabel="Aucun document Office avec métadonnées."
                    />
                  </CardContent>
                </Card>

                <Card className="panel-sheen border-primary/20">
                  <CardHeader className="pb-2">
                    <div>
                      <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
                        Chemins
                      </p>
                      <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                        <HardDrive className="h-4 w-4 text-accent" />
                        Lecteurs analysés
                      </h2>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-1.5 pt-0">
                    {latest.roots.map((root) => (
                      <div
                        key={`${root.label}-${root.path}`}
                        className="rounded-lg border border-border-soft bg-background/40 px-3 py-2"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-medium text-foreground">{root.label}</span>
                          <Badge tone={root.ok ? "success" : "danger"}>
                            {root.ok ? `${formatNumber(root.files)} fichier(s)` : "Inaccessible"}
                          </Badge>
                        </div>
                        <p className="mt-0.5 truncate font-mono text-[10px] text-muted-2" title={root.path}>
                          {root.path}
                        </p>
                        {root.error ? (
                          <p className="mt-1 text-[10px] text-danger">{root.error}</p>
                        ) : null}
                      </div>
                    ))}
                  </CardContent>
                </Card>
              </div>

              <Card className="panel-sheen border-primary/20">
                <CardHeader className="pb-2">
                  <div>
                    <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
                      Volumétrie
                    </p>
                    <h2 className="text-sm font-semibold text-foreground">Plus gros fichiers</h2>
                  </div>
                </CardHeader>
                <CardContent className="pt-0">
                  {overview.largest_files.length === 0 ? (
                    <p className="py-4 text-center text-[11px] text-muted-2">Aucun fichier.</p>
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Fichier</TableHead>
                          <TableHead className="text-right">Taille</TableHead>
                          <TableHead>Modifié le</TableHead>
                          <TableHead>Créateur</TableHead>
                          <TableHead className="hidden lg:table-cell">Chemin</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {overview.largest_files.map((file) => (
                          <TableRow key={file.id}>
                            <TableCell>
                              <p className="max-w-64 truncate text-xs font-medium text-foreground" title={file.name}>
                                {file.name}
                              </p>
                              <p className="text-[10px] text-muted-2">{file.root_label}</p>
                            </TableCell>
                            <TableCell className="text-right text-xs tabular-nums text-foreground">
                              {formatBytes(file.size)}
                            </TableCell>
                            <TableCell className="text-[11px] text-muted">
                              {file.modified_at ? formatDate(file.modified_at) : "—"}
                            </TableCell>
                            <TableCell className="text-[11px] text-muted">
                              {file.creator ?? "—"}
                            </TableCell>
                            <TableCell className="hidden max-w-72 lg:table-cell">
                              <span className="block truncate font-mono text-[10px] text-muted-2" title={file.path}>
                                {file.path}
                              </span>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </CardContent>
              </Card>

              <Card className="panel-sheen border-primary/20">
                <CardHeader className="pb-2">
                  <div>
                    <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
                      Doublons
                    </p>
                    <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                      <Copy className="h-4 w-4 text-warning" />
                      Fichiers en double
                    </h2>
                    <p className="mt-1 text-[10px] text-muted">
                      Empreintes identiques (SHA-256 ou échantillon rapide pour les gros fichiers) ·{" "}
                      {formatNumber(latest.duplicate_groups)} groupe(s) ·{" "}
                      {formatBytes(latest.duplicate_waste_size)} récupérable(s)
                    </p>
                  </div>
                  {latest.duplicate_groups > 8 ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      loading={extraDuplicatesQuery.isFetching}
                      onClick={() => setShowAllDuplicates((value) => !value)}
                    >
                      {showAllDuplicates ? "Réduire" : "Afficher plus"}
                    </Button>
                  ) : null}
                </CardHeader>
                <CardContent className="space-y-2 pt-0">
                  {latest.duplicate_groups === 0 ? (
                    <p className="rounded-lg border border-success/25 bg-success/10 px-3 py-2 text-[11px] text-success">
                      Aucun doublon détecté.
                    </p>
                  ) : duplicateGroups.length === 0 ? (
                    <Skeleton className="h-20 rounded-lg" />
                  ) : (
                    duplicateGroups.map((group) => (
                      <div
                        key={group.hash}
                        className="rounded-lg border border-border-soft bg-background/40 p-3"
                      >
                        <div className="flex flex-wrap items-center gap-2 text-[11px]">
                          <Badge tone="warning">{group.files.length} copies</Badge>
                          <span className="text-foreground">
                            {formatBytes(group.size)} par fichier
                          </span>
                          <span className="text-muted-2">
                            · {formatBytes(group.waste)} récupérable(s)
                          </span>
                          <span className="ml-auto font-mono text-[9px] text-muted-2">
                            {group.hash.slice(0, 12)}…
                          </span>
                        </div>
                        <ul className="mt-2 space-y-0.5">
                          {group.files.map((file) => (
                            <li
                              key={file.id}
                              className="truncate font-mono text-[10px] text-muted"
                              title={file.path}
                            >
                              {shortPath(file.path)}
                            </li>
                          ))}
                        </ul>
                      </div>
                    ))
                  )}
                </CardContent>
              </Card>

              <Card className="panel-sheen border-primary/20">
                <CardHeader className="pb-2">
                  <div>
                    <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
                      Arborescence
                    </p>
                    <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                      <FolderSearch className="h-4 w-4 text-accent" />
                      Dossiers et sous-dossiers
                    </h2>
                    <p className="mt-1 text-[10px] text-muted">
                      Taille et part de chaque dossier. Cliquez un dossier pour filtrer l'explorateur ;
                      utilisez les chevrons pour déplier l'arborescence.
                    </p>
                  </div>
                  <Badge tone="neutral">
                    {treeQuery.data ? `${formatNumber(treeQuery.data.total_files)} fichier(s)` : "—"}
                  </Badge>
                </CardHeader>
                <CardContent className="pt-0">
                  {treeQuery.isLoading ? (
                    <Skeleton className="h-40 rounded-lg" />
                  ) : treeQuery.isError ? (
                    <ErrorState
                      message={
                        treeQuery.error instanceof ApiError
                          ? treeQuery.error.message
                          : "Impossible de charger l'arborescence."
                      }
                      onRetry={() => void treeQuery.refetch()}
                    />
                  ) : !treeQuery.data || treeQuery.data.roots.length === 0 ? (
                    <p className="py-4 text-center text-[11px] text-muted-2">
                      Aucun dossier analysé.
                    </p>
                  ) : (
                    <div className="max-h-[520px] overflow-y-auto pr-1">
                      <FolderTree
                        roots={treeQuery.data.roots}
                        selectedRoot={singleRootFilter}
                        selectedFolder={folderFilter}
                        onSelect={(rootLabel, folderPath) => {
                          setSelectedRoots([rootLabel]);
                          setFolderFilter(folderPath);
                          setPage(1);
                        }}
                      />
                    </div>
                  )}
                </CardContent>
              </Card>

              <Card className="panel-sheen border-primary/20">
                <CardHeader className="pb-2">
                  <div>
                    <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
                      Explorateur
                    </p>
                    <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                      <Files className="h-4 w-4 text-accent" />
                      Fichiers analysés
                    </h2>
                  </div>
                  <Badge tone="neutral">{formatNumber(filesQuery.data?.total ?? latest.total_files)}</Badge>
                </CardHeader>
                <CardContent className="space-y-3 pt-0">
                  {selectedRoots.length > 0 || folderFilter ? (
                    <div className="flex flex-wrap items-center gap-1 text-[10px] text-muted-2">
                      <button
                        type="button"
                        className="text-accent underline-offset-2 hover:underline"
                        onClick={() => {
                          setSelectedRoots([]);
                          setFolderFilter("");
                        }}
                      >
                        Tous les fichiers
                      </button>
                      {selectedRoots.length > 0 ? (
                        <>
                          <ChevronRight className="h-3 w-3" />
                          <button
                            type="button"
                            className="text-accent underline-offset-2 hover:underline"
                            onClick={() => setFolderFilter("")}
                          >
                            {selectedRoots.length === 1
                              ? selectedRoots[0]
                              : `${selectedRoots.length} lecteurs`}
                          </button>
                        </>
                      ) : null}
                      {folderFilter
                        .split("/")
                        .filter(Boolean)
                        .map((part, index, parts) => {
                          const path = parts.slice(0, index + 1).join("/");
                          const last = index === parts.length - 1;
                          return (
                            <span key={path} className="inline-flex items-center gap-1">
                              <ChevronRight className="h-3 w-3" />
                              <button
                                type="button"
                                onClick={() => setFolderFilter(path)}
                                className={
                                  last
                                    ? "font-medium text-foreground"
                                    : "text-accent underline-offset-2 hover:underline"
                                }
                              >
                                {part}
                              </button>
                            </span>
                          );
                        })}
                      {canScan && singleRootFilter ? (
                        <Button
                          variant="secondary"
                          size="sm"
                          className="ml-auto h-6 px-2 text-[10px]"
                          onClick={() =>
                            openScanDialog({
                              root: singleRootFilter,
                              folder: folderFilter,
                              mode: "auto",
                            })
                          }
                        >
                          <FolderSearch className="h-3 w-3" />
                          {folderFilter ? "Analyser ce dossier" : "Analyser ce lecteur"}
                        </Button>
                      ) : null}
                    </div>
                  ) : null}
                  <div className="grid gap-2 md:grid-cols-[1fr_auto_auto_auto_auto]">
                    <div className="relative">
                      <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-2" />
                      <Input
                        value={search}
                        onChange={(event) => setSearch(event.target.value)}
                        placeholder="Rechercher un nom ou un chemin…"
                        className="pl-8"
                      />
                    </div>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button
                          variant="secondary"
                          className="h-9 justify-between gap-2 md:w-56"
                          aria-label="Filtrer par lecteur"
                        >
                          <span className="flex min-w-0 items-center gap-1.5">
                            <HardDrive className="h-3.5 w-3.5 shrink-0" />
                            <span className="truncate">
                              {selectedRoots.length === 0
                                ? "Tous les lecteurs analysés"
                                : selectedRoots.length === 1
                                  ? selectedRoots[0]
                                  : `${selectedRoots.length} lecteurs sélectionnés`}
                            </span>
                          </span>
                          <ChevronDown className="h-3.5 w-3.5 shrink-0 opacity-60" />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="start" className="w-64">
                        <DropdownMenuLabel>Lecteurs analysés</DropdownMenuLabel>
                        <DropdownMenuItem
                          onSelect={(event) => {
                            event.preventDefault();
                            setSelectedRoots([]);
                            setFolderFilter("");
                          }}
                        >
                          <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded border border-border-soft">
                            {selectedRoots.length === 0 ? (
                              <Check className="h-3 w-3 text-accent" />
                            ) : null}
                          </span>
                          <span className="flex-1">Tous les lecteurs analysés</span>
                        </DropdownMenuItem>
                        <DropdownMenuSeparator />
                        {rootOptions.length === 0 ? (
                          <DropdownMenuItem disabled>Aucun lecteur analysé</DropdownMenuItem>
                        ) : (
                          rootOptions.map((root) => {
                            const checked = selectedRoots.includes(root.label);
                            return (
                              <DropdownMenuItem
                                key={root.label}
                                onSelect={(event) => {
                                  event.preventDefault();
                                  setSelectedRoots((current) =>
                                    checked
                                      ? current.filter((item) => item !== root.label)
                                      : [...current, root.label],
                                  );
                                  setFolderFilter("");
                                }}
                              >
                                <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded border border-border-soft">
                                  {checked ? <Check className="h-3 w-3 text-accent" /> : null}
                                </span>
                                <span className="flex-1 truncate">{root.label}</span>
                                <span className="text-[10px] tabular-nums text-muted-2">
                                  {formatNumber(root.files)}
                                </span>
                              </DropdownMenuItem>
                            );
                          })
                        )}
                      </DropdownMenuContent>
                    </DropdownMenu>
                    <Select
                      value={extensionFilter}
                      onChange={(event) => setExtensionFilter(event.target.value)}
                      aria-label="Filtrer par extension"
                      className="md:w-36"
                    >
                      <option value="">Toutes extensions</option>
                      {extensionOptions.map((extension) => (
                        <option
                          key={extension || "__none__"}
                          value={extension === "" ? "__none__" : extension}
                        >
                          {extension === "" ? "(sans extension)" : `.${extension}`}
                        </option>
                      ))}
                    </Select>
                    <Select
                      value={creatorFilter}
                      onChange={(event) => setCreatorFilter(event.target.value)}
                      aria-label="Filtrer par créateur"
                      className="md:w-44"
                    >
                      <option value="">Tous les créateurs</option>
                      {creatorOptions.map((creator) => (
                        <option key={creator} value={creator}>
                          {creator}
                        </option>
                      ))}
                    </Select>
                    <Select
                      value={sort}
                      onChange={(event) => setSort(event.target.value)}
                      aria-label="Trier"
                      className="md:w-44"
                    >
                      <option value="size_desc">Taille décroissante</option>
                      <option value="size_asc">Taille croissante</option>
                      <option value="modified_desc">Modification récente</option>
                      <option value="modified_asc">Modification ancienne</option>
                      <option value="name_asc">Nom A → Z</option>
                    </Select>
                  </div>
                  <div className="flex flex-wrap items-center gap-3">
                    <label className="flex items-center gap-2 text-[11px] text-muted">
                      <Checkbox checked={unusedOnly} onChange={(event) => setUnusedOnly(event.target.checked)} />
                      Fichiers inactifs uniquement (plus de {overview.unused_threshold_months} mois)
                    </label>
                  </div>

                  {filesQuery.isError ? (
                    <ErrorState
                      message={
                        filesQuery.error instanceof ApiError
                          ? filesQuery.error.message
                          : "Impossible de charger les fichiers."
                      }
                      onRetry={() => void filesQuery.refetch()}
                    />
                  ) : filesQuery.isLoading ? (
                    <Skeleton className="h-48 rounded-lg" />
                  ) : (filesQuery.data?.rows.length ?? 0) === 0 ? (
                    <EmptyState
                      icon={FolderSearch}
                      title="Aucun fichier"
                      description="Aucun fichier ne correspond aux filtres choisis."
                    />
                  ) : (
                    <div className="overflow-x-auto rounded-lg border border-border-soft">
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>Fichier</TableHead>
                            <TableHead className="text-right">Taille</TableHead>
                            <TableHead>Modifié le</TableHead>
                            <TableHead>Créateur</TableHead>
                            <TableHead className="hidden md:table-cell">Lecteur</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {filesQuery.data?.rows.map((file) => {
                            const inactive =
                              Boolean(unusedCutoff) &&
                              Boolean(file.modified_at) &&
                              new Date(file.modified_at as string).getTime() < new Date(unusedCutoff as string).getTime();
                            return (
                              <TableRow key={file.id}>
                                <TableCell>
                                  <p className="max-w-80 truncate text-xs font-medium text-foreground" title={file.name}>
                                    {file.name}
                                  </p>
                                  <p
                                    className="max-w-96 truncate text-[10px] text-muted-2"
                                    title={file.path}
                                  >
                                    {file.folder || file.path}
                                  </p>
                                </TableCell>
                                <TableCell className="text-right text-xs tabular-nums text-foreground">
                                  {formatBytes(file.size)}
                                </TableCell>
                                <TableCell className="text-[11px] text-muted">
                                  <span className="inline-flex items-center gap-1.5">
                                    {file.modified_at ? formatDate(file.modified_at) : "—"}
                                    {inactive ? <Badge tone="warning">inactif</Badge> : null}
                                  </span>
                                </TableCell>
                                <TableCell className="text-[11px] text-muted">
                                  {file.creator ?? "—"}
                                </TableCell>
                                <TableCell className="hidden text-[11px] text-muted md:table-cell">
                                  {file.root_label}
                                </TableCell>
                              </TableRow>
                            );
                          })}
                        </TableBody>
                      </Table>
                    </div>
                  )}

                  {(filesQuery.data?.total ?? 0) > pageSize ? (
                    <div className="flex items-center justify-between gap-2 text-[11px] text-muted">
                      <span>
                        Page {page} / {totalPages} · {formatNumber(filesQuery.data?.total ?? 0)} fichier(s)
                      </span>
                      <div className="flex gap-1.5">
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={page <= 1}
                          onClick={() => setPage((value) => Math.max(1, value - 1))}
                        >
                          Précédent
                        </Button>
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={page >= totalPages}
                          onClick={() => setPage((value) => Math.min(totalPages, value + 1))}
                        >
                          Suivant
                        </Button>
                      </div>
                    </div>
                  ) : null}
                </CardContent>
              </Card>
            </>
          ) : null}

          {overview.scans.length > 0 ? (
            <Card className="panel-sheen border-primary/20">
              <CardHeader className="pb-2">
                <div>
                  <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
                    Historique
                  </p>
                  <h2 className="text-sm font-semibold text-foreground">Dernières analyses</h2>
                  <p className="mt-1 text-[10px] text-muted">
                    Les analyses réussies sont conservées (dernière photographie consultable
                    ci-dessus) ; les échecs et interruptions restent visibles ici.
                  </p>
                </div>
              </CardHeader>
              <CardContent className="overflow-x-auto pt-0">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Date</TableHead>
                      <TableHead>Statut</TableHead>
                      <TableHead className="text-right">Fichiers</TableHead>
                      <TableHead className="text-right">Espace</TableHead>
                      <TableHead className="text-right">Doublons</TableHead>
                      <TableHead>Durée</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {overview.scans.slice(0, 8).map((scan) => {
                      const status = SCAN_STATUS[scan.status] ?? {
                        label: scan.status,
                        tone: "neutral" as const,
                      };
                      return (
                        <TableRow key={scan.id}>
                          <TableCell className="text-[11px] text-muted">
                            {formatDateTime(scan.started_at)}
                          </TableCell>
                          <TableCell>
                            <Badge tone={status.tone}>{status.label}</Badge>
                            <span className="mt-0.5 block text-[10px] text-muted-2">
                              {formatScanMode(scan.mode)} · {formatScanScope(scan)}
                            </span>
                            {scan.mode === "incremental" && scan.status === "success" ? (
                              <span className="mt-0.5 block text-[10px] text-muted">
                                +{formatNumber(scan.added_files)} ~
                                {formatNumber(scan.modified_files)} −
                                {formatNumber(scan.deleted_files)}
                              </span>
                            ) : null}
                            {scan.status === "running" && scan.progress_phase ? (
                              <span className="mt-0.5 block text-[10px] text-muted-2">
                                {PHASE_LABELS[scan.progress_phase] ?? scan.progress_phase} ·{" "}
                                {formatNumber(scan.progress_files)}
                              </span>
                            ) : null}
                            {scan.error ? (
                              <span
                                className="mt-0.5 block max-w-72 whitespace-normal text-[10px] text-danger"
                                title={scan.error}
                              >
                                {scan.error}
                              </span>
                            ) : null}
                          </TableCell>
                          <TableCell className="text-right text-[11px] tabular-nums text-muted">
                            {formatNumber(scan.total_files)}
                          </TableCell>
                          <TableCell className="text-right text-[11px] tabular-nums text-muted">
                            {formatBytes(scan.total_size)}
                          </TableCell>
                          <TableCell className="text-right text-[11px] tabular-nums text-muted">
                            {scan.duplicate_groups ? formatBytes(scan.duplicate_waste_size) : "—"}
                          </TableCell>
                          <TableCell className="text-[11px] text-muted">
                            {scan.duration_seconds != null ? `${scan.duration_seconds} s` : "—"}
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          ) : null}
        </>
      )}

      <Dialog
        open={scanDialogOpen}
        onOpenChange={(open) => {
          if (!open && !starting) setScanDialogOpen(false);
        }}
      >
        <DialogContent className="max-h-[90vh] max-w-xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle>Lancer une analyse des fichiers</DialogTitle>
            <DialogDescription>
              Choisissez un périmètre global ou un dossier précis. L'analyse s'exécute en tâche de
              fond côté serveur : vous pouvez quitter la page, elle continue et la progression est
              enregistrée.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-foreground" htmlFor="scan-root">
                Périmètre
              </label>
              <Select
                id="scan-root"
                value={scanRoot}
                onChange={(event) => {
                  setScanRoot(event.target.value);
                  setScanFolder("");
                }}
              >
                <option value="">Tous les lecteurs (analyse globale)</option>
                {configuredRoots.map((root) => (
                  <option key={root.label} value={root.label}>
                    {root.label} — {root.path}
                  </option>
                ))}
              </Select>
              <p className="text-[10px] text-muted-2">
                L'analyse globale parcourt tous les lecteurs configurés. Pour limiter la durée,
                sélectionnez un lecteur puis un dossier : seuls ce dossier et ses sous-dossiers
                seront analysés.
              </p>
            </div>

            {scanRoot ? (
              <div className="space-y-2 rounded-lg border border-border-soft bg-background/40 p-3">
                <label
                  className="text-xs font-medium text-foreground"
                  htmlFor="scan-folder-input"
                >
                  Dossier à analyser dans {scanRoot} (facultatif)
                </label>
                <Input
                  id="scan-folder-input"
                  value={scanFolder}
                  onChange={(event) => setScanFolder(event.target.value.replace(/\\/g, "/"))}
                  placeholder="Vide = tout le lecteur, ou ex. 00_ORGANISATION/Dossiers"
                />
                <div className="flex items-center gap-2">
                  {scanFolder ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => setScanFolder(parentRelativeFolder(scanFolder))}
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                      Remonter
                    </Button>
                  ) : null}
                  <span className="min-w-0 truncate font-mono text-[10px] text-muted-2">
                    {scanRoot} / {scanFolder || "(racine)"}
                  </span>
                </div>
                {folderListQuery.isLoading ? (
                  <Skeleton className="h-12 rounded-lg" />
                ) : folderListQuery.isError ? (
                  <p className="text-[10px] text-warning">
                    Dossier introuvable ou inaccessible. Vérifiez le chemin relatif saisi.
                  </p>
                ) : (folderListQuery.data?.folders.length ?? 0) === 0 ? (
                  <p className="text-[10px] text-muted-2">Aucun sous-dossier.</p>
                ) : (
                  <div className="grid max-h-36 gap-1 overflow-y-auto sm:grid-cols-2">
                    {folderListQuery.data?.folders.map((folder) => (
                      <button
                        key={folder}
                        type="button"
                        className="flex min-w-0 items-center gap-1.5 rounded-md border border-border-soft bg-background/40 px-2 py-1 text-left text-[11px] text-muted transition hover:border-accent/40 hover:text-foreground"
                        onClick={() =>
                          setScanFolder((current) => joinRelativeFolder(current.trim(), folder))
                        }
                      >
                        <FolderOpen className="h-3.5 w-3.5 shrink-0 text-accent" />
                        <span className="truncate">{folder}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ) : null}

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-foreground" htmlFor="scan-mode">
                Mode d'analyse
              </label>
              <Select
                id="scan-mode"
                value={scanMode}
                onChange={(event) => setScanMode(event.target.value as "auto" | "full")}
              >
                <option value="auto">Auto — comparaison avec la dernière analyse</option>
                <option value="full">Complète — tout recalculer</option>
              </Select>
              <p className="text-[10px] text-muted-2">
                En mode auto, si une analyse précédente couvre ce périmètre, les fichiers inchangés
                réutilisent leur créateur et leur empreinte ; seuls les fichiers nouveaux ou
                modifiés sont analysés et les différences (nouveaux, modifiés, supprimés) sont
                calculées. La première analyse reste complète.
              </p>
            </div>
          </div>
          <DialogFooter>
            <Button
              variant="secondary"
              size="sm"
              disabled={starting}
              onClick={() => setScanDialogOpen(false)}
            >
              Annuler
            </Button>
            <Button size="sm" loading={starting} onClick={() => void startScan()}>
              <FolderSearch className="h-3.5 w-3.5" />
              Lancer l'analyse
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

