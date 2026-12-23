import { useQuery } from "@tanstack/react-query";
import { FolderSearch, Plug, Plus, Save, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { useAuth } from "@/features/auth/AuthProvider";
import { ApiError, apiFetch } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  FileAnalysisConfig,
  FileAnalysisRoot,
  FileAnalysisTestResponse,
} from "@/types/api";

interface RootDraft {
  label: string;
  path: string;
}

export function AdminFileAnalysisCard() {
  const { hasPermission } = useAuth();
  const canRead = hasPermission("admin.settings.read");
  const canManage = hasPermission("admin.settings.manage");

  const [roots, setRoots] = useState<RootDraft[]>([]);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [unusedMonths, setUnusedMonths] = useState("24");
  const [hashDuplicates, setHashDuplicates] = useState(true);
  const [readOfficeCreators, setReadOfficeCreators] = useState(false);
  const [excludes, setExcludes] = useState("");
  const [timeoutMinutes, setTimeoutMinutes] = useState("120");
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<FileAnalysisTestResponse | null>(null);
  const [testError, setTestError] = useState<string | null>(null);

  const configQuery = useQuery({
    queryKey: ["admin", "file-analysis", "config"],
    queryFn: () => apiFetch<FileAnalysisConfig>("/admin/file-analysis/config"),
    enabled: canRead,
  });
  const config = configQuery.data;

  useEffect(() => {
    if (!config) return;
    setRoots(config.roots.map((root) => ({ ...root })));
    setUsername(config.username);
    setPassword("");
    setUnusedMonths(String(config.unused_months));
    setHashDuplicates(config.hash_duplicates);
    setReadOfficeCreators(config.read_office_creators ?? false);
    setExcludes(config.excludes.join("\n"));
    setTimeoutMinutes(String(config.timeout_minutes));
    setTestResult(null);
    setTestError(null);
  }, [config]);

  const updateRoot = (index: number, patch: Partial<FileAnalysisRoot>) =>
    setRoots((current) =>
      current.map((root, position) =>
        position === index ? { ...root, ...patch } : root,
      ),
    );

  const saveConfig = async () => {
    setSaving(true);
    try {
      await apiFetch<FileAnalysisConfig>("/admin/file-analysis/config", {
        method: "PUT",
        body: JSON.stringify({
          roots: roots
            .map((root) => ({ label: root.label.trim(), path: root.path.trim() }))
            .filter((root) => root.label && root.path),
          username: username.trim(),
          password: password || null,
          unused_months: Number(unusedMonths) || 24,
          hash_duplicates: hashDuplicates,
          read_office_creators: readOfficeCreators,
          excludes: excludes
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean),
          timeout_minutes: Number(timeoutMinutes) || 120,
        }),
      });
      toast.success("Configuration d'analyse des fichiers enregistrée.");
      setPassword("");
      void configQuery.refetch();
    } catch (error) {
      toast.error(
        error instanceof ApiError ? error.message : "Enregistrement impossible.",
      );
    } finally {
      setSaving(false);
    }
  };

  const testAccess = async () => {
    setTesting(true);
    setTestResult(null);
    setTestError(null);
    try {
      const result = await apiFetch<FileAnalysisTestResponse>(
        "/admin/file-analysis/test",
        { method: "POST" },
      );
      setTestResult(result);
      if (result.ok) {
        toast.success("Tous les chemins sont accessibles.");
      } else {
        toast.warning("Certains chemins sont inaccessibles.");
      }
    } catch (error) {
      const message =
        error instanceof ApiError ? error.message : "Test d'accès impossible.";
      setTestError(message);
      toast.error(message);
    } finally {
      setTesting(false);
    }
  };

  return (
    <Card className="panel-sheen border-primary/20">
      <CardHeader>
        <div>
          <p className="text-[10px] font-semibold uppercase tracking-[0.16em] text-accent">
            Stockage
          </p>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <FolderSearch className="h-4 w-4 text-accent" />
            Analyse des fichiers et lecteurs réseau
          </h2>
          <p className="mt-1 text-xs text-muted">
            Définissez les chemins à analyser et le compte Active Directory disposant des droits de
            lecture. Le mot de passe est chiffré et n'est jamais renvoyé par l'API.
          </p>
        </div>
        <Badge tone={config?.roots.length ? "success" : "neutral"}>
          {config?.roots.length ? `${config.roots.length} chemin(s)` : "Non configuré"}
        </Badge>
      </CardHeader>
      <CardContent className="space-y-4">
        <section className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <div>
              <p className="text-xs font-medium text-foreground">Chemins à analyser</p>
              <p className="text-[10px] text-muted-2">
                Partages UNC (<span className="font-mono">\\serveur\partage\sous-dossier</span>) ou
                chemins locaux absolus.
              </p>
            </div>
            <Button
              variant="secondary"
              size="sm"
              disabled={!canManage}
              onClick={() => setRoots((current) => [...current, { label: "", path: "" }])}
            >
              <Plus className="h-3.5 w-3.5" />
              Ajouter un chemin
            </Button>
          </div>
          {roots.length === 0 ? (
            <p className="rounded-lg border border-border-soft bg-background/40 px-3 py-2 text-[11px] text-muted-2">
              Aucun chemin configuré. Ajoutez au moins un partage ou lecteur.
            </p>
          ) : (
            <div className="space-y-2">
              {roots.map((root, index) => (
                <div
                  key={index}
                  className="grid gap-2 rounded-lg border border-border-soft bg-background/40 p-2 sm:grid-cols-[200px_1fr_auto]"
                >
                  <Input
                    value={root.label}
                    onChange={(event) => updateRoot(index, { label: event.target.value })}
                    placeholder="Libellé (ex. Partages équipe)"
                    disabled={!canManage}
                  />
                  <Input
                    value={root.path}
                    onChange={(event) => updateRoot(index, { path: event.target.value })}
                    placeholder="\\serveur\partage ou D:\Donnees"
                    className="font-mono text-[11px]"
                    disabled={!canManage}
                  />
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label="Retirer ce chemin"
                    disabled={!canManage}
                    onClick={() =>
                      setRoots((current) => current.filter((_, position) => position !== index))
                    }
                  >
                    <Trash2 className="h-3.5 w-3.5 text-danger" />
                  </Button>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="grid gap-3 sm:grid-cols-2">
          <div>
            <Label htmlFor="file-analysis-username">Compte AD pour l'analyse</Label>
            <Input
              id="file-analysis-username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              placeholder="DOMAINE\compte_service"
              disabled={!canManage}
            />
            <p className="mt-1 text-[10px] text-muted-2">
              Laissez vide pour utiliser l'identité du service SI PILOT.
            </p>
          </div>
          <div>
            <Label htmlFor="file-analysis-password">
              Mot de passe du compte{config?.password_set ? " (déjà enregistré)" : ""}
            </Label>
            <Input
              id="file-analysis-password"
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder={
                config?.password_set ? "Laisser vide pour conserver" : "Mot de passe du compte"
              }
              disabled={!canManage}
            />
          </div>
        </section>

        <section className="grid gap-3 sm:grid-cols-3">
          <div>
            <Label htmlFor="file-analysis-unused">Seuil d'inactivité (mois)</Label>
            <Input
              id="file-analysis-unused"
              type="number"
              min={1}
              max={240}
              value={unusedMonths}
              onChange={(event) => setUnusedMonths(event.target.value)}
              disabled={!canManage}
            />
          </div>
          <div>
            <Label htmlFor="file-analysis-timeout">Délai sans progression (minutes)</Label>
            <Input
              id="file-analysis-timeout"
              type="number"
              min={1}
              max={1440}
              value={timeoutMinutes}
              onChange={(event) => setTimeoutMinutes(event.target.value)}
              disabled={!canManage}
            />
            <p className="mt-1 text-[10px] text-muted-2">
              L'analyse peut durer plus longtemps tant que sa progression avance.
            </p>
          </div>
          <div className="flex items-end">
            <label className="flex items-center gap-2 rounded-lg border border-border-soft bg-background/40 px-3 py-2 text-[11px] text-muted">
              <Switch
                checked={hashDuplicates}
                onCheckedChange={setHashDuplicates}
                disabled={!canManage}
              />
              Détecter les doublons (empreintes rapides)
            </label>
          </div>
        </section>

        <section>
          <label className="flex items-center gap-2 rounded-lg border border-border-soft bg-background/40 px-3 py-2 text-[11px] text-muted">
            <Switch
              checked={readOfficeCreators}
              onCheckedChange={setReadOfficeCreators}
              disabled={!canManage}
            />
            Lire les auteurs des documents Office (plus lent)
          </label>
          <p className="mt-1 text-[10px] text-muted-2">
            Désactivé par défaut pour une analyse rapide : seul un échantillon rapide des gros
            fichiers est lu. Activez cette option pour ouvrir les documents Word, Excel et
            PowerPoint jusqu'à 20 Mo et renseigner leurs auteurs.
          </p>
        </section>

        <section>
          <Label htmlFor="file-analysis-excludes">Dossiers et fichiers exclus</Label>
          <Textarea
            id="file-analysis-excludes"
            value={excludes}
            onChange={(event) => setExcludes(event.target.value)}
            rows={3}
            className="font-mono text-[11px]"
            placeholder="$RECYCLE.BIN&#10;System Volume Information"
            disabled={!canManage}
          />
          <p className="mt-1 text-[10px] text-muted-2">
            Un nom par ligne. Les jokers sont acceptés (ex. <span className="font-mono">~$*</span>).
          </p>
        </section>

        <div className="flex flex-wrap gap-2">
          {canManage ? (
            <Button size="sm" loading={saving} onClick={() => void saveConfig()}>
              <Save className="h-3.5 w-3.5" />
              Enregistrer
            </Button>
          ) : null}
          <Button
            variant="secondary"
            size="sm"
            loading={testing}
            onClick={() => void testAccess()}
          >
            <Plug className="h-3.5 w-3.5" />
            Tester l'accès aux chemins
          </Button>
          <Link
            to="/fichiers-reseau"
            className={cn(buttonVariants({ variant: "secondary", size: "sm" }))}
          >
            <FolderSearch className="h-3.5 w-3.5" />
            Ouvrir la gestion des fichiers
          </Link>
        </div>

        {testResult ? (
          <div
            className={cn(
              "rounded-lg border px-3 py-2 text-[11px]",
              testResult.ok
                ? "border-success/25 bg-success/10 text-success"
                : "border-warning/25 bg-warning/10 text-warning",
            )}
          >
            <p className="font-semibold">
              {testResult.ok
                ? "Tous les chemins sont accessibles."
                : "Certains chemins sont inaccessibles."}
            </p>
            <ul className="mt-1 space-y-1">
              {testResult.results.map((item) => (
                <li key={`${item.label}-${item.path}`} className="text-foreground">
                  <span
                    className={
                      item.ok ? "mr-1 text-success" : "mr-1 text-danger"
                    }
                  >
                    {item.ok ? "OK" : "Échec"}
                  </span>
                  <span className="font-medium">{item.label}</span>{" "}
                  <span className="font-mono text-[10px] text-muted-2">{item.path}</span>
                  {item.error ? (
                    <span className="block text-[10px] text-danger">{item.error}</span>
                  ) : null}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {testError ? (
          <div className="rounded-lg border border-danger/25 bg-danger/10 px-3 py-2 text-[11px] text-danger">
            <p className="font-semibold">Test d'accès échoué</p>
            <p className="mt-0.5 leading-4">{testError}</p>
          </div>
        ) : null}

        <div className="rounded-lg border border-border-soft bg-background/30 px-3 py-2 text-[10px] leading-4 text-muted-2">
          L'analyse parcourt les chemins avec le compte indiqué en lecture rapide : taille, dates,
          empreintes des fichiers de même taille calculées en parallèle (SHA-256 complet jusqu'à
          256 Ko, échantillon début/fin de 16 Ko au-delà pour ne jamais bloquer sur les gros
          fichiers) et, uniquement si l'option est activée, auteurs Office des documents jusqu'à
          20 Mo. Elle s'exécute en tâche de fond côté serveur même si vous quittez la page. Le
          délai s'applique seulement lorsqu'aucune progression n'est enregistrée. Une analyse
          réussie remplace la photographie précédente ; en cas d'échec ou pendant une nouvelle
          analyse, la dernière analyse réussie reste conservée et consultable.
        </div>
      </CardContent>
    </Card>
  );
}
